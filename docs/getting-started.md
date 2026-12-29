---
title: Getting started
nav_order: 2
---

# Getting started

The quickest way to start is the Claude Desktop extension. For anything else, see [Other apps](#other-apps).

## Claude Desktop

For Windows and Mac:

1. Download [OpenDataIQ.mcpb](https://github.com/islei/OpenDataIQ/releases/latest/download/OpenDataIQ.mcpb).
2. In Claude Desktop, open **Settings → Desktop app → Extensions → Advanced settings** and click **Install Extension**.
3. Select the file you downloaded, then click **Install**.
4. Enter one or more portal addresses, separated by commas. You can also leave this empty and add portals later.

   ![The OpenDataIQ settings in Claude, with boxes for portal addresses and portal name](images/settings.png)

5. Start a new chat.

The first start may take a minute while it downloads Python libraries.

## Choose a portal

You need at least one CKAN portal. Here are three to try:

| Portal | Address |
|---|---|
| Australia | `https://data.gov.au/data` |
| Victoria, Australia | `https://discover.data.vic.gov.au` |
| Canada | `https://open.canada.ca/data` |

You can use a portal's home page, the address of any of its datasets, or its API address. If the site is under a path, include it, like `/data` in `https://open.canada.ca/data`.

## Ask your first question

1. Type **open OpenDataIQ**. The explorer opens in the chat.
2. Search for a topic, or choose a publisher.
3. Open a dataset and type a question about it, or pick a suggested one.

You can also skip the explorer and just ask, for example "Is there any data on air quality?"

Next: [Using OpenDataIQ](usage.md).

## Other apps

You can install OpenDataIQ from [PyPI](https://pypi.org/project/opendataiq/) with **uv** or **pip**. In the examples below, use the portals you want.

### Option 1: uv (recommended)

[uv](https://docs.astral.sh/uv/getting-started/installation/) fetches Python 3.12 or later and OpenDataIQ for you. To install uv:

```sh
# Windows
winget install --id=astral-sh.uv -e

# macOS
brew install uv

# Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Then open a new terminal and check that `uv --version` works. If your app was already open, restart it so it can find uv.

#### Claude Code

```sh
claude mcp add open-data -s user -- uvx opendataiq https://data.gov.au/data https://discover.data.vic.gov.au https://open.canada.ca/data
```

#### Claude Desktop (manual setup)

On Windows and Mac, the [extension](#claude-desktop) is easier. To set it up by hand instead, add this to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "open-data": {
      "command": "uvx",
      "args": ["opendataiq", "https://data.gov.au/data", "https://discover.data.vic.gov.au",
               "https://open.canada.ca/data"]
    }
  }
}
```

#### Any other MCP app

Add a local (stdio) server with:

- **Command:** `uvx`
- **Arguments:** `opendataiq`, followed by the portal addresses

### Option 2: pip

You need Python 3.12 or later. This installs OpenDataIQ in its own `opendataiq` folder in your home folder:

```sh
# Windows (PowerShell)
py -m venv $HOME\opendataiq
& $HOME\opendataiq\Scripts\python.exe -m pip install opendataiq

# macOS and Linux
python3 -m venv ~/opendataiq
~/opendataiq/bin/python -m pip install opendataiq
```

#### Claude Code

```sh
# Windows (PowerShell)
claude mcp add open-data -s user -- $HOME\opendataiq\Scripts\opendataiq.exe https://data.gov.au/data https://discover.data.vic.gov.au https://open.canada.ca/data

# macOS and Linux
claude mcp add open-data -s user -- ~/opendataiq/bin/opendataiq https://data.gov.au/data https://discover.data.vic.gov.au https://open.canada.ca/data
```

#### Claude Desktop (manual setup)

On Windows and Mac, the [extension](#claude-desktop) is easier. To set it up by hand instead, add this to `claude_desktop_config.json`, replacing `you` with your user name.

Windows:

```json
{
  "mcpServers": {
    "open-data": {
      "command": "C:/Users/you/opendataiq/Scripts/opendataiq.exe",
      "args": ["https://data.gov.au/data", "https://discover.data.vic.gov.au",
               "https://open.canada.ca/data"]
    }
  }
}
```

macOS (on Linux, the path starts with `/home/` instead of `/Users/`):

```json
{
  "mcpServers": {
    "open-data": {
      "command": "/Users/you/opendataiq/bin/opendataiq",
      "args": ["https://data.gov.au/data", "https://discover.data.vic.gov.au",
               "https://open.canada.ca/data"]
    }
  }
}
```

#### Any other MCP app

Add a local (stdio) server with:

- **Command on Windows:** `C:/Users/you/opendataiq/Scripts/opendataiq.exe`
- **Command on macOS:** `/Users/you/opendataiq/bin/opendataiq`
- **Command on Linux:** `/home/you/opendataiq/bin/opendataiq`
- **Arguments:** the portal addresses

### After installing

In Claude Code, `-s user` makes the server available in every folder. Run `claude mcp list` to check that it connects, then start a new chat.

In Claude Desktop, quit the app completely and open it again.

## Update

**Claude Desktop extension:** download the latest [OpenDataIQ.mcpb](https://github.com/islei/OpenDataIQ/releases/latest/download/OpenDataIQ.mcpb) and install it the same way. Then quit Claude Desktop completely and open it again. On Windows, right-click its icon in the system tray and choose **Quit**. Otherwise you may still see the old explorer.

**uv:** run `uvx opendataiq@latest --help` to fetch the newest version, then restart your app.

**pip:** run the `pip install` command again with `--upgrade` at the end, then restart your app.
