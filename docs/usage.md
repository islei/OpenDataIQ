---
title: Using OpenDataIQ
nav_order: 3
---

# Using OpenDataIQ

You can browse data in the explorer, ask questions in the chat, or do both.

## Browse the data

Type **open OpenDataIQ** to open the explorer in the chat. It appears in apps that support [MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview), such as Claude Desktop, VS Code with GitHub Copilot, and Goose. Other apps give you the same information as text.

![The explorer showing the publishers on Canada's open data portal with their dataset counts](images/open-opendataiq.png)

Choose a publisher or topic to see its datasets, or search for one:

![A list of Health Canada's datasets, each with a short description and how current it is](images/datasets-list.png)

Choose a dataset to see its files and ask about it:

![A dataset's page, with a box to ask about it, suggested questions and a list of its files](images/dataset.png)

## Ask for a trend or comparison

Ask in the chat, or open a dataset in the explorer and type your question there:

![A class size dataset with the question Show me the trend since 2015 typed in the box](images/ask-question.png)

You get a chart, the main findings and a link to the source:

![A line chart of average class sizes in British Columbia's public schools since 2015/16, followed by a table, the main findings and the source](images/trend-answer.png)

Rankings work the same way. Here the question was which jurisdiction has the most wildfires:

![A bar chart of the ten Canadian jurisdictions with the most wildfires from 1990 to 2019, followed by a ranking table, notes and the source](images/compare-answer.png)

## Have a record explained

Open a file, select a row in the **Data** tab and click **Ask about this row**:

![The rows of a wildfire file, with one row selected and the Ask about this row button below](images/row-question.png)

You get the record explained in plain English:

![An explanation of one row, compared with other sizes, years and places, with the source](images/row-answer.png)

To understand a column, select it in the **Table structure** tab and click **Ask about this column**.

## Put data on a map

If a table has latitudes and longitudes, ask to see its rows on a map: "Show the traffic counts within 500 m of Toronto City Hall on a map."

OpenDataIQ has no address lookup. For a named place, your assistant may use coordinates from a dataset or approximate ones it knows, so give exact coordinates if precision matters.

## Get better answers

- **Name the place or portal** if you have several: "On Canada's portal, …"
- **Say which years you mean.** The newest year may be only partly complete.
- **Ask what one row represents** before relying on a total. Some tables already hold counts, or include "Total" rows.
- **Check the source link** before you publish or act on a figure.

## Manage your portals

Add, rename or remove portals on the explorer's **Portals** page:

![The Portals page, listing one portal with Open, Rename and Remove buttons, and a box to add another](images/portals.png)

- A portal is checked before it is added, and changes apply at once. You can have up to 30.
- You can set which portal the explorer opens on.
- A name you give here is used instead of the one in the settings. Leave it empty to go back.
- A portal from the settings that you remove here stays off the list until you add it again.

With several portals, a question that doesn't name one searches them all. The picker beside the search box changes what the explorer shows, not what the assistant uses for questions you type in the chat.

Only you can change the list. The assistant can't, and it can only use portals on it. In apps without the explorer, change the addresses in the [settings](settings.md).
