"""Previews of CSV text and of the files inside a ZIP. Everything stays in memory; nothing is unpacked to disk.

A ZIP's list of contents is at its end, so a large one can be read in parts: SparseFile holds the parts fetched so
far and raises Missing for the next one needed, and the caller fetches it and tries again.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
import zlib
from typing import Any

from .cache import Cache
from .text import coerce
from .workbook import NotReadable, read_workbook

TABLE_BYTES = 1_000_000     # start of a CSV that is read for its first rows
PAGED_BYTES = 15_000_000    # and when paging further into it
MEMBER_BYTES = 15_000_000   # Excel files and inner ZIPs can only be read whole
MAX_LISTED = 100
SEPARATOR = " > "           # "inner.zip > data.csv"


class Missing(Exception):
    def __init__(self, start: int, end: int):
        super().__init__(f"bytes {start}-{end} not fetched")
        self.start, self.end = start, end


class SparseFile(io.RawIOBase):
    def __init__(self, size: int):
        super().__init__()
        self.size, self._pos, self._parts = size, 0, []

    def add(self, start: int, data: bytes) -> None:
        self._parts.append((start, data))

    def fetched(self) -> int:
        return sum(len(p[1]) for p in self._parts)

    def again(self) -> SparseFile:
        """The same parts with a position of its own, so that two previews can read one ZIP at once."""
        other = SparseFile(self.size)
        other._parts = list(self._parts)
        return other

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        pos = offset + (0 if whence == io.SEEK_SET else self._pos if whence == io.SEEK_CUR else self.size)
        if pos < 0:
            raise OSError("seek before the start")
        self._pos = pos
        return pos

    def read(self, n: int | None = -1) -> bytes:
        end = self.size if n is None or n < 0 else min(self.size, self._pos + n)
        out = bytearray()
        at = self._pos
        while at < end:
            part = next((p for p in self._parts if p[0] <= at < p[0] + len(p[1])), None)
            if part is None:
                raise Missing(at, end)
            piece = part[1][at - part[0]:end - part[0]]
            out += piece
            at += len(piece)
        self._pos = max(self._pos, end)
        return bytes(out)


def not_plain_text(data: bytes) -> str | None:
    """What a file really is, when it isn't text that can be read as rows."""
    for start, kind in ((b"PK\x03\x04", "a ZIP archive or Excel workbook"), (b"\x1f\x8b", "a compressed file"),
                        (b"\xd0\xcf\x11\xe0", "an Excel workbook"), (b"%PDF", "a PDF")):
        if data.startswith(start):
            return kind
    if data[:200].lstrip(b"\xef\xbb\xbf \t\r\n").lower().startswith((b"<!doctype html", b"<html")):
        return "a web page"
    if b'progid="Excel.Sheet"' in data[:500]:
        return "in Excel's XML format"
    return "not plain text" if b"\0" in data[:1000] else None


def separator(text: str) -> str:
    """The character between columns: a semicolon is usual where the comma is the decimal sign."""
    line = re.sub(r'"[^"]*"', "", text.lstrip("\n").split("\n", 1)[0])
    return max(",;\t|", key=line.count)  # the comma when there is none of them


def read_table(data: bytes, truncated: bool, rows: int, tabs: bool = False, offset: int = 0) -> dict[str, Any]:
    """Header and a page of rows of CSV text. `truncated`: data is only the start of the file."""
    if kind := not_plain_text(data):
        raise NotReadable(kind)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        # A cut in the middle of a character is not a sign of another encoding.
        cut = truncated and e.start >= len(data) - 4
        text = data[:e.start].decode("utf-8-sig") if cut else data.decode("latin-1")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if truncated:
        text = text.rsplit("\n", 1)[0]  # drop the partial last line
    body: list[list[Any]] = []
    count = 0
    counted = not truncated
    try:
        reader = csv.reader(io.StringIO(text), delimiter="\t" if tabs else separator(text))
        header = next(reader, [])
        for line in reader:
            if not line:  # a blank line
                continue
            if offset <= count < offset + rows:
                body.append([coerce(v, None) for v in line])
            count += 1
    except csv.Error as e:
        if len(body) < rows:
            raise NotReadable("not laid out as a CSV file") from e
        counted = False  # a fault further down doesn't spoil this page
    end = offset + len(body)
    out: dict[str, Any] = {"columns": header, "rows": body}
    if counted:
        out["total_rows"] = count
    elif offset:  # as much was read as ever is
        out["reachable_rows"] = count
    if end < count or not (counted or offset):
        out["next_offset"] = end
    whole = counted and len(body) == count
    out["note"] = ("Whole file shown." if whole else "First rows of the file only." if not offset else
                   f"Rows {offset + 1} to {end} of the file only." if body else "No rows this far into the file.")
    return out


