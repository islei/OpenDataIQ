"""Shape an aggregate result for the in-chat chart: order, series, missing periods and plain-English labels."""
from __future__ import annotations

import re
from typing import Any

from .compute import GroupKey
from .text import norm

MAX_SERIES = 6
DEFAULT_BARS, MAX_BARS = 20, 50
DEFAULT_PERIODS, MAX_PERIODS = 60, 120
MAX_GAP = 24  # longest run of missing periods to fill in; a longer one is more likely a mistyped date
ACRONYMS = {"ID", "URL", "GDP", "ZIP", "GPS", "VAT", "CO2", "NO2", "SO2", "PM10", "UTC", "ISO"}
METRIC_WORDS = {"sum": "Total", "avg": "Average", "min": "Lowest", "max": "Highest",
                "count_distinct": "Number of different"}
RANGE_WORDS = {"gt": "over", "gte": "from", "lt": "before", "lte": "up to"}


def plain(column: str, attrs: dict[str, dict]) -> str:
    """'SITE_ID' -> 'Site ID', or the publisher's own label."""
    label = (attrs.get(norm(column)) or {}).get("label") or column
    if "_" in label or label.isupper():
        words = [w if w in ACRONYMS else w.lower() if w.isupper() else w for w in label.replace("_", " ").split()]
        label = " ".join(words)
    words = label.split()
    if len(words) > 1 and all(w in ACRONYMS or re.fullmatch(r"[A-Z][a-z]*|of|by|the|and|in|or", w) for w in words):
        label = " ".join(w if w in ACRONYMS else w.lower() for w in words)  # 'Speed Zone' -> 'Speed zone'
    return label[:1].upper() + label[1:]


def _mid(text: str) -> str:
    """Lower-case the first letter for mid-sentence use, unless it starts an acronym."""
    return text if len(text) > 1 and text[1].isupper() else text[:1].lower() + text[1:]


def code_names(column: str, attrs: dict[str, dict]) -> dict[str, str]:
    """{'E': 'Electric or Hybrid Electric'} where the publisher lists 'E = Electric or Hybrid Electric'."""
    pairs = (re.match(r"^\s*(\w{1,6})\s*[=:]\s*(\S.*)$", str(v))
             for v in (attrs.get(norm(column)) or {}).get("allowed_values") or [])
    return {m[1]: m[2].strip() for m in pairs if m}


def key_label(key: GroupKey, attrs: dict[str, dict]) -> str:
    return key.part.capitalize() if key.part else plain(key.column, attrs)


def metric_label(measure: str, column: str | None, attrs: dict[str, dict]) -> str:
    if measure == "count" or column is None:
        return "Number of records"
    return f"{METRIC_WORDS[measure.split('(')[0]]} {_mid(plain(column, attrs))}"


def filter_words(column: str, value: Any, attrs: dict[str, dict]) -> str:
    names = code_names(column, attrs)
    if isinstance(value, dict):
        text = " ".join(f"{RANGE_WORDS.get(op, op)} {x}" for op, x in value.items())
    else:
        text = " or ".join(names.get(str(v), str(v)) for v in (value if isinstance(value, list) else [value]))
    return f"{plain(column, attrs)}: {text}"


def _next(period: Any, unit: str) -> Any:
    if unit == "year":
        return period + 1
    y, m = map(int, period.split("-"))
    return f"{y + m // 12:04d}-{m % 12 + 1:02d}"


def _with_gaps(periods: list[Any], unit: str) -> list[Any]:
    """Every period from first to last, so a gap in the data is not drawn as a straight line across it."""
    out = periods[:1]
    for p in periods[1:]:
        run, step = [], _next(out[-1], unit)
        while step < p and len(run) <= MAX_GAP:
            run.append(step)
            step = _next(step, unit)
        out += (run if step == p else []) + [p]
    return out


def _add(values: list[Any]) -> Any:
    nums = [v for v in values if v is not None]
    return round(sum(nums), 6) if nums else None


def shape(rows: list[list[Any]], unit: str | None, split: bool, measure: str, limit: int | None) -> dict[str, Any]:
    """rows: [group, (series,) value] for every group. Returns the rows to draw, one column per series."""
    additive = measure == "count" or measure.startswith("sum(")
    combine = _add if additive else lambda vs: max((v for v in vs if v is not None), default=None)
    notes: list[str] = []
    cells: dict[Any, dict[Any, Any]] = {}
    for row in rows:
        cells.setdefault(row[0], {})[row[1] if split else None] = row[-1]

    def size(v: Any) -> float:
        return float("-inf") if v is None else v

    series: list[Any] = [None]
    if split:
        names = {s for c in cells.values() for s in c}
        by_size = {s: combine([c.get(s) for c in cells.values()]) for s in names}
        series = sorted(names, key=lambda s: (-size(by_size[s]), str(s)))
        if len(series) > MAX_SERIES:
            if additive:
                rest = series[MAX_SERIES - 1:]
                series = series[:MAX_SERIES - 1] + ["Other"]
                for c in cells.values():
                    c["Other"] = _add([c.get(s) for s in rest])
                notes.append(f"Other combines {len(rest)} smaller groups.")
            else:
                notes.append(f"Showing {MAX_SERIES} of {len(series)} series.")
                series = series[:MAX_SERIES]

    if unit:
        limit = max(1, min(limit or DEFAULT_PERIODS, MAX_PERIODS))
        groups = _with_gaps(sorted(g for g in cells if g is not None), unit)[-limit:]
        if None in cells:
            notes.append("Records without a usable date are not drawn.")
    else:
        limit = max(1, min(limit or DEFAULT_BARS, MAX_BARS))
        totals = {g: combine(list(c[s] for s in series if s in c)) for g, c in cells.items()}
        groups = sorted(cells, key=lambda g: (-size(totals[g]), str(g)))[:limit]
    empty = 0 if measure == "count" else None  # no records is a count of nought, but not a sum or average of nought
    drawn = [[g] + [cells.get(g, {}).get(s, empty) for s in series] for g in groups]
    negative = any(v is not None and v < 0 for row in drawn for v in row[1:])
    return {"rows": drawn, "series": [("(blank)" if s is None else str(s)) for s in series] if split else [],
            "type": "line" if unit and len(drawn) >= 3 else "bar", "stacked": split and additive and not negative,
            "total_groups": len(cells), "notes": notes}
