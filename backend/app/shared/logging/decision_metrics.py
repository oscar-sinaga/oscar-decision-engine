"""Bounded per-worker timing for requests to the decision endpoint."""

from collections import deque
from math import floor
from time import monotonic

WINDOW_SECONDS = 3600
MAX_SAMPLES = 2048


class DecisionHttpMetrics:
    def __init__(self) -> None:
        self.samples: deque[tuple[float, float]] = deque(maxlen=MAX_SAMPLES)

    def record(self, duration_ms: float) -> None:
        self.samples.append((monotonic(), duration_ms))

    def percentile_95(self) -> tuple[float | None, int]:
        cutoff = monotonic() - WINDOW_SECONDS
        while self.samples and self.samples[0][0] < cutoff:
            self.samples.popleft()
        timings = sorted(duration for _, duration in self.samples)
        if not timings:
            return None, 0
        index = (len(timings) - 1) * 0.95
        lower = floor(index)
        upper = min(lower + 1, len(timings) - 1)
        value = timings[lower] + (index - lower) * (timings[upper] - timings[lower])
        return round(value, 2), len(timings)