def _kind(name: str) -> str | None:
    ext = name.lower().rsplit(".", 1)[-1]
    return ("table" if ext in ("csv", "tsv", "txt") else "workbook" if ext in ("xls", "xlsx", "xlsm")
            else "zip" if ext == "zip" else None)


def _usable(member: zipfile.ZipInfo, inner: bool) -> bool:
    kind = _kind(member.filename)
    return kind == "table" or (kind is not None and member.file_size <= MEMBER_BYTES and not (inner and kind == "zip"))


def read_zip(source: io.RawIOBase | io.BytesIO, rows: int, path: str | None = None, sheet: str | None = None,
             inner: bool = False, offset: int = 0, cache: Cache | None = None, key: str = "") -> dict[str, Any]:
    """The files in a ZIP and a page of rows of one: the one at `path`, or else the first that can be read."""
    try:
        with zipfile.ZipFile(source) as z:
            members = [i for i in z.infolist() if not i.is_dir() and not i.filename.startswith("__MACOSX/")
                       and not i.filename.rsplit("/", 1)[-1].startswith(".")]
            listed = sorted(members, key=lambda i: (not _usable(i, inner), i.filename.lower()))
            out: dict[str, Any] = {"files": [{"name": i.filename, "size": i.file_size,
                                              "can_preview": _usable(i, inner)}
                                             for i in listed[:MAX_LISTED]], "total_files": len(members)}
            name, _, rest = (path or "").partition(SEPARATOR)
            usable = [i for i in listed if _usable(i, inner)]
            if name:
                chosen = next((i for i in members if i.filename == name), None)
                if chosen is None:
                    return {"unknown_file": name, "files": [i.filename for i in listed[:MAX_LISTED]]}
            else:
                chosen = next((i for i in usable if _kind(i.filename) != "zip"), usable[0] if usable else None)
            if chosen is None:
                out["note"] = "None of the files inside is a CSV or Excel file of a size that can be read, so there are no rows to show."
                return out
            out["file"] = chosen.filename
            try:
                out.update(_read_member(z, chosen, rows, rest or None, sheet, inner, offset, cache,
                                        f"{key}{SEPARATOR}{chosen.filename}"))
            except NotReadable as e:
                out["problem"] = str(e)
            return out
    except (Missing, NotReadable):
        raise
    except (zipfile.BadZipFile, OSError, EOFError, ValueError) as e:
        raise NotReadable("damaged or not a ZIP file") from e


def _read_member(z: zipfile.ZipFile, member: zipfile.ZipInfo, rows: int, rest: str | None, sheet: str | None,
                 inner: bool, offset: int, cache: Cache | None, key: str) -> dict[str, Any]:
    kind = _kind(member.filename)
    if kind is None or (inner and kind == "zip"):
        raise NotReadable("not a CSV or Excel file")
    if member.flag_bits & 1:
        raise NotReadable("password-protected")
    limit = MEMBER_BYTES if kind != "table" else PAGED_BYTES if offset else TABLE_BYTES
    if kind != "table" and member.file_size > limit:
        raise NotReadable("too large to preview")
    try:
        with z.open(member) as f:
            data = f.read(limit)  # never more than this, whatever size the ZIP claims
            more = bool(f.read(1)) if kind != "table" else member.file_size > len(data)
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, zlib.error, EOFError) as e:
        raise NotReadable("damaged or packed in a way that can't be read") from e
    if kind == "table":
        return read_table(data, more, rows, tabs=member.filename.lower().endswith(".tsv"), offset=offset)
    if more:
        raise NotReadable("too large to preview")
    if kind == "zip":
        return {"inside": read_zip(io.BytesIO(data), rows, rest, sheet, True, offset, cache, key)}
    return read_workbook(data, rows, sheet, offset, cache, key)
