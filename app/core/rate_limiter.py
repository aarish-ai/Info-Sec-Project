import threading
import time
from collections import deque
from typing import Callable, Deque, Dict, Hashable


class RateLimiter:
    """
    In-memory sliding-window rate limiter.

    Remembers the time of each recent request per key (client address + endpoint)
    and refuses a request once `limit` of them fall inside the last `window` seconds.
    State lives in this process only, so it resets when the server restarts.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._hits: Dict[Hashable, Deque[float]] = {}
        self._lock = threading.Lock()
        self._last_cleanup = clock()

    def check(self, key: Hashable, limit: int, window: float) -> float:
        """
        Records a request and returns 0 if it is allowed. If it is over the limit,
        records nothing and returns the seconds to wait before trying again.
        """
        now = self._clock()
        with self._lock:
            self._cleanup(now, window)
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= window:
                hits.popleft()
            if len(hits) >= limit:
                return window - (now - hits[0])
            hits.append(now)
            return 0

    def _cleanup(self, now: float, window: float) -> None:
        """Forgets idle clients so that memory does not grow without bound."""
        if now - self._last_cleanup < window:
            return
        self._last_cleanup = now
        for key in [k for k, h in self._hits.items() if not h or now - h[-1] >= window]:
            del self._hits[key]
