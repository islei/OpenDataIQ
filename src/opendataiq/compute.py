"""Range filters and group-by arithmetic, done here because the portal supports neither."""
from __future__ import annotations

import math
import re
from calendar import monthrange
from decimal import Decimal
from typing import Any, Callable

from .text import MAX_DIGITS, coerce, norm

RANGE_OPS: dict[str, Callable[[Any, Any], bool]] = {
    "gt": lambda a, b: a > b, "gte": lambda a, b: a >= b, "lt": lambda a, b: a < b, "lte": lambda a, b: a <= b}
EARTH_M = 6_371_008.8
METRICS = ("sum", "avg", "min", "max", "count_distinct")

_NUM = re.compile(r"^(-?)\$?\s*(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*%?$")
_NUM_UNIT = re.compile(r"^(-?)\$?\s*(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*[a-z%/][a-z%/ ]*$", re.I)
_ISO = re.compile(r"^(\d{4})[-/](\d{1,2})(?:[-/](\d{1,2})(?:[T ]\d{1,2}:.*)?)?$")
_SLASH = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+\d{1,2}:.*)?$")
_CALL = re.compile(r"^\s*(\w+)\s*\((.*)\)\s*$", re.S)


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_M * math.asin(min(1.0, math.sqrt(a)))


def to_number(v: Any, units: bool = False) -> Decimal | None:
    """'1,234', '$5.20' and '45%' as numbers; with units=True also '80 km/hr'."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        d = Decimal(str(v))
        return d if d.is_finite() else None
    s = str(v).strip()
    if len(s) > MAX_DIGITS:
        return None
    m = _NUM.match(s) or (_NUM_UNIT.match(s) if units else None)
    return Decimal(m[1] + m[2].replace(",", "") + (m[3] or "")) if m else None


def slash_order(values: list[Any], default: str) -> tuple[str, bool] | None:
    """Whether a column writes 1/02/2024 as "dmy" or "mdy", judged by the numbers over 12, and whether that is certain.
    None when it has no such dates."""
    found = [(int(m[1]), int(m[2])) for v in values if (m := _SLASH.match(str(v or "").strip()))]
    if not found:
        return None
    dmy, mdy = any(a > 12 for a, _ in found), any(b > 12 for _, b in found)
    return ("dmy" if dmy else "mdy", True) if dmy != mdy else (default, False)


def to_date(v: Any, order: str = "dmy") -> tuple[int, ...] | None:
    """(year, month[, day]) from ISO text, or from day/month/year or month/day/year text as `order` says."""
    s = str(v).strip() if v is not None else ""
    if m := _ISO.match(s):
        parts = tuple(int(x) for x in m.groups() if x)
    elif m := _SLASH.match(s):
        parts = (int(m[3]), int(m[2]), int(m[1])) if order == "dmy" else (int(m[3]), int(m[1]), int(m[2]))
    else:
        return None
    if not 1 <= parts[0] <= 9999 or not 1 <= parts[1] <= 12:
        return None
    if len(parts) == 3 and not 1 <= parts[2] <= monthrange(parts[0], parts[1])[1]:
        return None
    return parts


class Range:
    """One column's {"gte": .., "lt": ..} filter. `unreadable` counts values that could not be compared."""

    def __init__(self, column: str, spec: dict[str, Any]):
        self.column = column
        self.unreadable = self.blank = self.compared = 0
        self.examples: list[str] = []
        if not spec or (bad := [k for k in spec if k not in RANGE_OPS]):
            raise ValueError(f"Range filters use {', '.join(RANGE_OPS)}" + (f", not {bad}" if spec else ""))
        self.spec = spec
        self.use_order("dmy")

    def use_order(self, order: str) -> None:
        self.order = order
        self.bounds = []
        for op, raw in self.spec.items():
            date, num = to_date(raw, self.order), to_number(raw)
            if date is None and num is None:
                raise ValueError(f"{op} needs a number or a date such as 2024-07-01, not {raw!r}")
            # On a date column a bare number means a year.
            self.bounds.append((RANGE_OPS[op], num, date or ((int(num),) if num == int(num) else None)))

    def matches(self, v: Any) -> bool:
        if v is None or (isinstance(v, str) and not v.strip()):
            self.blank += 1
            return False
        date = to_date(v, self.order)
        num = None if date else to_number(v, units=True)
        ok = True
        for op, bnum, bdate in self.bounds:
            if date and bdate and len(date) >= len(bdate):
                # Compare at the bound's precision, so lte 2024 includes all of 2024.
                ok = ok and op(date[:len(bdate)], bdate)
            elif num is not None and bnum is not None:
                ok = ok and op(num, bnum)
            else:
                self.unreadable += 1
                if len(self.examples) < 3 and str(v) not in self.examples:
                    self.examples.append(str(v))
                return False
        self.compared += 1
        return ok


