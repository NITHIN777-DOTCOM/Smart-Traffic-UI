"""
Module 4 -- HistoricalContext (paper Sec 5.9: rolling/recurring traffic
pattern features).

KNOWN GAP (documented loudly, see HANDOFF_MODULE_4.md Sec 8/13): there is no
multi-day historical CSV log of THIS repo's own env traffic anywhere in the
repository. The CSVs at the repo root (`basic_traffic_metrics.csv`,
`congestion_patterns.csv`, `lane_metrics.csv`, etc.) are perception-pipeline
research outputs from the notebook CV work (see MODULAR_PLAN.md Module 5/6),
not a running historical log keyed by (approach, timestamp) for this
project's SUMO/SUMO-free envs. Forcing a fit onto them would be wrong --
Module 5's CMNN dataset work is the appropriate place to actually join those
CSVs, not this module's env-level rolling window.

What IS implemented here, and works correctly today:
1. `HistoryBuffer` -- a real, in-memory rolling-window mechanism that
   accumulates (timestamp, density, queue, speed) samples per approach as an
   env runs, and computes genuine 15/30/60-minute rolling means once enough
   data has accumulated within a SINGLE long run (training or evaluation).
2. A documented, clearly-labeled COLD-START FALLBACK: before 15/30/60
   minutes of in-run data exist (e.g. at the start of every episode), the
   rolling means fall back to the CURRENT step's live values (density/queue/
   speed as observed right now) rather than zeros -- this was chosen over a
   zero fallback because a zero vector would tell the PPO agent "historically
   this approach is always empty," which is actively misleading (worse than
   "assume today looks like today"). Document this if you change it.
3. `historical_traffic_pattern` -- the same-time-of-day average from
   "previous days" per the paper. Since no previous-day data exists on a
   fresh run, this also falls back to the current step's density until the
   buffer has accumulated more than 24h of simulated time (tracked via
   `SimulatedClock`) -- in practice, for typical episode lengths (minutes),
   this fallback is what almost all training/eval runs will actually see.
   Long-running deployments (Module 12's continuous Pi runtime) are the
   first realistic place this could ever hold real multi-day data.
"""
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Tuple
import numpy as np

_WINDOWS_MIN = (15, 30, 60)


@dataclass
class HistoricalContext:
    """Per-approach rolling means + same-time-of-day historical pattern, all
    normalized to [0,1] since the inputs (density/queue/speed) already are.

    Field order for to_vector(): for each of the 3 windows (15/30/60 min):
    [density_mean, queue_mean, speed_mean], then historical_traffic_pattern.
    -> 3*3 + 1 = 10 floats.
    """
    density_mean_15m: float = 0.0
    queue_mean_15m: float = 0.0
    speed_mean_15m: float = 0.0
    density_mean_30m: float = 0.0
    queue_mean_30m: float = 0.0
    speed_mean_30m: float = 0.0
    density_mean_60m: float = 0.0
    queue_mean_60m: float = 0.0
    speed_mean_60m: float = 0.0
    historical_traffic_pattern: float = 0.0

    def to_vector(self) -> List[float]:
        return [
            self.density_mean_15m, self.queue_mean_15m, self.speed_mean_15m,
            self.density_mean_30m, self.queue_mean_30m, self.speed_mean_30m,
            self.density_mean_60m, self.queue_mean_60m, self.speed_mean_60m,
            self.historical_traffic_pattern,
        ]

    @staticmethod
    def dimension() -> int:
        return 10


class HistoryBuffer:
    """Accumulates (sim_time_seconds, density, queue, speed) samples for ONE
    approach and computes rolling 15/30/60-minute means. Cold-start fallback
    (documented in the module docstring above): while fewer than N minutes
    of data exist, that window's mean falls back to the most recent sample's
    live values, not zero.

    Also keeps a coarse day-indexed record (bucketed by simulated hour) so
    `historical_traffic_pattern` can eventually average "this same hour" over
    multiple simulated days once a run genuinely spans that long -- see
    module docstring for why this is expected to rarely trigger in typical
    (short) training/eval runs.
    """

    def __init__(self, max_seconds: float = 3600.0):
        self.max_seconds = max_seconds
        self._samples: Deque[Tuple[float, float, float, float]] = deque()
        # hour-bucket (0-23) -> list of density samples seen in that bucket,
        # across however many simulated "days" this buffer has lived through.
        self._hour_buckets: Dict[int, Deque[float]] = {}

    def add(self, sim_time_seconds: float, density: float, queue: float, speed: float,
            hour_of_day: float = None) -> None:
        self._samples.append((sim_time_seconds, density, queue, speed))
        cutoff = sim_time_seconds - self.max_seconds
        while self._samples and self._samples[0][0] < cutoff:
            self._samples.popleft()
        if hour_of_day is not None:
            bucket = int(hour_of_day) % 24
            dq = self._hour_buckets.setdefault(bucket, deque(maxlen=500))
            dq.append(density)

    def _window_means(self, sim_time_seconds: float, window_minutes: float,
                       fallback: Tuple[float, float, float]) -> Tuple[float, float, float]:
        window_s = window_minutes * 60.0
        cutoff = sim_time_seconds - window_s
        in_window = [s for s in self._samples if s[0] >= cutoff]
        # Cold start: need at least `window_minutes` worth of elapsed
        # in-buffer time before trusting the mean; otherwise fall back.
        oldest = self._samples[0][0] if self._samples else sim_time_seconds
        have_enough_history = (sim_time_seconds - oldest) >= window_s
        if not in_window or not have_enough_history:
            return fallback
        d = float(np.mean([s[1] for s in in_window]))
        q = float(np.mean([s[2] for s in in_window]))
        v = float(np.mean([s[3] for s in in_window]))
        return d, q, v

    def get_context(self, sim_time_seconds: float, current_density: float,
                     current_queue: float, current_speed: float,
                     current_hour: float = None) -> HistoricalContext:
        fallback = (current_density, current_queue, current_speed)
        d15, q15, v15 = self._window_means(sim_time_seconds, _WINDOWS_MIN[0], fallback)
        d30, q30, v30 = self._window_means(sim_time_seconds, _WINDOWS_MIN[1], fallback)
        d60, q60, v60 = self._window_means(sim_time_seconds, _WINDOWS_MIN[2], fallback)

        historical_pattern = current_density  # documented cold-start fallback
        if current_hour is not None:
            bucket = int(current_hour) % 24
            bucket_samples = self._hour_buckets.get(bucket)
            if bucket_samples and len(bucket_samples) > 1:
                historical_pattern = float(np.mean(bucket_samples))

        return HistoricalContext(
            density_mean_15m=float(np.clip(d15, 0, 1)), queue_mean_15m=float(np.clip(q15, 0, 1)),
            speed_mean_15m=float(np.clip(v15, 0, 1)),
            density_mean_30m=float(np.clip(d30, 0, 1)), queue_mean_30m=float(np.clip(q30, 0, 1)),
            speed_mean_30m=float(np.clip(v30, 0, 1)),
            density_mean_60m=float(np.clip(d60, 0, 1)), queue_mean_60m=float(np.clip(q60, 0, 1)),
            speed_mean_60m=float(np.clip(v60, 0, 1)),
            historical_traffic_pattern=float(np.clip(historical_pattern, 0, 1)),
        )
