"""First rows of each sheet of an Excel workbook, as laid out by the publisher.

Government workbooks have cover pages, title rows and merged headings, so no row is assumed to be the header: rows
keep their Excel row numbers and column letters instead.
"""
from __future__ import annotations

import io
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any

import xlrd
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from .cache import Cache

MAX_COLUMNS = 40
MAX_CELLS = 3000           # over all sheets in one answer; later sheets are then listed by name only
MAX_TEXT = 200
WIDE_COLUMNS = 100         # when one sheet is asked for
SCAN_ROWS = 5000           # rows looked at per workbook to count short sheets; some also start with long blank stretches
SHEET_ROWS = 200_000       # rows and cells read of one sheet that is paged through, a few seconds' work
SHEET_CELLS = 500_000
MAX_UNPACKED = 300_000_000


class NotReadable(Exception):
    """Says what is wrong, to follow "the file is"."""


OLD_EXCEL = b"\xd0\xcf\x11\xe0"  # how .xls files start

Row = dict[int, Any]       # column index -> value, without blanks


def read_workbook(data: bytes, rows: int, sheet: str | None = None, offset: int = 0, cache: Cache | None = None,
                  key: str = "") -> dict[str, Any]:
    """The first rows of every sheet, or a page of one. Works from what the file is, not its name: publishers mix up
    .xls and .xlsx. A sheet that is paged through is kept in `cache`, as reading it again can take seconds."""
    if cache is not None and sheet is not None and (kept := cache.get(f"sheet {key} {sheet}")):
        names, hidden, loaded = kept
        return _one_sheet(names, hidden, sheet, loaded, rows, offset)
    names, hidden, read, close = _open_old(data) if data.startswith(OLD_EXCEL) else _open_new(data)
    try:
        if sheet is not None and sheet not in names:
            return {"unknown_sheet": sheet, "sheet_names": names}
        if sheet is None and offset:
            if len(names) != 1:
                return {"unknown_sheet": None, "sheet_names": names}
            sheet = names[0]
        if sheet is not None:
            loaded = _load(read(sheet), SHEET_ROWS, SHEET_CELLS)
            if cache is not None:
                cells = sum(map(len, loaded.rows))
                cache.put(f"sheet {key} {sheet}", (names, hidden, loaded), 100 * cells + 250 * len(loaded.rows))
            return _one_sheet(names, hidden, sheet, loaded, rows, offset)
        out: list[dict[str, Any]] = []
        used, scan = 0, SCAN_ROWS
        for name in names:
            if used >= MAX_CELLS:
                out.append({"name": name})
                continue
            loaded = _load(read(name), SCAN_ROWS, SHEET_CELLS, enough=rows, scan=scan)
            scan -= loaded.scanned
            part = _page(loaded, rows, 0, MAX_COLUMNS)
            if not loaded.complete:  # there may be more, which a page of this sheet will read
                part |= {"more_rows": True} | ({"next_offset": len(part["rows"])} if part["rows"] else {})
            used += len(part["columns"]) * len(part["rows"])
            out.append({"name": name, **part})
        return {"sheets": out, "hidden_sheets": hidden}
    finally:
        close()


def _open_new(data: bytes):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if "xl/workbook.xml" not in z.namelist():
                raise NotReadable("a ZIP archive, not an Excel workbook")
            if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                raise NotReadable("too large to preview")
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except NotReadable:
        raise
    except Exception as e:  # damaged or password-protected files fail in many ways
        raise NotReadable("damaged or in a form that can't be read") from e

    def read(name: str) -> Iterator[Row]:
        ws = book[name]
        ws.reset_dimensions()  # some programs write a wrong sheet size, which would cut rows off
        for row in ws.iter_rows():
            yield {i: v for i, c in enumerate(row)
                   if c.value is not None and (v := _value(c.value, c.number_format)) is not None}

    names = [ws.title for ws in book.worksheets if ws.sheet_state == "visible"]
    return names, len(book.worksheets) - len(names), read, book.close


