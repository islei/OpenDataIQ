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

You need [Git](https://git-scm.com) and [uv](https://docs.astral.sh/uv/). uv fetches Python 3.12 or later if you don't have it. First, get the code:

```sh
git clone https://github.com/islei/OpenDataIQ.git
```

In the examples below, replace `/path/to/OpenDataIQ` with the full path to that folder, and use the portals you want.

### Claude Code

```sh
claude mcp add open-data -- uv run --directory /path/to/OpenDataIQ opendataiq https://data.gov.au/data https://open.canada.ca/data
```

### Claude Desktop, without the extension

Add this to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "open-data": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/OpenDataIQ", "opendataiq",
               "https://data.gov.au/data", "https://open.canada.ca/data"]
    }
  }
}
```

### Any other MCP app

Add a local (stdio) server with:

- **Command:** `uv`
- **Arguments:** `run --directory /path/to/OpenDataIQ opendataiq`, followed by the portal addresses

## Update

**Claude Desktop extension:** download the latest [OpenDataIQ.mcpb](https://github.com/islei/OpenDataIQ/releases/latest/download/OpenDataIQ.mcpb) and install it the same way. Then quit Claude Desktop completely and open it again. On Windows, right-click its icon in the system tray and choose **Quit**. Otherwise you may still see the old explorer.

**From the code:** run `git pull` in the OpenDataIQ folder, then restart your app.
