"""The user's list of portals: those in the settings, and those added, removed or renamed in the explorer.

Changes made in the explorer are kept in a small file, so that they are there in the next chat. It holds addresses,
names and dataset counts. Several copies of the server can run at once (one for each app, say), so the
file is read again whenever it has changed.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from .portals import ConfigError, Portal, clean_name, get_portal, look_up, portal_id, setting, split_addresses

log = logging.getLogger("opendataiq")
MAX_PORTALS = 30


def default_file() -> Path:
    if given := setting("CKAN_PORTALS_FILE"):
        return Path(given).expanduser()
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or Path.home() / "AppData/Roaming"
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support"
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "opendataiq" / "portals.json"


class PortalStore:
    def __init__(self, configured: list[Portal], file: Path | None):
        self._configured = {p.id: p for p in configured}
        self._file = file
        self._stamp: object = ()
        self._saved: dict[str, Portal] = {}
        self._removed: set[str] = set()  # portals of the settings that the user took off the list
        self._names: dict[str, str] = {}  # what the user calls a portal, by id
        self._default = ""
        self._read()

    @classmethod
    def from_settings(cls, addresses: list[str] | None = None, file: Path | None = None) -> PortalStore:
        """`addresses` from the command line, or else CKAN_URL. Each is asked its name; one that is down stays listed."""
        urls = {portal_id(u): u for u in addresses or split_addresses(setting("CKAN_URL"))}
        only = len(urls) == 1
        portals = [get_portal(u, only) for u in urls.values()]
        if portals:
            with ThreadPoolExecutor(min(8, len(portals))) as pool:
                portals = list(pool.map(lambda p: look_up(p, only=only), portals))
        return cls(portals, file or default_file())

    # ---------------------------------------------------------------- the file
    def _read(self) -> None:
        if self._file is None:
            return
        try:
            info = self._file.stat()
            stamp = (info.st_mtime_ns, info.st_size)
        except OSError:
            stamp = None
        if stamp == self._stamp:
            return
        self._stamp = stamp
        self._saved, self._removed, self._names, self._default = {}, set(), {}, ""
        if stamp is None:
            return
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
            entries, removed, default = data["portals"], data.get("removed") or [], data.get("default") or ""
            for p in entries:
                try:
                    count = p.get("datasets")
                    portal = get_portal(p["url"], False, str(p.get("name") or ""), count if isinstance(count, int) else None)
                    self._saved[portal.id] = portal
                except ConfigError as e:
                    log.info("a saved portal was skipped: %s", e)
            self._removed, self._default = {str(r) for r in removed}, str(default)
            names = data.get("names")
            if isinstance(names, dict):
                self._names = {i: name for i, n in names.items() if (name := clean_name(n))}
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            log.info("the saved list of portals could not be read (%s)", e.__class__.__name__)
            try:  # keep it, as the next change would write over it
                self._file.replace(self._file.with_suffix(".unreadable.json"))
            except OSError:
                pass

    def _write(self) -> None:
        if self._file is None:
            return
        data = {"portals": [{"url": p.url, "name": p.name, "datasets": p.datasets} for p in self._saved.values()],
                "removed": sorted(self._removed), "names": self._names, "default": self._default}
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            fd, temp = tempfile.mkstemp(dir=self._file.parent, suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                os.replace(temp, self._file)  # whole or not at all
            except OSError:
                Path(temp).unlink(missing_ok=True)
                raise
            info = self._file.stat()
            self._stamp = (info.st_mtime_ns, info.st_size)
        except OSError as e:
            self._stamp = ()  # back to what is on disk
            self._read()
            raise ConfigError(f"The list could not be saved ({e.__class__.__name__})") from e

    # ---------------------------------------------------------------- the list
    def _own(self) -> dict[str, Portal]:
        """The portals on the list, with the names they had before the user renamed any."""
        self._read()
        listed = {i: p for i, p in self._configured.items() if i not in self._removed}
        return listed | {i: p for i, p in self._saved.items() if i not in listed}

    def all(self) -> dict[str, Portal]:
        return {i: replace(p, name=self._names[i]) if i in self._names else p for i, p in self._own().items()}

    def own_name(self, pid: str) -> str:
        """The name a renamed portal goes back to, or '' if it was not renamed."""
        return self._own()[pid].name if pid in self._names else ""

    @property
    def default(self) -> str:
        """The portal the explorer opens on."""
        listed = self.all()
        return self._default if self._default in listed else next(iter(listed), "")

    def is_only_configured(self, pid: str) -> bool:
        return list(self._configured) == [pid]

    def add(self, portal: Portal) -> None:
        listed = self.all()
        if portal.id in listed:
            raise ConfigError(f"{listed[portal.id].name} is already on the list")
        if len(listed) >= MAX_PORTALS:
            raise ConfigError(f"The list holds at most {MAX_PORTALS} portals")
        if portal.id in self._configured:
            self._removed.discard(portal.id)
        else:
            self._saved[portal.id] = portal
        self._write()

    def remove(self, pid: str) -> None:
        if pid not in self.all():
            raise ConfigError("That portal is not on the list")
        self._saved.pop(pid, None)
        if pid in self._configured:
            self._removed.add(pid)
        if self._default == pid:
            self._default = ""
        self._write()

    def rename(self, pid: str, name: str) -> None:
        """Call a portal `name`; an empty one brings back its own."""
        own, name = self._own(), clean_name(name)
        if pid not in own:
            raise ConfigError("That portal is not on the list")
        name = name or own[pid].name
        # Claude can choose a portal by name, so a name must not lead to another one.
        others = {word.casefold() for i, p in self.all().items() if i != pid for word in (i, p.name)}
        if name != own[pid].name and name.casefold() in others | {"all", "all portals"}:
            raise ConfigError(f"The name {name} is already taken")
        self._names.pop(pid, None)
        if name != own[pid].name:
            self._names[pid] = name
        self._write()

    def set_default(self, pid: str) -> None:
        if pid not in self.all():
            raise ConfigError("That portal is not on the list")
        self._default = pid
        self._write()
