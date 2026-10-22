"""
Module 4 -- TemporalContext (time-of-day / day-of-week features).

Cyclical encoding (sin/cos) is used instead of a raw hour/day integer so the
PPO network sees continuity across the midnight/week-wrap boundary (hour 23
and hour 0 are adjacent, not 23 units apart).

For SUMO training there is no wall clock -- simulation steps are mapped to a
simulated time-of-day via a configurable clock (`SimulatedClock`), which can
align with the `rush_hour` scenario's explicit time-varying flow profile from
Module 2 (`configs/scenarios/rush_hour.yaml`'s `profile` list of
(start_frac, end_frac, multiplier) segments spanning the episode).
"""
from dataclasses import dataclass
import math
from typing import Optional


@dataclass
class TemporalContext:
    """All fields normalized/binary, ready to append to the observation.

    - time_of_day_sin/cos: cyclical encoding of hour-of-day in [0, 24).
    - day_of_week_sin/cos: cyclical encoding of day-of-week in [0, 7).
    - is_weekend: 1.0 if Saturday/Sunday else 0.0.
    - is_peak_hour: 1.0 if within a configurable morning/evening peak window.
    """
    time_of_day_sin: float = 0.0
    time_of_day_cos: float = 1.0
    day_of_week_sin: float = 0.0
    day_of_week_cos: float = 1.0
    is_weekend: float = 0.0
    is_peak_hour: float = 0.0

    def to_vector(self):
        # sin/cos are stored in their natural [-1, 1] range (readable/usable
        # directly by anything that wants true cyclical features), but the
        # observation vector must lie in [0, 1] like every other field, so
        # they are rescaled here via (x + 1) / 2 -- this is a lossless,
        # invertible affine transform, not a loss of the cyclical property.
        def rescale(x):
            return float((x + 1.0) / 2.0)
        return [
            rescale(self.time_of_day_sin), rescale(self.time_of_day_cos),
            rescale(self.day_of_week_sin), rescale(self.day_of_week_cos),
            self.is_weekend, self.is_peak_hour,
        ]

    @staticmethod
    def dimension() -> int:
        return 6

    @classmethod
    def from_hour_and_day(cls, hour: float, day_of_week: int,
                           morning_peak=(7.0, 10.0), evening_peak=(17.0, 20.0)) -> "TemporalContext":
        hour = hour % 24.0
        day_of_week = int(day_of_week) % 7
        tod_angle = 2 * math.pi * (hour / 24.0)
        dow_angle = 2 * math.pi * (day_of_week / 7.0)
        is_weekend = 1.0 if day_of_week >= 5 else 0.0
        is_peak = 1.0 if (morning_peak[0] <= hour < morning_peak[1] or
                          evening_peak[0] <= hour < evening_peak[1]) else 0.0
        return cls(
            time_of_day_sin=math.sin(tod_angle), time_of_day_cos=math.cos(tod_angle),
            day_of_week_sin=math.sin(dow_angle), day_of_week_cos=math.cos(dow_angle),
            is_weekend=is_weekend, is_peak_hour=is_peak,
        )


class SimulatedClock:
    """Maps SUMO/SUMO-free simulation steps to a simulated (hour, day_of_week)
    so envs without a wall clock still produce meaningful TemporalContext.

    `steps_per_day` lets a scenario's episode be interpreted as spanning any
    slice of a simulated day -- default aligns 1 simulated second per second
    of a 24h day (86400 steps/day), but training episodes are far shorter
    than that, so `start_hour` lets a scenario configure which part of the
    day it represents (e.g. the `rush_hour` scenario can set start_hour=7.5
    to center the episode on the paper's "9 AM residential peak").
    """

    def __init__(self, start_hour: float = 8.0, start_day: int = 1,
                 seconds_per_step: float = 1.0, steps_per_day: float = 86400.0):
        self.start_hour = start_hour
        self.start_day = start_day
        self.seconds_per_step = seconds_per_step
        self.steps_per_day = steps_per_day

    def at_step(self, step: int) -> TemporalContext:
        elapsed_hours = (step * self.seconds_per_step / self.steps_per_day) * 24.0
        hour = self.start_hour + elapsed_hours
        day_offset = int(hour // 24)
        hour = hour % 24.0
        day = (self.start_day + day_offset) % 7
        return TemporalContext.from_hour_and_day(hour, day)
