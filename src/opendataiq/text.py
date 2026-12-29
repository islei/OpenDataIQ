"""Helpers for cleaning CKAN text and typing datastore values."""
from __future__ import annotations

import html
import json
import re
from contextvars import ContextVar
from typing import Any
from urllib.parse import unquote

LANGUAGE: ContextVar[str] = ContextVar("language", default="en")  # of the portal being asked
NUMERIC_DB_FORMATS = {"INTEGER", "INT", "BIGINT", "SMALLINT", "DECIMAL", "NUMERIC", "NUMBER",
                      "FLOAT", "DOUBLE", "REAL", "MONEY"}
NUMERIC_DS_TYPES = {"int", "int4", "int8", "integer", "bigint", "numeric", "float", "float8",
                    "double precision"}
MAX_DIGITS = 300  # longer ones stay text: Python refuses to convert the longest, and JSON has no such numbers
_NUM_RE = re.compile(r"^-?(?:0|[1-9]\d*)(?:\.\d+)?$")
_MD_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!|>~])")

# Some portals publish descriptions as HTML. Only known tags are removed, so "speed < 60" survives, and a
# tag cut off at the end of a shortened summary goes too.
_BLOCK_TAG = re.compile(r"</?(?:p|div|br|hr|ul|ol|h[1-6]|table|thead|tbody|tr|blockquote|pre)\b[^<>]*(?:>|$)", re.I)
_ITEM_TAG = re.compile(r"<li\b[^<>]*(?:>|$)", re.I)
_INLINE_TAG = re.compile(r"</?(?:a|abbr|b|code|em|font|i|img|li|small|span|strong|sub|sup|td|th|u)\b[^<>]*(?:>|$)", re.I)
_ENTITY = re.compile(r"&(?:#\d+|#x[0-9a-f]+|[a-z][a-z0-9]*);", re.I)


def one_language(value: Any) -> Any:
    """The text of {"en": .., "fr": ..}, which some portals have for titles and descriptions, also as JSON text."""
    if isinstance(value, str) and value.startswith('{"'):
        try:
            value = json.loads(value)
        except ValueError:
            return value
    if not isinstance(value, dict):
        return value
    texts = {str(k).lower(): v for k, v in value.items() if isinstance(v, str) and v.strip()}
    for want in (LANGUAGE.get(), "en"):
        if hit := next((v for k, v in texts.items() if k == want or k.startswith((f"{want}-", f"{want}_"))), None):
            return hit
    return next(iter(texts.values()), "")


def _strip_html(s: str) -> str:
    if "<" in s:
        s = _INLINE_TAG.sub("", _BLOCK_TAG.sub("\n\n", _ITEM_TAG.sub("\n- ", s)))
    return _ENTITY.sub(lambda m: html.unescape(m.group()), s)


def clean_text(text: Any, limit: int | None = None) -> str:
    """Strip CKAN's markdown escaping and any HTML, and squeeze whitespace."""
    text = one_language(text)
    if not text:
        return ""
    text = str(text)
    s = _strip_html(_MD_ESCAPE.sub(r"\1", text)).replace(" ", " ")
    s = re.sub(r"[ \t]+", " ", s.replace("\r\n", "\n").replace("\r", "\n"))
    # Blank lines become one. Each run of whitespace is matched once, so a very long one takes no longer than others.
    s = re.sub(r"\s{2,}", lambda m: "\n\n" if m[0].count("\n") > 1 else m[0], s).strip()
    if limit and len(s) > limit:
        s = s[: limit - 1].rsplit(" ", 1)[0] + "…"
    return s


def norm(name: str) -> str:
    """Loose column-name key: case, spaces, underscores and hyphens ignored."""
    return re.sub(r"[\s_\-]+", "", name).lower()


def column_info(resource: dict, fields: list[dict]) -> dict[str, dict]:
    """What the publisher says about each column, keyed by normalised column name: CKAN's data dictionary, which comes
    with the table's fields, or else definitions attached to the resource."""
    out = parse_attributes(resource)
    for f in fields:
        info = f.get("info")
        if not isinstance(info, dict):
            continue
        said = {k: clean_text(info.get(k) or {x.removeprefix(f"{k}_"): v for x, v in info.items()
                                              if x.startswith(f"{k}_")}) for k in ("label", "notes")}
        kind = str(info.get("type_override") or "").upper()
        if any(said.values()) or kind:
            old = out.get(norm(f["id"])) or {}
            out[norm(f["id"])] = {**old, "label": said["label"] or old.get("label") or f["id"],
                                  "definition": said["notes"] or old.get("definition"),
                                  "db_format": kind or old.get("db_format")}
    return out


