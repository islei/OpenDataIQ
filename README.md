# OpenDataIQ

<!-- mcp-name: io.github.islei/opendataiq-ckan-open-data -->

**Open Data Explorer for CKAN**

An MCP server that lets AI assistants find, read and cite open data from any [CKAN](https://ckan.org) portal. CKAN is the software behind many city, state and national data portals. Use it with one portal or as many as you like. It works with Claude, VS Code with GitHub Copilot, Goose, and other apps that can run local MCP servers.

Connects to the CKAN data portals you choose, searches the datasets, reads and analyses the data tables.

<img src="https://raw.githubusercontent.com/islei/OpenDataIQ/main/docs/images/demo.gif" alt="Typing &quot;Open OpenDataIQ&quot; in Claude opens the explorer in the chat. Then searching Canada's open data portal for electric vehicles, opening a dataset and asking two questions about it: a bar chart shows which car models had the most incentive requests, and a line chart shows requests peaking in April 2026, halving in May and climbing again from August, each followed by the main findings and the source. Next, selecting a row in one of the files and clicking Ask about this row gives an explanation of that row, and doing the same for a column in the Table structure tab explains what its codes mean. Last, the expand button opens the explorer in its own pane beside the chat" width="700">

Search for a dataset, ask questions about it, ask about a single row, and open the explorer beside the chat.

Ask questions like:

- "What data do you have?"
- "Is there any data on air quality?"
- "How have school class sizes changed since 2019?"
- "Compare library visits by branch in a bar chart."
- "Which bus stops have the most passengers getting on?"
- "Show the traffic counts within 500 m of Toronto City Hall on a map."
- "Explain this record."
- "What does each column in this table mean?"
- "What values can the status column have?"
- "Is this dataset still being updated?"
- "What licence does this dataset have, and can I reuse it?"

## Install

### Claude Desktop

For Windows and Mac:

1. Download [OpenDataIQ.mcpb](https://github.com/islei/OpenDataIQ/releases/latest/download/OpenDataIQ.mcpb).
2. In Claude Desktop, open **Settings → Desktop app → Extensions → Advanced settings** and click **Install Extension**.
3. Select the file you downloaded, then click **Install**.
4. Enter one or more portal addresses, separated by commas, such as `https://data.gov.au/data, https://discover.data.vic.gov.au, https://open.canada.ca/data`. You can also leave this empty and enter it later.

   <img src="https://raw.githubusercontent.com/islei/OpenDataIQ/main/docs/images/settings.png" alt="The OpenDataIQ page in Claude's settings, with boxes for portal addresses and portal name" width="700">

5. Start a new chat and ask a question, or type "open OpenDataIQ" to browse the data. See [Usage](#usage).

The first start may take a minute while it downloads Python libraries.

### Other ways to install

You can install OpenDataIQ with **uv** or **pip**. Either way, download or clone this repository first.

In the examples, replace `/path/to/OpenDataIQ` with where this folder is. On Windows, write the path with forward slashes, such as `C:/Projects/OpenDataIQ`.

#### Option 1: uv (recommended)

[uv](https://docs.astral.sh/uv/getting-started/installation/) fetches Python 3.12+ and the libraries for you. To install uv:

```sh
# Windows
winget install --id=astral-sh.uv -e

# macOS
brew install uv

# Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Then open a new terminal and check that `uv --version` works. If your MCP app was already open, restart it so it can find uv.

**Claude Code**

```sh
claude mcp add open-data -s user -- uv run --directory /path/to/OpenDataIQ opendataiq https://data.gov.au/data https://discover.data.vic.gov.au https://open.canada.ca/data
```

**Other MCP apps**: add a local (stdio) server with the command `uv` and the arguments
`run --directory /path/to/OpenDataIQ opendataiq`, followed by the portal addresses.

#### Option 2: pip

You need Python 3.12+. From this folder, run:

```sh
# Windows
py -m venv .venv
.venv\Scripts\python.exe -m pip install .

# macOS and Linux
python3 -m venv .venv
.venv/bin/python -m pip install .
```

**Claude Code**

```sh
# Windows
claude mcp add open-data -s user -- /path/to/OpenDataIQ/.venv/Scripts/opendataiq.exe https://data.gov.au/data https://discover.data.vic.gov.au https://open.canada.ca/data

# macOS and Linux
claude mcp add open-data -s user -- /path/to/OpenDataIQ/.venv/bin/opendataiq https://data.gov.au/data https://discover.data.vic.gov.au https://open.canada.ca/data
```

**Other MCP apps**: add a local (stdio) server with the program's path from the example above as the command, and the portal addresses as the arguments.

#### After installing

In Claude Code, `-s user` makes the server available in every folder. Run `claude mcp list` to check that it connects, then start a new chat.

A portal's address can be its home page, the address of any dataset, or its API. If the site is under a path, include it: `https://open.canada.ca/data`.

## Usage

You need at least one portal before you can ask questions.

### Browse the data

Type "open OpenDataIQ" to open the explorer, a window in the chat for looking through datasets and managing your portals.
It appears in apps that support [MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview), such as Claude Desktop,
VS Code with GitHub Copilot, and Goose. Other apps give you the same information as text.

<img src="https://raw.githubusercontent.com/islei/OpenDataIQ/main/docs/images/open-opendataiq.png" alt="Typing &quot;open OpenDataIQ&quot; in Claude opens the explorer, here showing the publishers on Canada's open data portal with their dataset counts" width="700">

Choose a publisher or topic to see its datasets, or search for one:

<img src="https://raw.githubusercontent.com/islei/OpenDataIQ/main/docs/images/datasets-list.png" alt="A list of Health Canada's datasets in the explorer, each with a short description and how current it is" width="700">

Choose a dataset to see its files and ask about it:

<img src="https://raw.githubusercontent.com/islei/OpenDataIQ/main/docs/images/dataset.png" alt="A dataset's page in the explorer, with a box to ask about it, suggested questions and a list of its files" width="700">

Open a file to see its rows. Select one in the **Data** tab and click **Ask about this row** to have it explained. To ask
about a column, select it in the **Table structure** tab.

### Ask a question

Ask in the chat, or open a dataset in the explorer and ask about it there. For example, ask for a trend:

<img src="https://raw.githubusercontent.com/islei/OpenDataIQ/main/docs/images/ask-question.png" alt="A class size dataset in the explorer, with the question Show me the trend since 2015 typed in the box" width="700">

You get a chart, the main findings and a link to the source:

<img src="https://raw.githubusercontent.com/islei/OpenDataIQ/main/docs/images/trend-answer.png" alt="A line chart of average class sizes in British Columbia's public schools since 2015/16, followed by a table, the main findings and the source" width="700">

Another example of data analysis:

<img src="https://raw.githubusercontent.com/islei/OpenDataIQ/main/docs/images/compare-question.png" alt="A wildfire dataset in the explorer, with a question typed in the box asking which jurisdiction has the most wildfires" width="700">

You get a bar chart, a ranking and a link to the source:

<img src="https://raw.githubusercontent.com/islei/OpenDataIQ/main/docs/images/compare-answer.png" alt="A bar chart of the ten Canadian jurisdictions with the most wildfires from 1990 to 2019, led by British Columbia, followed by a ranking table, notes and the source" width="700">

Or open a file, select a row and click **Ask about this row**:

<img src="https://raw.githubusercontent.com/islei/OpenDataIQ/main/docs/images/row-question.png" alt="The rows of a wildfire file in the explorer, with one row selected and the Ask about this row button below" width="700">

You get the record explained in plain English:

<img src="https://raw.githubusercontent.com/islei/OpenDataIQ/main/docs/images/row-answer.png" alt="An explanation of one row: Alberta had 347 wildfires of 0.11 to 1.0 hectares in 1990, compared with other sizes, years and places, with the source" width="700">

To understand a column, select it in the **Table structure** tab and click **Ask about this column**.

### Manage your portals

Add, rename or remove portals on the explorer's **Portals** page:

<img src="https://raw.githubusercontent.com/islei/OpenDataIQ/main/docs/images/portals.png" alt="The explorer's Portals page, listing one portal with Open, Rename and Remove buttons, and a box to add another" width="700">

- A portal is added by its address, after checking that it works. Changes apply at once.
- You can also set the portal the explorer opens on.
- A name given there is used instead of the one in the settings. Leave it empty to go back.

With several portals, ask about one by name, or don't name one and it searches them all. Every answer says which portal it
came from. The **picker** beside the search box switches between portals, or to "All portals". It changes what the explorer
shows, not what the assistant uses for questions you type yourself.

Only you can change the list: the assistant can't, and it can only use portals on it. In apps without the explorer, change the
addresses in the settings.

Changes made on the Portals page are saved in `portals.json`, in `%APPDATA%\opendataiq` on Windows,
`~/Library/Application Support/opendataiq` on a Mac and `~/.config/opendataiq` on Linux. It holds addresses, names and
dataset counts. A portal from the settings that you remove there stays off the list until you add it again.

## Settings

| Variable | Default | Effect |
|---|---|---|
| `CKAN_URL` | *(none)* | The portals' addresses, separated by commas, if they aren't given on the command line |
| `CKAN_PORTAL_NAME` | the portal's own title | What to call the portal in answers |
| `CKAN_SITE_URL` | same as the portal | Address for links to datasets, for portals whose API is on another address. Links are `<address>/dataset/<name>` |
| `CKAN_GROUP` | *(none)* | Limit searches to one topic group by default |
| `CKAN_LANGUAGE` | `en` | Preferred language where titles and descriptions come in several |
| `CKAN_DATE_ORDER` | `dmy` | How to read dates like 1/02/2024 when a column doesn't show which comes first: `dmy` or `mdy` |
| `CKAN_PORTALS_FILE` | see above | Where to save changes made on the Portals page |

With several portals, or for one added on the Portals page, write name, site and group as `address=value`,
separated by commas: `CKAN_PORTAL_NAME="data.gov.au/data=Australia, discover.data.vic.gov.au=Victoria, open.canada.ca/data=Canada"`. A value without an address is used
only when the settings list exactly one portal, and only for that one. Language and date order can be given either way.

## Tools

| Tool | What it does |
|---|---|
| `ckan_browse_datasets` | An explorer in the chat: topics, publishers or tags with dataset counts, search, filters, and each dataset's files with their columns, links and rows |
| `ckan_search_datasets` | Keyword search, optionally by topic group, publisher or file format |
| `ckan_get_dataset` | Description, licence, freshness and the dataset's files with ids and periods |
| `ckan_describe_table` | Columns with types and definitions, row count and sample rows |
| `ckan_list_values` | Distinct values of a column, for building exact filters |
| `ckan_query_table` | Filtered (exact or range), sorted, paged rows; with `near`, only rows within a radius of a point |
| `ckan_aggregate_table` | Counts, sums, averages, min/max by group over all matching rows |
| `ckan_show_chart` | Line chart or ranked bars of the same totals, drawn in the chat |
| `ckan_show_map` | A table's rows as points on a map in the chat, for tables with coordinates |
| `ckan_preview_file` | Rows of a CSV or Excel file that isn't queryable, also inside a ZIP |

The explorer, charts and maps need an app that supports
[MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview). Others get the same information as text.

## How it deals with differences between portals

- **Freshness:** CKAN has no standard field for how often data is updated or what period it covers. The server knows the
  names used by a number of portals (see `metadata.py`) and marks datasets `current`, `overdue`, `stale`, `old`,
  `static` or `unknown`. Expect many `unknown` on portals that don't record a schedule.
- **Page size:** some portals send only 1,000 rows at a time. The server reads as many pages as a total needs, up to
  1.5 million rows or 250 pages (250,000 rows on portals that send 1,000), and refuses larger ones rather than give a
  partial total.
- **Dates such as 1/02/2024:** the server looks at the column to see whether the day or the month comes first. If the
  column doesn't show it, `CKAN_DATE_ORDER` decides and the answer says so.
- **Numbers stored as text** are returned and sorted as numbers. Columns the publisher declares as text, such as
  postcodes, are left alone.
- **Files without a name** are called after their filename, or else their description or format, and marked "no name
  given".
- **Coordinates** are read from latitude and longitude columns, or from a text column that ends in
  `(latitude, longitude)`, such as an address followed by its position.
- **Part-years** in trends are listed in `incomplete`, so they aren't read as a fall.

## Limits

- Only tables in the portal's datastore can be queried. Some portals have no datastore, or only let people who
  sign in read it, which this server can't do. Other CSV and
  Excel files can be read page by page, up to about the first 15 MB, without filters or totals.
- Map files (GeoJSON, SHP, KML…) and web map services can be found but not read. `ckan_show_map` draws only tables with
  latitudes and longitudes, not projected coordinates or shapes.
- Files are not read from private network addresses or this computer, except at the address of a portal on your list.
- `near` takes coordinates, not addresses: there is no address lookup that covers every portal.
- Text filters are exact and case-sensitive. Use `ckan_list_values` to see valid values.
- Newer and older files of one dataset are told apart only where the portal records each file's period.
- The server reports where numbers come from. It cannot tell whether the publisher's figures are right.

**Privacy:** the server runs on your computer. It contacts the portals on your list and the sites holding files you preview. Maps load
their background from OpenStreetMap, which can tell that service roughly which area is being looked at.

## Development

```sh
uv sync
uv run pytest                                             # offline tests, HTTP mocked
uv run python eval/live_check.py                          # checks against seven live portals
uv run python eval/live_check.py https://data.example.org  # or against one you want to use
npx @anthropic-ai/mcpb pack . dist/OpenDataIQ.mcpb            # Claude Desktop bundle; it asks for the portals' addresses
```

Keep the version the same in `manifest.json`, `pyproject.toml` and `__init__.py`.

## Licence

Code: [MIT](https://github.com/islei/OpenDataIQ/blob/main/LICENSE). Data is published under each dataset's own licence. This project is not affiliated with CKAN or
with any portal.
