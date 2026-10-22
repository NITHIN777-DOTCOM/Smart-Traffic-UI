"""Shared four-phase demand scoring for single-intersection baselines.

The state has approach aggregates, not downstream link queues. Consequently
``pressure_scores`` is explicitly an approach-pressure proxy and must never be
reported as network-level MaxPressure.
"""
from typing import Dict, List

from src.state.traffic_state import TrafficState

APPROACH_ORDER = ("North", "East", "South", "West")


def ordered_approaches(state: TrafficState) -> List[object]:
    by_name: Dict[str, object] = {a.approach_name: a for a in state.approaches}
    return [by_name[name] for name in APPROACH_ORDER if name in by_name]


def phase_demand_scores(state: TrafficState) -> List[float]:
    """Queue demand for NS-through, NS-left, EW-through, EW-left."""
    by_name = {a.approach_name: a for a in state.approaches}

    def movement(names, left):
        score = 0.0
        for name in names:
            a = by_name.get(name)
            if a is None:
                continue
            turn_share = min(1.0, max(0.0, float(a.trajectory_pattern)))
            share = turn_share if left else 1.0 - turn_share
            score += float(a.queue_length) * share
        return score

    return [movement(("North", "South"), False),
            movement(("North", "South"), True),
            movement(("East", "West"), False),
            movement(("East", "West"), True)]


def pressure_scores(state: TrafficState, arrival_weight: float = 1.0) -> List[float]:
    """Incoming approach-pressure proxy using queue plus near-term arrivals.

    The arrival component uses the same movement shares as queued demand. A
    full decision-horizon weight keeps this controller distinct from the
    queue-only longest-queue baseline without claiming true MaxPressure.
    """
    by_name = {a.approach_name: a for a in state.approaches}

    def pressure(names, left):
        value = 0.0
        for name in names:
            a = by_name.get(name)
            if a is None:
                continue
            turn_share = min(1.0, max(0.0, float(a.trajectory_pattern)))
            share = turn_share if left else 1.0 - turn_share
            value += (float(a.queue_length) + arrival_weight * float(a.vehicle_arrival_rate)) * share
        return value

    return [pressure(("North", "South"), False),
            pressure(("North", "South"), True),
            pressure(("East", "West"), False),
            pressure(("East", "West"), True)]


def demand_duration(score: float, minimum: float = 15.0,
                    maximum: float = 60.0) -> float:
    return minimum + (maximum - minimum) * min(1.0, max(0.0, score / 2.0))
