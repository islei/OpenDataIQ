"""Update schedules and coverage periods, which every portal records in its own way.

CKAN itself has no field for either. Portals add them as extra fields under names of their own, at the top level or in
`extras`, so the names seen on real portals are listed here. A portal that uses another name loses only the
freshness check: add the name to the list.
"""
from __future__ import annotations

import math
import re
from datetime import date
from typing import Any

from .text import norm

# Names without case, spaces, "_" and "-", in order of preference.
FREQUENCY = ("updatefrequency", "accrualperiodicity", "dataupdatefrequency", "refreshrate", "frequency", "updatefreq",
             "frequencyofupdate", "maintenanceandupdatefrequency", "frequencyupdate")
START = ("periodstart", "temporalstart", "temporalcoveragefrom", "temporalcoveragestart", "temporalfrom",
         "timeperiodcoveragestart", "temporalstartdate", "coveragestart", "temporalextentbegin")
END = ("periodend", "temporalend", "temporalcoverageto", "temporalcoverageend", "temporalto", "timeperiodcoverageend",
       "temporalenddate", "coverageend", "temporalextentend")
SPAN = ("temporalcoverage", "temporal", "datasetdate")            # "2020-01-01/2024-12-31", "[2020-01-01 TO *]"
UPDATED = ("lastrefreshed", "lastmodified", "modified", "datemodified", "dcatmodified")

DAYS = {"continuous": 1, "continual": 1, "cont": 1, "updatecont": 1, "realtime": 1, "live": 1, "hourly": 1, "daily": 1,
        "daily2": 1, "twicedaily": 1, "weekdays": 3, "weekly": 7, "weekly2": 4, "weekly3": 3, "semiweekly": 4,
        "fortnightly": 14, "biweekly": 14, "everytwoweeks": 14, "semimonthly": 16, "monthly2": 16, "monthly3": 11,
        "monthly": 31, "bimonthly": 62, "quarterly": 92, "everythreemonths": 92, "annual3": 122, "biannual": 183,
        "biannually": 183, "semiannual": 183, "semiannually": 183, "annual2": 183, "halfyearly": 183,
        "sixmonthly": 183, "everysixmonths": 183, "annual": 366, "annually": 366, "yearly": 366, "everyyear": 366,
        "biennial": 731, "biennially": 731, "everytwoyears": 731, "triennial": 1096, "quadrennial": 1461,
        "quinquennial": 1827, "everyfiveyears": 1827, "decennial": 3653}
NEVER = {"never", "notplanned", "static", "oneoff", "onceoff", "once", "onetime", "noupdates", "notupdated",
         "willnotbeupdated", "historical", "completed", "discontinued"}
# EU frequency codes used by DCAT portals.
_SHORT = {"D": "daily", "W": "weekly", "M": "monthly", "Q": "quarterly", "A": "annual"}
_DURATION = re.compile(r"^(?:R\d*/)?P(?:(\d+(?:\.\d+)?)([YMWD])|T.+)$", re.I)
_UNIT_DAYS = {"Y": 366, "M": 31, "W": 7, "D": 1}
_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def field(record: dict, names: tuple[str, ...]) -> Any:
    """The first of these fields that has a value, from the record itself or its `extras`."""
    found = {norm(str(e.get("key"))): e.get("value") for e in record.get("extras") or [] if isinstance(e, dict)}
    found |= {norm(k): v for k, v in record.items() if v not in (None, "", [], {})}
    return next((found[n] for n in names if found.get(n) not in (None, "", [], {})), None)


def frequency(package: dict) -> tuple[str, int | None, bool]:
    """How often new data is due: in words, in days if that is known, and whether none is planned."""
    raw = field(package, FREQUENCY)
    if isinstance(raw, list):
        raw = raw[0]
    if raw is None or isinstance(raw, dict):
        return "unknown", None, False
    text = str(raw).strip()
    if "://" in text:
        text = re.split(r"[/#]", text.rstrip("/"))[-1]  # http://…/authority/frequency/MONTHLY
        text = _SHORT.get(text, text)
    if re.fullmatch(r"-?\d+", text):                    # a number of days, with codes below one
        days = int(text)
        return {0: ("live", 1, False), -1: ("never", None, True)}.get(days, ("as needed", None, False)) \
            if days < 1 else (_every(days), days, False)
    if m := _DURATION.match(text):
        if not m[1]:
            return "hourly", 1, False
        days = max(1, math.ceil(float(m[1]) * _UNIT_DAYS[m[2].upper()]))
        return _every(days), days, False
    key = re.sub(r"[^a-z0-9]", "", text.lower())
    return text, DAYS.get(key), key in NEVER


def _every(days: int) -> str:
    for words, low, high in (("daily", 1, 1), ("weekly", 7, 7), ("fortnightly", 14, 14), ("monthly", 28, 31),
                             ("quarterly", 90, 93), ("twice a year", 180, 186), ("annually", 360, 366)):
        if low <= days <= high:
            return words
    return f"every {days} days"


def _day(v: Any) -> str | None:
    m = _ISO_DAY.match(str(v or ""))
    try:
        return date.fromisoformat(m[0]).isoformat() if m else None
    except ValueError:
        return None


def period(record: dict) -> tuple[str | None, str | None]:
    """First and last day covered, as far as they are recorded as ISO dates."""
    start, end = _day(field(record, START)), _day(field(record, END))
    if not (start or end) and isinstance(span := field(record, SPAN), str):
        sides = re.split(r"\s+to\s+|/", span[:200].strip("[] "), maxsplit=1, flags=re.I)
        if len(sides) == 2:
            start, end = _day(sides[0]), _day(sides[1])
    return start, end


def updated(package: dict) -> str | None:
    """When the publisher says the data last changed. metadata_modified is not it: any edit or sync bumps that."""
    return _day(field(package, UPDATED))


def with_periods(resource: dict) -> dict:
    """The file's record with its period under one name, whatever the portal calls it."""
    start, end = period(resource)
    return {**resource, "period_start": start, "period_end": end}