def _open_old(data: bytes):
    try:
        book = xlrd.open_workbook(file_contents=data, on_demand=True, formatting_info=True, logfile=io.StringIO())
        # Whether a sheet is hidden is known only once it is loaded.
        names = [n for n in book.sheet_names() if book.sheet_by_name(n).visibility == 0]
    except Exception as e:
        raise NotReadable("damaged, password-protected or in a form that can't be read") from e

    def value(c) -> Any:
        if c.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
            return None
        if c.ctype == xlrd.XL_CELL_ERROR:
            return xlrd.error_text_from_code.get(c.value, "#ERROR")
        if c.ctype == xlrd.XL_CELL_BOOLEAN:
            return bool(c.value)
        if c.ctype == xlrd.XL_CELL_DATE:
            try:
                if c.value < 1:  # a time of day has no date part
                    return _value(time(*xlrd.xldate_as_tuple(c.value, book.datemode)[3:]))
                return _value(xlrd.xldate_as_datetime(c.value, book.datemode))
            except (xlrd.XLDateError, ValueError, OverflowError):
                return _value(c.value)
        style = book.format_map.get(book.xf_list[c.xf_index].format_key) if c.xf_index is not None else None
        return _value(c.value, style.format_str if style else "")

    def read(name: str) -> Iterator[Row]:
        ws = book.sheet_by_name(name)
        for r in range(ws.nrows):
            yield {i: v for i, c in enumerate(ws.row(r)) if (v := value(c)) is not None}

    return names, book.nsheets - len(names), read, book.release_resources


@dataclass(frozen=True)
class Loaded:
    numbers: list[int]         # Excel row numbers of `rows`
    rows: list[Row]            # without blank ones
    complete: bool             # whether the end of the sheet was reached
    scanned: int


def _load(rows: Iterable[Row], max_rows: int, max_cells: int, enough: int | None = None, scan: int = 0) -> Loaded:
    """Rows of a sheet up to the limits. With `enough`, stops after that many once `scan` rows have been looked at."""
    numbers: list[int] = []
    found: list[Row] = []
    cells = n = 0
    try:
        for n, row in enumerate(rows, start=1):
            if n > max_rows or cells >= max_cells or (enough is not None and len(found) >= enough and n > scan):
                return Loaded(numbers, found, False, n - 1)
            if row:
                numbers.append(n)
                found.append(row)
                cells += len(row)
    except Exception as e:
        raise NotReadable("damaged or in a form that can't be read") from e
    return Loaded(numbers, found, True, n)


def _one_sheet(names: list[str], hidden: int, sheet: str, loaded: Loaded, rows: int, offset: int) -> dict[str, Any]:
    part = _page(loaded, rows, offset, WIDE_COLUMNS)
    if not loaded.complete:
        part |= {"more_rows": True, "reachable_rows": len(loaded.rows)}
    return {"sheets": [{"name": n, **(part if n == sheet else {})} for n in names], "hidden_sheets": hidden}


def _page(loaded: Loaded, limit: int, offset: int, max_columns: int) -> dict[str, Any]:
    found = loaded.rows[offset:offset + limit]
    used = sorted({i for cells in loaded.rows for i in cells})  # of all rows, so columns stay put between pages
    shown = used[:max_columns]
    more = offset + limit < len(loaded.rows)
    out: dict[str, Any] = {"columns": [get_column_letter(i + 1) for i in shown],
                           "row_numbers": loaded.numbers[offset:offset + limit],
                           "rows": [[cells.get(i) for i in shown] for cells in found], "more_rows": more}
    if loaded.complete:
        out["total_rows"] = len(loaded.rows)
    if more:
        out["next_offset"] = offset + limit
    if len(used) > len(shown):
        out["columns_left_out"] = len(used) - len(shown)
    return out


def _value(v: Any, style: str | None = "") -> Any:
    if isinstance(v, str):
        v = " ".join(v.split())
        return (v if len(v) <= MAX_TEXT else v[:MAX_TEXT - 1] + "…") or None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        if "%" in (style or ""):  # stored as 0.253, shown by Excel as 25.3%
            return f"{v * 100:.6g}%"
        return float(f"{v:.12g}") if isinstance(v, float) and not v.is_integer() else int(v)
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == time() else v.isoformat(sep=" ", timespec="minutes")
    if isinstance(v, (date, time)):
        return v.isoformat()
    return str(v)[:MAX_TEXT]
