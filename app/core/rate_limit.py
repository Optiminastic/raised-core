"""In-memory sliding-window rate limiter.

State lives in the process, so limits apply per API instance. That is enough to
slow down repeated sign-in attempts; it is not a quota system.

Memory stays bounded however many distinct keys arrive: clients whose window has passed are
forgotten, and beyond `max_tracked_keys` the client with the oldest attempt is forgotten first.
"""

import threading
from collections import OrderedDict, deque
from datetime import datetime, timedelta

from app.core.clock import Clock, utc_now

# About 10,000 clients with a few timestamps each is a few megabytes at most.
DEFAULT_MAX_TRACKED_KEYS = 10_000


class SlidingWindowRateLimiter:
    def __init__(
        self,
        limit: int,
        window: timedelta,
        clock: Clock = utc_now,
        *,
        max_tracked_keys: int = DEFAULT_MAX_TRACKED_KEYS,
    ) -> None:
        self._limit = limit
        self._window = window
        self._clock = clock
        self._max_tracked_keys = max_tracked_keys
        # Ordered by each key's latest recorded attempt, oldest first.
        self._hits: OrderedDict[str, deque[datetime]] = OrderedDict()
        self._lock = threading.Lock()

    @property
    def tracked_key_count(self) -> int:
        with self._lock:
            return len(self._hits)

    def allow(self, key: str) -> bool:
        """Record an attempt for `key` and return whether it is within the limit."""
        now = self._clock()
        cutoff = now - self._window
        with self._lock:
            self._forget_expired_keys(cutoff)
            hits = self._hits.get(key, deque())
            _drop_hits_before(hits, cutoff)
            if len(hits) >= self._limit:
                return False
            hits.append(now)
            self._hits[key] = hits
            self._hits.move_to_end(key)
            self._forget_keys_over_capacity()
            return True

    def _forget_expired_keys(self, cutoff: datetime) -> None:
        while self._hits:
            oldest_key, oldest_hits = next(iter(self._hits.items()))
            if oldest_hits and oldest_hits[-1] > cutoff:
                return
            del self._hits[oldest_key]

    def _forget_keys_over_capacity(self) -> None:
        while len(self._hits) > self._max_tracked_keys:
            self._hits.popitem(last=False)


def _drop_hits_before(hits: deque[datetime], cutoff: datetime) -> None:
    while hits and hits[0] <= cutoff:
        hits.popleft()
