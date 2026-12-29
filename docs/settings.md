---
title: Settings
nav_order: 4
---

# Settings

Most people only need a portal address. In the Claude Desktop extension, the portal addresses and names are on its settings page. In other setups, all of these are environment variables.

| Variable | Default | What it does |
|---|---|---|
| `CKAN_URL` | *(none)* | Portal addresses, separated by commas. Ignored if addresses are given on the command line |
| `CKAN_PORTAL_NAME` | The portal's own title | What to call the portal in answers |
| `CKAN_SITE_URL` | Same as the portal | Address for links to datasets, if the portal's API is on another address |
| `CKAN_GROUP` | *(none)* | Limits searches to one topic group by default |
| `CKAN_LANGUAGE` | `en` | Preferred language, where titles and descriptions come in several |
| `CKAN_DATE_ORDER` | `dmy` | How to read dates like 1/02/2024 when the column doesn't show which comes first: `dmy` or `mdy` |
| `CKAN_PORTALS_FILE` | [See below](#where-your-portals-are-saved) | Where to save changes made on the Portals page |

## Example

```json
{
  "mcpServers": {
    "open-data": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/OpenDataIQ", "opendataiq"],
      "env": {
        "CKAN_URL": "https://open.canada.ca/data",
        "CKAN_PORTAL_NAME": "Canada",
        "CKAN_LANGUAGE": "fr"
      }
    }
  }
}
```

## Settings for several portals

Write `address=value` for each portal, separated by commas:

```sh
CKAN_PORTAL_NAME="data.gov.au/data=Australia, open.canada.ca/data=Canada"
```

- **Name, site and group** need this form if you have several portals, or for a portal added on the Portals page. A value without an address is used only when the settings list exactly one portal, and only for that one.
- **Language and date order** can be given either way. A value without an address applies to every portal.

## Where your portals are saved

Changes made on the Portals page are saved in `portals.json`:

| System | Folder |
|---|---|
| Windows | `%APPDATA%\opendataiq` |
| Mac | `~/Library/Application Support/opendataiq` |
| Linux | `~/.config/opendataiq` |

The file holds each portal's address, name and dataset count, along with which portals you removed and which one opens first.
