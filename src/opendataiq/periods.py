"""Which year or month groups are incomplete, so a part-year is not read as a collapse."""
from __future__ import annotations

import re
from calendar import monthrange
from datetime import date
from statistics import median
from typing import Any

from .compute import to_date
from .text import norm

SLACK_DAYS = {"year": 31, "month": 5}  # quiet last days, and tables stamped with the first of each month
RECENT_DAYS = 365        # only data that ends this recently can still be filling in
TAIL_MONTHS = 6
MIN_USUAL_ROWS = 20      # below this, a low month is likely to be chance


def year_column(column: str, attribute: dict | None) -> bool:
    """A plain calendar-year column. Financial years cannot be judged from the calendar."""
    about = " ".join(str((attribute or {}).get(k) or "") for k in ("label", "definition"))
    return norm(column) in ("year", "calendaryear") and not re.search("financ|fiscal", about, re.I)


def bucket_dates(value: Any, unit: str) -> tuple[date, date] | None:
    """First and last day of a group: 2024 or '2024-06'."""
    if unit == "year":
        return (date(value, 1, 1), date(value, 12, 31)) if isinstance(value, int) and 1 <= value <= 9999 else None
    if not (m := re.fullmatch(r"(\d{4})-(\d{2})", str(value))):
        return None
    y, mo = int(m[1]), int(m[2])
    return date(y, mo, 1), date(y, mo, monthrange(y, mo)[1])


def edge(value: Any, last: bool) -> date | None:
    """A table's first or last date. Only ISO dates: the portal sorts text, which misorders 31/01/2024."""
    if value is None or "/" in str(value) or not (p := to_date(value)):
        return None
    days = monthrange(p[0], p[1])[1]
    if last and (len(p) == 2 or p[2] == 1):  # a month, or a month stamped as its first day
        return date(p[0], p[1], days)
    return date(p[0], p[1], p[2] if len(p) == 3 else 1)


def find_incomplete(rows_in: dict[Any, int], unit: str, start: date | None, end: date | None,
                    today: date) -> list[dict[str, Any]]:
    """[{"value", "reason"}] for groups the data covers only partly, or that still seem to be filling in."""
    found: dict[Any, str] = {}
    dated = sorted((b[0], b[1], v) for v in rows_in if (b := bucket_dates(v, unit)))
    slack = SLACK_DAYS[unit]
    for first, last, v in dated:
        if end and (last - end).days > slack:
            found[v] = f"the data ends {end.isoformat()}"
        elif start and (start - first).days > slack:
            found[v] = f"the data starts {start.isoformat()}"
    if unit == "month" and end and (today - end).days <= RECENT_DAYS:
        earlier = [rows_in[v] for _, _, v in dated[:-TAIL_MONTHS]][-12:]
        usual = median(earlier) if len(earlier) >= TAIL_MONTHS else 0
        if usual >= MIN_USUAL_ROWS:
            for first, _, v in reversed(dated[-TAIL_MONTHS:]):
                if rows_in[v] >= usual / 2 or (end - first).days > 31 * TAIL_MONTHS:
                    break
                found.setdefault(v, f"far fewer rows than the usual {usual:,.0f}, so probably still being filled in")
    return [{"value": v, "reason": found[v]} for _, _, v in dated if v in found]