def parse_attributes(resource: dict) -> dict[str, dict]:
    """Column definitions some portals attach to resources, keyed by normalised column name."""
    raw = resource.get("attributes")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    if not isinstance(raw, list):
        return {}
    out: dict[str, dict] = {}
    for a in raw:
        if not isinstance(a, dict):
            continue
        # Publishers write types as INTEGER, INTEGER(), VARCHAR(50) or DECIMAL(10,2): keep the base name.
        fmt = re.sub(r"\(.*", "", str(a.get("db_format") or "")).strip().upper()
        info = {"label": a.get("name"), "definition": clean_text(a.get("definition")) or None,
                "db_format": fmt or None}
        if a.get("fixed_values"):
            info["allowed_values"] = [v.strip() for v in str(a["fixed_values"]).split(",") if v.strip()]
        for key in (a.get("db_name"), a.get("name")):
            if key:
                out.setdefault(norm(key), info)
    return out


def numeric_map(fields: list[dict], attrs: dict[str, dict]) -> dict[str, bool | None]:
    """Per column: True numeric, False text (keep as-is), None unknown (guess per value)."""
    out: dict[str, bool | None] = {}
    for f in fields:
        if (f.get("type") or "").lower() in NUMERIC_DS_TYPES:
            out[f["id"]] = True
            continue
        fmt = (attrs.get(norm(f["id"])) or {}).get("db_format")
        out[f["id"]] = None if fmt is None else fmt in NUMERIC_DB_FORMATS
    return out


def coerce(value: Any, numeric: bool | None) -> Any:
    """Turn numeric text into numbers. numeric=False keeps text (codes, postcodes); None guesses."""
    if not isinstance(value, str):
        return value
    s = value.strip()
    if s == "":
        return None
    if numeric is False or len(s) > MAX_DIGITS or not _NUM_RE.match(s):
        return value
    return float(s) if "." in s else int(s)


def filter_str(v: Any) -> str:
    """Datastore filters compare text, so send 2024.0 as '2024' and True as 'true'."""
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def sort_key(v: Any, desc: bool) -> tuple:
    """Numbers before text; blanks last in either direction."""
    if v is None:
        return (-1 if desc else 2, 0, "")
    if isinstance(v, (int, float)):
        return (0, v, "")
    return (1, 0, str(v))


MIME = {"TEXT/CSV": "CSV", "APPLICATION/ZIP": "ZIP", "APPLICATION/JSON": "JSON", "APPLICATION/GEO+JSON": "GEOJSON",
        "APPLICATION/VND.MS-EXCEL": "XLS", "TEXT/TAB-SEPARATED-VALUES": "TSV", "TEXT/HTML": "HTML",
        "APPLICATION/VND.OPENXMLFORMATS-OFFICEDOCUMENT.SPREADSHEETML.SHEET": "XLSX"}


def resource_format(r: dict) -> str:
    """'CSV' from 'csv', '.csv', 'text/csv' or 'http://…/file-type/CSV'."""
    fmt = str(one_language(r.get("format")) or "").strip().upper()
    if "://" in fmt:
        fmt = fmt.rstrip("/").rsplit("/", 1)[-1]
    return MIME.get(fmt, fmt.removeprefix("."))

# Names of downloads that say nothing: tmp3i8xx3af, untitled-spreadsheet, export (2), 1a2b3c4d...
_NO_MEANING = re.compile(r"(?:tmp|temp|untitled|unnamed)\b.*|tmp\w*|(?:index|download|export|data|dataset|file|query|view|"
                         r"default|output|results?|sheet|book|document|resource)[\s\d()]*|[0-9a-f\s]{16,}", re.I)
_WEB_PAGE = {"html", "htm", "php", "asp", "aspx", "jsp", "do", "cgi"}
FILE_NAME_LENGTH = 120


def _from_link(url: Any) -> str:
    """'…/download/tree-data-dictionary_2024.xlsx' -> 'Tree data dictionary 2024', or '' if it says nothing."""
    last = unquote(re.split(r"[?#]", str(url or ""))[0].rstrip("/").rsplit("/", 1)[-1])
    m = re.fullmatch(r"(.+?)((?:\.[A-Za-z][A-Za-z0-9]{1,7}){1,2})", last)
    if not m or m[2].rsplit(".", 1)[-1].lower() in _WEB_PAGE:
        return ""
    # A hyphen between two numbers stays, as in 2019-20.
    words = " ".join(re.sub(r"[_+\s]+|(?<!\d)-+|-+(?!\d)", " ", m[1]).split())
    if _NO_MEANING.fullmatch(words) or not re.search(r"[^\W\d_]{3}", words):
        return ""
    return words[0].upper() + words[1:]


def resource_name(r: dict) -> tuple[str, str]:
    """A file's name, and where it is from if the publisher gave none: 'filename', 'description' or 'format'."""
    if name := clean_text(r.get("name")):
        return name, ""
    if name := _from_link(r.get("url")):
        return clean_text(name, FILE_NAME_LENGTH), "filename"
    if said := clean_text(r.get("description")):
        return clean_text(re.split(r"\n|(?<=[^\W\d_]{3}[.!?])\s", said)[0].strip("#* ").rstrip("."), 80), "description"
    fmt = resource_format(r)
    return ("Web page" if fmt == "HTML" else f"{fmt} file" if fmt else ""), "format" if fmt else ""
