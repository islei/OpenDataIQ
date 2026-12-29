"""Map files, images and web services: resources that hold no rows to read, and what to do about each."""
from __future__ import annotations

from .text import resource_format

MAP_FORMATS = {"SHP", "SHAPEFILE", "GDB", "FGDB", "FILEGDB", "GEODATABASE", "TAB", "MIF", "DXF", "DWG", "KML", "KMZ",
               "GEOJSON", "TOPOJSON", "GPKG", "GEOPACKAGE", "GML"}
IMAGE_FORMATS = {"ECW", "GEOTIFF", "TIFF", "TIF", "COG", "JPEG 2000", "JP2"}
SERVICES = {"WMS", "WFS", "WMTS", "WCS", "ESRI REST", "ARCGIS GEOSERVICES REST API", "ARCGIS_REST", "ARCGIS REST API",
            "OGC API"}
MAP_FILE_ENDS = (".shp", ".tab", ".mif", ".kml", ".geojson", ".gpkg", ".gdbtable")

ATTACH_MAP = ("This is a map file that can't be read here. Give the user its link, ask them to download it and attach it "
              "to this chat so you can work from it (GeoJSON, KML or zipped SHP work best). Reading it needs code "
              "execution to be turned on.")
IMAGES = ("These are maps or photos stored as large image files, which can't be read here. Give the user the link.")
SERVICE = ("This is a web map service for mapping software, not a file, and it can't be read here. Give the user the link.")
STEPS = {"attach": ATTACH_MAP, "image": IMAGES, "service": SERVICE}


def _kind(r: dict) -> str | None:
    fmt = resource_format(r)
    return ("attach" if fmt in MAP_FORMATS else "image" if fmt in IMAGE_FORMATS else "service" if fmt in SERVICES
            else None)


def next_step(r: dict) -> str | None:
    """What to do about a map resource, or None if it isn't one."""
    return STEPS.get(_kind(r) or "")


def access(p: dict) -> str | None:
    """How a dataset of nothing but maps can be used: "attach" a file, "image" or "service". None if it has others."""
    kinds = {None if r.get("datastore_active") else _kind(r) for r in p.get("resources") or []}
    if not kinds or None in kinds:
        return None
    return next(k for k in ("attach", "image", "service") if k in kinds)
