---
title: Tools
nav_order: 5
---

# Tools

Your assistant chooses these tools itself, so you don't need to know them to use OpenDataIQ. This page is for developers and anyone curious about how answers are made. All of the tools below only read data.

| Tool | What it does |
|---|---|
| `ckan_browse_datasets` | Opens the explorer: topics, publishers or tags, search, filters, and each dataset's files |
| `ckan_search_datasets` | Searches by keyword, optionally by topic group, publisher or file format |
| `ckan_get_dataset` | Gives a dataset's description, licence, freshness and files |
| `ckan_describe_table` | Gives a table's columns with types and definitions, row count and sample rows |
| `ckan_list_values` | Lists the distinct values of a column, for exact filters |
| `ckan_query_table` | Reads filtered and sorted rows, up to 1,000 at a time |
| `ckan_aggregate_table` | Counts, sums, averages, minimums and maximums over all matching rows, by up to 4 columns |
| `ckan_show_chart` | Draws a line chart or ranked bars in the chat |
| `ckan_show_map` | Draws a table's rows as points on a map, up to 1,000 |
| `ckan_preview_file` | Reads rows of a CSV or Excel file that isn't queryable, also inside a ZIP |

The explorer also uses `ckan_manage_portals` for its Portals page. It is reserved for the user's own clicks: apps that show the explorer keep it from the assistant, and in other apps the server refuses the call.

## A typical question

1. `ckan_search_datasets` finds datasets that match.
2. `ckan_get_dataset` shows how current one is and which files it has.
3. `ckan_describe_table` shows what the columns mean.
4. `ckan_aggregate_table` or `ckan_show_chart` works out the answer.

## Filters

The query, totals, chart and map tools take the same `filters`:

| To match | Write |
|---|---|
| One value | `{"Mode": "Tram"}` |
| Any of several | `{"Mode": ["Tram", "Bus"]}` |
| A range of numbers | `{"Year": {"gte": 2019, "lt": 2024}}` |
| A range of dates | `{"date": {"gte": "2023-07-01", "lt": "2024-07-01"}}` |

Text matches are exact and case-sensitive. Ranges use `gt`, `gte`, `lt` and `lte`.

## Rows near a point

The same tools take `near`, for tables with coordinates. The radius is in metres, up to 50,000:

```json
{"latitude": 43.6534, "longitude": -79.3841, "radius_m": 500}
```

## Grouping by date

Totals and charts can group a date column with `year(column)` or `month(column)`. Totals list part-periods in `incomplete`, so a year that isn't finished isn't read as a fall.
