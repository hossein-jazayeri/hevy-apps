"""A small in-memory cache, so that users share less of Hevy's per-address rate limit."""

import threading
import time
from collections.abc import Callable

TEMPLATE_LIFETIME_S = 300


class ExpiringCache[T]:
    def __init__(self, lifetime_s: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._lifetime = lifetime_s
        self._clock = clock
        self._entries: dict[str, tuple[float, T]] = {}
        self._lock = threading.Lock()

    def get(self, key: str, load: Callable[[], T]) -> T:
        with self._lock:
            now = self._clock()
            self._entries = {k: v for k, v in self._entries.items() if v[0] > now}
            if key in self._entries:
                return self._entries[key][1]
        # Loaded outside the lock: a slow request must not block other users.
        value = load()
        with self._lock:
            self._entries[key] = (self._clock() + self._lifetime, value)
        return value

    def drop(self, key: str) -> None:
        with self._lock:
            self._entries.pop(key, None)
