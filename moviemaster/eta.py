"""Time left for an encode or upload, from how fast its progress has moved lately."""

from __future__ import annotations

import time
from collections import deque

WINDOW = 45.0        # seconds of recent progress the rate is measured over
WARMUP = 8.0         # no estimate until progress has been watched this long
GAP = 10.0           # a longer silence (paused, stalled) starts the measurement over


class Eta:
    def __init__(self):
        self._samples: deque[tuple[float, float]] = deque()
        self._shown: float | None = None
        self._shown_at = 0.0

    def reset(self):
        self._samples.clear()
        self._shown = None

    def feed(self, p: float, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        s = self._samples
        if s and (now - s[-1][0] > GAP or p < s[-1][1]):     # resumed after a pause / started over
            s.clear()
            self._shown = None
        s.append((now, p))
        while len(s) > 2 and now - s[0][0] > WINDOW:
            s.popleft()
        if now - s[0][0] < WARMUP or p >= 1.0:
            return
        dt, dp = now - s[0][0], p - s[0][1]
        if dp <= 0:
            return
        est = (1.0 - p) * dt / dp
        if self._shown is None:
            self._shown = est
        else:          # ease towards the new estimate (and count down in between), so it doesn't jump around
            ticked = max(0.0, self._shown - (now - self._shown_at))
            self._shown = ticked + (est - ticked) * min(1.0, (now - self._shown_at) / 4.0)
        self._shown_at = now

    def seconds(self, now: float | None = None) -> float | None:
        if self._shown is None:
            return None
        now = time.monotonic() if now is None else now
        return max(0.0, self._shown - (now - self._shown_at))

    def text(self) -> str:
        """ "12m left", "1h 05m left", "<1m left", or "" while there's no estimate yet."""
        secs = self.seconds()
        if secs is None:
            return ""
        return fmt_left(secs)


def fmt_left(secs: float) -> str:
    m = int(round(secs / 60))
    if secs < 45:
        return "<1m left"
    if m < 60:
        return f"{max(1, m)}m left"
    return f"{m // 60}h {m % 60:02d}m left"
