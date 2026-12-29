"""Freshness and quality signals, so the model can tell current data from abandoned data.

`metadata_modified` is not used as a freshness signal: portal syncs bump it on datasets whose data
has not changed in years. The period the data covers is used instead, where the portal records one, falling back to when
a file held by the portal was last replaced, and then to the date the publisher gives.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from . import metadata

OLD_DAYS = 5 * 365


def _d(value: Any) -> date | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def is_historical(r: dict) -> bool:
    return str(r.get("historical")).lower() in ("true", "yes", "1")


def _files_updated(resources: list[dict]) -> date | None:
    """When a file the portal itself holds was last replaced. For a link, last_modified is about the link, not the data."""
    return max((d for r in resources if (r.get("datastore_active") or r.get("url_type") in ("upload", "datastore"))
                and (d := _d(r.get("last_modified")))), default=None)


def allowed_lag(interval: int) -> int:
    """Days past the end of the covered period before data counts as overdue.

    Two release intervals plus a publication delay of up to 90 days.
    """
    return 2 * interval + min(interval, 90)


def abandoned_after(interval: int) -> int:
    """Further days past allowed_lag before an overdue dataset counts as stale (abandoned)."""
    return max(365, 4 * interval)


def outgrown(package: dict, stated_end: date | None, replaced: date | None) -> bool:
    """Whether the stated end of the data was left behind: its file was replaced after later releases were due.
    A file is always uploaded some time after its period ends, so a later date alone says nothing."""
    _, interval, static = metadata.frequency(package)
    return bool(stated_end and replaced and interval and not static
                and (replaced - stated_end).days > allowed_lag(interval))


def file_replaced(resource: dict) -> date | None:
    return _files_updated([resource])


def freshness(package: dict, today: date | None = None) -> dict:
    """`package` has its resources' periods under period_start and period_end (metadata.with_periods)."""
    today = today or date.today()
    resources = package.get("resources") or []
    freq, interval, static = metadata.frequency(package)
    file_end = max((d for r in resources if (d := _d(r.get("period_end")))), default=None)
    stated_end, replaced = _d(metadata.period(package)[1]), _files_updated(resources)
    if left_behind := not file_end and outgrown(package, stated_end, replaced):
        stated_end, was = None, stated_end
    to = file_end or stated_end or replaced or _d(metadata.updated(package))
    out: dict[str, Any] = {"update_frequency": freq, "data_to": to.isoformat() if to else None}
    if to is None:
        out["status"] = "static" if static else "unknown"
        out["reason"] = ("One-off release; no updates are planned." if static else
                         "No coverage period or file date published.")
        return out
    # A dataset's own coverage end is typed by hand and often left behind, so a newer file counts as well.
    latest = max(to, replaced) if replaced and not file_end else to
    age = (today - latest).days
    ends = "the data ends" if file_end or latest == stated_end else "its newest date is"
    if static:
        out["status"] = "static"
        out["reason"] = "One-off release; no updates are planned."
    elif interval is not None:
        lag = allowed_lag(interval)
        if age > lag + abandoned_after(interval):
            out["status"] = "stale"
            out["reason"] = (f"Marked {freq} but {ends} {latest.isoformat()} ({age} days ago); "
                             "probably no longer maintained.")
        elif age > lag:
            out["status"] = "overdue"
            out["reason"] = (f"Marked {freq} but {ends} {latest.isoformat()}; "
                             "the next release is late. Still the most recent available.")
        else:
            out["status"] = "current"
    elif age > OLD_DAYS:
        out["status"] = "old"
        out["reason"] = f"{ends[0].upper()}{ends[1:]} {latest.isoformat()}, more than five years ago."
    else:
        out["status"] = "unknown"
        out["reason"] = f"Update schedule is '{freq}'; judge by data_to."
    if left_behind:
        out["data_to_is"] = "last update"
        out["note"] = (f"data_to is when a file was last replaced. The portal still says the data ends {was.isoformat()}, which "
                       "looks out of date: check the dates in the table.")
    elif not (file_end or stated_end):
        out["data_to_is"] = "last update"
        out["note"] = ("data_to is when a file was last replaced" if replaced else
                       "data_to is when the publisher says it last changed") + "; the coverage period is not published."
    elif latest > to:
        out["note"] = f"A file was replaced on {latest.isoformat()}, so the data may run past the stated data_to."
    return out


def latest_resource_ids(resources: list[dict]) -> set[str]:
    """Resources covering the newest period, when a dataset publishes a dated series of files.

    Several resources can share the newest period (e.g. Accident, Person and Vehicle tables), so
    all of them count as latest. Empty when there is no series (fewer than two distinct periods).
    """
    dated = [(d, r["id"]) for r in resources
             if r.get("id") and not is_historical(r) and (d := _d(r.get("period_end")))]
    if len({d for d, _ in dated}) < 2:
        return set()
    newest = max(d for d, _ in dated)
    return {rid for d, rid in dated if d == newest}
