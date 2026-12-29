---
title: Troubleshooting
nav_order: 7
---

# Troubleshooting

## The first start is slow

The first start may take a minute while it downloads Python libraries. Later starts are quicker.

## I still see the old explorer after an update

Quit Claude Desktop completely and open it again. Closing the window isn't enough. On Windows, right-click its icon in the system tray and choose **Quit**.

## "No CKAN portal was found"

- **Check the path.** Some portals are under one, such as `https://open.canada.ca/data`.
- **Check that the site runs on CKAN.** Many open data sites use other software, which OpenDataIQ can't read. On a CKAN site, adding `/api/3/action/package_search?rows=0` to the portal's address usually shows a short page of data starting with `{`.
- **Try again later.** The portal may be down.

## The explorer doesn't appear

Your app needs to support [MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview). Without it, you get the same information as text, and you change portals in the [settings](settings.md) instead.

If your app does support it, type "open OpenDataIQ" in a new chat, and check that OpenDataIQ is turned on in the app's settings.

## A dataset can't be queried

Its files may not be in the portal's datastore, or the portal may require a sign-in. Ask to preview the file instead, which works for CSV and Excel. For other files, open the download link and attach the file to the chat.

See [What can be read](data-and-limits.md#what-can-be-read).

## The table is too large to total

Narrow the question, for example to one year or one region.

## Some portals were not searched

When you search all portals at once, any that don't answer within 15 seconds are left out, and the assistant is told which. Ask about that portal by name to try again.

## Still stuck?

[Open an issue on GitHub](https://github.com/islei/OpenDataIQ/issues). Include your app, your operating system, the portal's address and what you asked. Leave out anything private.
