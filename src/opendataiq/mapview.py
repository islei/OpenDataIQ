"""Shape rows for the in-chat map: colour groups, bounds, background tiles and a summary for the model."""
from __future__ import annotations

import math
from collections import Counter
from typing import Any

MAX_GROUPS = 6            # colours; more values are shown as the largest five and Other
DEFAULT_POINTS, MAX_POINTS = 500, 1000
DEFAULT_COLUMNS = 8       # shown for a selected record when no columns are asked for
SAMPLE = 10               # records repeated in the model's summary
ROUND = 6                 # decimal places of a coordinate, about 0.1 m
TILE_SITE = "https://tile.openstreetmap.org"
BASEMAP = {"url": TILE_SITE + "/{z}/{x}/{y}.png", "credit": "© OpenStreetMap contributors",
           "link": "https://www.openstreetmap.org/copyright"}


def metres_to_degrees(m: float) -> float:
    return m / 111_320


def bounds(points: list[list[float]], centre: dict | None) -> list[float] | None:
    """[west, south, east, north] around every point and the searched circle."""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    if centre:
        r = centre.get("radius_m") or 0
        dlat = metres_to_degrees(r)
        dlon = dlat / max(0.1, math.cos(math.radians(centre["latitude"])))
        xs += [centre["longitude"] - dlon, centre["longitude"] + dlon]
        ys += [centre["latitude"] - dlat, centre["latitude"] + dlat]
    if not xs:
        return None
    return [min(xs), min(ys), max(xs), max(ys)]


def groups(values: list[Any], names: dict[str, str] | None = None) -> tuple[list[dict], list[int]]:
    """Colour groups, largest first, and each value's group. Past MAX_GROUPS the smallest share one, Other."""
    names = names or {}
    label = ["(blank)" if v is None or v == "" else names.get(str(v), str(v)) for v in values]
    counts = Counter(label)
    order = sorted(counts, key=lambda k: (-counts[k], k))
    if len(order) > MAX_GROUPS:
        kept = order[:MAX_GROUPS - 1]
        other = sum(counts[k] for k in order[MAX_GROUPS - 1:])
        out = [{"name": k, "count": counts[k]} for k in kept] + [{"name": "Other", "count": other, "other": True}]
    else:
        out = [{"name": k, "count": counts[k]} for k in order]
    at = {g["name"]: i for i, g in enumerate(out)}
    other_at = len(out) - 1
    return out, [at.get(k, other_at) for k in label]


def default_columns(names: list[str], skip: set[str], first: list[str]) -> list[str]:
    rest = [n for n in names if n not in skip and n not in first and n != "_id"]
    return list(dict.fromkeys(first + rest))[:max(DEFAULT_COLUMNS, len(first))]


def summary(out: dict, display: str) -> dict:
    """What the model is told: the same figures without the coordinates, which only the page needs."""
    view = out["map"]
    told = {"map": {k: view[k] for k in ("title", "subtitle") if k in view},
            "display": display, "total_matching": out.get("total_matching"), "shown": len(out["features"])}
    if view.get("color_by"):
        told["groups"] = {"column": view["color_by"],
                          "counts": [[g["name"], g["count"]] for g in view.get("groups") or []]}
    told["columns"] = view["columns"]
    told["rows"] = [f["p"] for f in out["features"][:SAMPLE]]
    if len(out["features"]) > SAMPLE:
        told["rows_note"] = f"The first {SAMPLE} records shown on the map. The page lists them all."
    for k in ("notes", "source"):
        if out.get(k):
            told[k] = out[k]
    return told
