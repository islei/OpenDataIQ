---
title: Data and limits
nav_order: 6
---

# Data and limits

## Freshness labels

Each dataset gets a label for how current it is. It is based on the update schedule and dates the portal records, not on when the dataset's page was last edited.

| Label | Meaning |
|---|---|
| `current`{: .label-good } | Up to date for its schedule |
| `overdue`{: .label-warn } | The next release is late, but this is still the latest data |
| `stale`{: .label-warn } | Long overdue, and probably no longer maintained |
| `old`{: .label-warn } | No known schedule, and the newest date is more than five years ago |
| `static`{: .label-plain } | A one-off release, with no updates planned |
| `unknown`{: .label-plain } | The portal doesn't record enough to tell |

CKAN has no standard field for this, so expect many `unknown` labels on portals that don't record a schedule.

## What can be read

| Data | Search and filter | Totals and charts | Rows only |
|---|:---:|:---:|:---:|
| Tables in the portal's datastore | Yes | Yes | Yes |
| Other CSV and Excel files, also in a ZIP | No | No | About the first 15 MB |
| Map files (GeoJSON, SHP, KML) and web map services | No | No | No |

Map files can be found, but not read. Maps can be drawn only from tables with latitudes and longitudes, not from shapes or projected coordinates.

Some portals have no datastore, or only let people who sign in read it. OpenDataIQ can't sign in to portals.

## Large tables

Totals cover every matching row, up to 1.5 million. Some portals send only 1,000 rows at a time, and there the limit is 250,000. Past the limit, OpenDataIQ refuses rather than give a partial total. Large tables can take about a minute.

## How messy data is handled

- **Dates such as 1/02/2024:** the column is checked to see whether the day or month comes first. If it doesn't show, the [date order setting](settings.md) decides and the answer says so.
- **Numbers stored as text** are treated as numbers. Columns the publisher declares as text, such as postcodes, are left alone.
- **Files without a name** are called after their filename, description or format, and marked "no name given".
- **Coordinates** are read from latitude and longitude columns, or from text ending in `(latitude, longitude)`.

## Accuracy

OpenDataIQ reports where figures come from. It can't tell whether the publisher's figures are right, and AI assistants can misread data. Check the source before relying on an answer.

## Privacy

The server runs on your computer. It contacts:

- the portals on your list
- the sites holding files you preview
- OpenStreetMap, for map backgrounds, which can tell that service roughly which area you are looking at

Your questions and the results are also handled by the AI app you use, under its own privacy terms.

Files are not read from private network addresses or your own computer, except at the address of a portal on your list.

## Licences

OpenDataIQ's code is under the [MIT licence](https://github.com/islei/OpenDataIQ/blob/main/LICENSE). Each dataset has its own licence, set by its publisher, so check it before you reuse the data.
