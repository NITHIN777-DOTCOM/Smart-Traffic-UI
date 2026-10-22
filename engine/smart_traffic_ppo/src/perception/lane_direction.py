"""Config-backed road/approach and image-lane direction semantics."""
from dataclasses import dataclass
from math import hypot, isfinite
from typing import Dict, Iterable, Optional, Sequence, Tuple


VALID_LANE_ORDERS = {"left_to_right", "right_to_left"}
VALID_APPROACHES = {"North", "East", "South", "West"}
VALID_DIRECTION_MODES = {"lane_order", "toward_point"}
# First-seen positions kept for motion-based direction. Track ids only ever
# grow, so an unbounded map leaks one entry per vehicle for the life of a
# 24/7 runner; a track older than this many newer ones has left the frame.
MAX_MOTION_STARTS = 4096


@dataclass(frozen=True)
class RoadDirection:
    approach: str
    lane_order: str
    direction_mode: str = "lane_order"
    intersection_point: Optional[Tuple[float, float]] = None


class LaneDirectionResolver:
    """Resolve image-space sub-lanes (0=left, 1=right) to traffic semantics."""
    def __init__(self, roads: Iterable[dict], default_lane_order: str = "left_to_right"):
        if default_lane_order not in VALID_LANE_ORDERS:
            raise ValueError(f"Invalid lane_order {default_lane_order!r}")
        self._roads: Dict[str, RoadDirection] = {}
        self._motion_starts: Dict[Tuple[str, str], Tuple[float, float]] = {}
        for road in roads:
            road_id = road.get("id")
            approach = road.get("approach")
            order = road.get("lane_order", default_lane_order)
            direction_mode = road.get("direction_mode", "lane_order")
            point = road.get("intersection_point")
            if not road_id:
                raise ValueError("Each road requires a non-empty id")
            if approach not in VALID_APPROACHES:
                raise ValueError(f"Road {road_id!r} has invalid approach {approach!r}")
            if order not in VALID_LANE_ORDERS:
                raise ValueError(f"Road {road_id!r} has invalid lane_order {order!r}")
            if direction_mode not in VALID_DIRECTION_MODES:
                raise ValueError(f"Road {road_id!r} has invalid direction_mode {direction_mode!r}")
            if direction_mode == "toward_point":
                if not isinstance(point, (list, tuple)) or len(point) != 2:
                    raise ValueError(f"Road {road_id!r} requires a two-value intersection_point")
                try:
                    point = (float(point[0]), float(point[1]))
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"Road {road_id!r} has invalid intersection_point") from exc
                if not all(isfinite(value) for value in point):
                    raise ValueError(f"Road {road_id!r} has non-finite intersection_point")
            else:
                point = None
            if road_id in self._roads:
                raise ValueError(f"Duplicate road id {road_id!r}")
            self._roads[road_id] = RoadDirection(approach, order, direction_mode, point)

    def _road(self, road_id: str) -> RoadDirection:
        try:
            return self._roads[road_id]
        except KeyError as exc:
            raise ValueError(f"Unmapped road_id {road_id!r}") from exc

    def approach_for(self, road_id: str) -> str:
        return self._road(road_id).approach

    def reset(self) -> None:
        """Forget first-seen positions. Trackers restart their ids at an
        episode boundary, so a stale entry would give a new vehicle the
        previous episode's starting point and a wrong direction."""
        self._motion_starts.clear()

    def road_ids(self) -> Tuple[str, ...]:
        return tuple(self._roads)

    def incoming_sub_lane(self, road_id: str) -> int:
        """Image-space sub-lane (0=left, 1=right) carrying inbound traffic."""
        return 0 if self._road(road_id).lane_order == "left_to_right" else 1

    def direction_mode_for(self, road_id: str) -> str:
        return self._road(road_id).direction_mode

    def intersection_point_for(self, road_id: str) -> Optional[Tuple[float, float]]:
        return self._road(road_id).intersection_point

    def is_incoming(self, road_id: str, sub_lane: int, *, track_id: Optional[object] = None,
                    center: Optional[Tuple[float, float]] = None) -> bool:
        """Return whether a vehicle is travelling into the intersection.

        ``lane_order`` is the deterministic fallback.  A camera configured
        with ``direction_mode: toward_point`` instead uses its track's motion
        relative to the declared image-space intersection point as soon as it
        has travelled at least four pixels.  That prevents a perspective view
        from being incorrectly reduced to an arbitrary left/right split.
        """
        if sub_lane not in (0, 1):
            raise ValueError(f"sub_lane must be 0 (left) or 1 (right), got {sub_lane!r}")
        road = self._road(road_id)
        fallback = sub_lane == (0 if road.lane_order == "left_to_right" else 1)
        if road.direction_mode != "toward_point" or track_id is None or center is None:
            return fallback
        try:
            current = (float(center[0]), float(center[1]))
        except (TypeError, ValueError, IndexError):
            return fallback
        if not all(isfinite(value) for value in current):
            return fallback
        key = (road_id, str(track_id))
        start = self._motion_starts.setdefault(key, current)
        if len(self._motion_starts) > MAX_MOTION_STARTS:
            del self._motion_starts[next(iter(self._motion_starts))]
        start_distance = hypot(start[0] - road.intersection_point[0], start[1] - road.intersection_point[1])
        current_distance = hypot(current[0] - road.intersection_point[0], current[1] - road.intersection_point[1])
        if abs(current_distance - start_distance) < 4.0:
            return fallback
        return current_distance < start_distance


def direction_agreement(tracks: Sequence[Tuple[bool, float, float]],
                        intersection_y_range: Tuple[float, float]) -> dict:
    """Score whether declared incoming tracks move toward the intersection band.

    ``tracks`` contains ``(is_incoming, first_y, last_y)`` samples in pixels.
    Outgoing tracks must move away; zero/near-zero movement is excluded rather
    than counted as evidence either way.
    """
    lo, hi = sorted(float(v) for v in intersection_y_range)

    def distance(y: float) -> float:
        return lo - y if y < lo else y - hi if y > hi else 0.0

    considered = agreed = 0
    for incoming, first_y, last_y in tracks:
        start, end = distance(first_y), distance(last_y)
        if abs(end - start) < 1.0:
            continue
        considered += 1
        toward = end < start
        if toward == incoming:
            agreed += 1
    return {"tracks": considered, "agreed": agreed,
            "agreement": (agreed / considered) if considered else 0.0}


def direction_agreement_to_point(
        tracks: Sequence[Tuple[bool, Tuple[float, float], Tuple[float, float]]],
        intersection_point: Tuple[float, float]) -> dict:
    """Score labels against movement towards a configured image-space point."""
    point = (float(intersection_point[0]), float(intersection_point[1]))
    considered = agreed = 0
    for incoming, first, last in tracks:
        start = hypot(float(first[0]) - point[0], float(first[1]) - point[1])
        end = hypot(float(last[0]) - point[0], float(last[1]) - point[1])
        if abs(end - start) < 1.0:
            continue
        considered += 1
        if (end < start) == incoming:
            agreed += 1
    return {"tracks": considered, "agreed": agreed,
            "agreement": (agreed / considered) if considered else 0.0}