class GroupKey:
    """A column, or year(column) / month(column) of a date column."""

    def __init__(self, text: str, resolve: Callable[[str], str]):
        self.part = None
        self.order = "dmy"
        self.unreadable = 0
        m = _CALL.match(text)
        if m and m[1].lower() in ("year", "month"):
            try:
                self.column = self.label = resolve(text)  # a column really called "Year (x)"
                return
            except Exception:
                self.part = m[1].lower()
                self.column = resolve(m[2].strip())
                self.label = f"{self.part}({self.column})"
        else:
            self.column = self.label = resolve(text)

    def value(self, v: Any, numeric: bool | None) -> Any:
        if self.part is None:
            return coerce(v, numeric)
        d = to_date(v, self.order)
        if d is None:
            if v is not None and str(v).strip():
                self.unreadable += 1
            return None
        return d[0] if self.part == "year" else f"{d[0]:04d}-{d[1]:02d}"


class Metric:
    def __init__(self, text: str, resolve: Callable[[str], str]):
        self.column: str | None = None
        self.order = "dmy"
        self.kind: type | None = None
        self.unreadable = 0
        self.readable = 0
        self.examples: list[str] = []
        if norm(text) in ("count", "count()", "count(*)"):
            self.fn = self.label = "count"
            return
        m = _CALL.match(text)
        if not m or m[1].lower() not in METRICS:
            raise ValueError(f"Unknown metric {text!r}. Use count, " + ", ".join(f"{f}(column)" for f in METRICS))
        self.fn = m[1].lower()
        self.column = resolve(m[2].strip())
        self.label = f"{self.fn}({self.column})"

    def read(self, v: Any) -> Any:
        """The value to accumulate, or None to skip it."""
        if self.fn == "count":
            return 1
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        if self.fn == "count_distinct":
            return v
        n: Any = to_number(v)
        if self.fn in ("min", "max"):
            # Dates work too, ordered as dates and returned as written. A column is one or the other.
            if n is None and (d := to_date(v, self.order)):
                n = (d, str(v).strip())
            if n is not None:
                self.kind = self.kind or type(n)
                n = n if isinstance(n, self.kind) else None
        if n is None:
            self.unreadable += 1
            if len(self.examples) < 3 and str(v) not in self.examples:
                self.examples.append(str(v))
        else:
            self.readable += 1
        return n

    def start(self) -> Any:
        return {"count": 0, "count_distinct": set()}.get(self.fn) if self.fn != "avg" else (Decimal(0), 0)

    def add(self, state: Any, v: Any) -> Any:
        if v is None:
            return state
        if self.fn == "count":
            return state + 1
        if self.fn == "count_distinct":
            state.add(v)
            return state
        if self.fn == "avg":
            return state[0] + v, state[1] + 1
        if state is None:
            return v
        return state + v if self.fn == "sum" else min(state, v) if self.fn == "min" else max(state, v)

    def result(self, state: Any) -> Any:
        if self.fn == "count":
            return state
        if self.fn == "count_distinct":
            return len(state)
        if self.fn == "avg":
            state = round(state[0] / state[1], 6) if state[1] else None
        if state is None:
            return None
        if isinstance(state, tuple):
            return state[1]
        return int(state) if state == state.to_integral_value() else float(state)
