"""In-memory cache whose entries expire and whose total size is capped, so a server left running does not grow."""
from __future__ import annotations

import time
from collections import OrderedDict
from typing import Any


class Cache:
    def __init__(self, ttl: float, max_size: int):
        self._ttl, self._max = ttl, max_size
        self._items: OrderedDict[str, tuple[float, int, Any]] = OrderedDict()  # oldest first, so soonest to expire
        self._size = 0

    def __len__(self) -> int:
        return len(self._items)

    def get(self, key: str) -> Any:
        """The stored value, or None if it is missing or expired."""
        self._drop_expired()
        return self._items[key][2] if key in self._items else None

    def put(self, key: str, value: Any, size: int = 1) -> None:
        self._drop_expired()
        if key in self._items:
            self._drop(key)
        if size > self._max:
            return
        while self._size + size > self._max:
            self._drop(next(iter(self._items)))
        self._items[key] = (time.monotonic() + self._ttl, size, value)
        self._size += size

    def _drop(self, key: str) -> None:
        self._size -= self._items.pop(key)[1]

    def _drop_expired(self) -> None:
        now = time.monotonic()
        while self._items and self._items[key := next(iter(self._items))][0] <= now:
            self._drop(key)
