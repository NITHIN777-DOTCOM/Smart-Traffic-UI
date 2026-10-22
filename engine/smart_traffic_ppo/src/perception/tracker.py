"""
Module 6 -- integrated lane + vehicle tracker with turning-radius analysis,
ported from `full pipeline fixed turning.ipynb`'s `IntegratedLaneVehicleTracker`
plus its `calculate_turning_radius()` / `analyze_turning_properly()` /
`analyze_vehicle_turning_in_zone()` functions.

Kept from the notebook (semantics unchanged): per-lane `vehicles` dict of
position/velocity/acceleration deques keyed by track id, `update_lane_metrics()`'s
count/speed/acceleration/vehicle-type/queue/density bookkeeping, and the
intersection-zone dx-threshold + circle-fit turning-radius classification.

Extended beyond the notebook, per Module 5's explicit handoff instruction
("your tracker should produce this per-frame, not just at track completion,
if you want [trajectory_pattern] to be a genuine per-frame per-lane field"):
- `classify_vehicle_trajectory()` / `get_lane_trajectory_pattern()`: the
  notebook's `analyze_turning_properly()` only ever wrote `turning_results.csv`
  ONCE, after processing an entire folder, one row per COMPLETED vehicle
  track (confirmed by inspecting the actual `turning_results.csv` at the repo
  root: no frame/time column, one row per vehicle_id). This module instead
  classifies straight/left/right EVERY time a vehicle is updated, using
  whatever position history exists so far -- so `get_lane_trajectory_pattern()`
  can be called every frame and returns a genuine live signal, not a
  once-per-track batch output.
- `get_lane_arrival_rate()`: a rolling per-lane arrival-rate counter (new
  track first-seen events in a trailing window), mirroring
  `src/state/historical.py`'s `HistoryBuffer` rolling-window pattern and
  `src/cmnn/dataset.py::_compute_flow_rate()`'s CSV-side rolling-arrival
  computation -- this is the "real signal" fix for `vehicle_arrival_rate`
  Module 4/5 both flagged as hard-coded 0.0 on the live camera path.
- `get_lane_incident_flag()`: a documented stopped-vehicle-for-N-frames
  heuristic (Module 5's handoff explicitly invited this: "flag in case your
  detection pipeline naturally produces a usable signal, e.g. a
  stopped-vehicle-for-N-frames heuristic").
- Cross-frame kinematics now delegates to `kinematics.VelocityAccelerationTracker`
  (one instance per lane) instead of re-deriving the same distance/dt math a
  second time in this file -- avoids the exact kind of drift Module 5's
  handoff warns about (`score_approaches()` being "reused, not reinvented").
"""
import math
from collections import defaultdict, deque
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import numpy as np

from src.perception.kinematics import VelocityAccelerationTracker, PixelToMetreCalibrator
from src.perception.vehicle_classes import DEFAULT_CLASS_MAP, VehicleClassMap

FPS_DEFAULT = 30.0

# Straight-vs-turning dx threshold in pixels -- ported unchanged from the
# notebook's `DX_LIMIT = 60` / `dx_limit=60` default.
DEFAULT_DX_LIMIT = 60.0
# A vehicle stopped for this many consecutive frames trips the incident
# heuristic. 10s at 30fps = 300 frames; documented, not paper-specified.
DEFAULT_INCIDENT_STOPPED_FRAMES = 300
# px/s below which a vehicle counts as "stopped" for both the incident
# heuristic and each StateExtractor/queue-length "queued vehicle" reading.
DEFAULT_STOP_SPEED_PX_S = 5.0


def _new_vehicle_entry():
    return {
        "positions": deque(maxlen=50),
        "velocities": deque(maxlen=50),
        "accelerations": deque(maxlen=50),
        "frames": deque(maxlen=50),
        "class_id": None,
        "first_seen": None,
        "last_seen": None,
        "first_seen_time_s": None,
        "last_seen_time_s": None,
        "stopped_since_time_s": None,
        "source_time_enabled": False,
        "stopped_frames": 0,
        "trajectory_code": None,   # 0=straight, 1=right, 2=left, None=unknown
    }


def calculate_turning_radius(positions: List[Tuple[float, float, float]]) -> float:
    """Ported verbatim (semantics) from `full pipeline fixed turning.ipynb`'s
    `calculate_turning_radius()`: least-squares circle fit through the
    middle third of `positions` ((x, y, t) tuples). Returns 0.0 if the fit
    fails or too few points exist."""
    if len(positions) < 3:
        return 0.0
    try:
        start_idx = len(positions) // 3
        end_idx = 2 * len(positions) // 3
        if end_idx - start_idx < 3:
            return 0.0
        A, B = [], []
        for i in range(start_idx, end_idx):
            x, y, _ = positions[i]
            A.append([2 * x, 2 * y, 1])
            B.append(x * x + y * y)
        A, B = np.array(A), np.array(B)
        solution = np.linalg.lstsq(A, B, rcond=None)[0]
        xc, yc, c = solution
        radius_sq = xc * xc + yc * yc - c
        return float(math.sqrt(radius_sq)) if radius_sq > 0 else 0.0
    except Exception:
        return 0.0


def classify_vehicle_trajectory(positions: List[Tuple[float, float, float]],
                                 intersection_y_range: Optional[Tuple[float, float]] = None,
                                 dx_limit: float = DEFAULT_DX_LIMIT,
                                 min_points: int = 3) -> Optional[int]:
    """Per-frame trajectory classification (0=straight, 1=right, 2=left),
    generalizing `analyze_vehicle_turning_in_zone()`. If
    `intersection_y_range` is given, only positions inside that y-band are
    used (matches the notebook exactly); otherwise the last up-to-10
    positions are used so this still works for deployments that haven't
    hand-surveyed an intersection zone. Returns None if too few points."""
    if not positions:
        return None
    if intersection_y_range is not None:
        y_min, y_max = intersection_y_range
        pts = [p for p in positions if y_min <= p[1] <= y_max]
    else:
        pts = list(positions)[-10:]
    if len(pts) < min_points:
        return None
    x_start, x_end = pts[0][0], pts[-1][0]
    dx = x_end - x_start
    if abs(dx) < dx_limit:
        return 0  # straight
    return 1 if dx > 0 else 2  # right : left


class IntegratedLaneVehicleTracker:
    """Ported from `full pipeline fixed turning.ipynb`'s
    `IntegratedLaneVehicleTracker`. Owns lane-centerline detection caching,
    per-vehicle cross-frame kinematics (via `kinematics.py`), per-lane
    aggregate metrics, live per-frame trajectory classification, rolling
    arrival rate, and a stopped-vehicle incident heuristic.
    """

    def __init__(self, fps: float = FPS_DEFAULT, lane_detector=None,
                 lane_assigner=None, class_map: Optional[VehicleClassMap] = None,
                 calibrator: Optional[PixelToMetreCalibrator] = None,
                 dx_limit: float = DEFAULT_DX_LIMIT,
                 incident_stopped_frames: int = DEFAULT_INCIDENT_STOPPED_FRAMES,
                 stop_speed_px_s: float = DEFAULT_STOP_SPEED_PX_S,
                 arrival_window_seconds: float = 60.0,
                 lane_area_px: float = 100000.0):
        self.fps = fps
        self.lane_detector = lane_detector
        self.lane_assigner = lane_assigner
        self.class_map = class_map or DEFAULT_CLASS_MAP
        self.calibrator = calibrator or PixelToMetreCalibrator()
        self.dx_limit = dx_limit
        self.incident_stopped_frames = incident_stopped_frames
        self.stop_speed_px_s = stop_speed_px_s
        self.arrival_window_seconds = arrival_window_seconds
        self.lane_area_px = lane_area_px  # documented placeholder (notebook's own magic constant), see calibrator for the real fix

        self.lane_data: Dict[int, dict] = {}
        self.lane_info_cache: Dict[int, dict] = {}
        self._kinematics: Dict[int, VelocityAccelerationTracker] = {}
        self._arrival_events: Dict[int, deque] = defaultdict(deque)  # lane_id -> deque[source seconds]

    def _kin(self, lane_idx: int) -> VelocityAccelerationTracker:
        if lane_idx not in self._kinematics:
            self._kinematics[lane_idx] = VelocityAccelerationTracker(
                fps=self.fps, calibrator=self.calibrator)
        return self._kinematics[lane_idx]

    def detect_and_update_lanes(self, image, frame_num: int, lane_idx: int = 1,
                                refresh: bool = False) -> Optional[dict]:
        """Detect static lane geometry once, then reuse it for every frame.

        A lane centreline belongs to a fixed camera installation, not a video
        frame. ``refresh=True`` is the explicit recovery path for calibration
        changes; the normal hot path avoids a second YOLO invocation.
        """
        cached = self.lane_data.get(lane_idx, {}).get("lane_info")
        if cached is not None and not refresh:
            lane_info = cached
        elif self.lane_detector is None:
            lane_info = None
        else:
            lane_info = self.lane_detector.detect_centerline(image, visualize=False)

        if lane_idx not in self.lane_data:
            self.lane_data[lane_idx] = {
                "vehicles": defaultdict(_new_vehicle_entry),
                "metrics": {
                    "vehicle_count": 0, "vehicle_count_history": deque(maxlen=100),
                    "speeds": deque(maxlen=100), "accelerations": deque(maxlen=100),
                    "vehicle_types": defaultdict(int), "queue_length": 0.0,
                    "queue_history": deque(maxlen=100), "density": 0.0,
                    "density_history": deque(maxlen=100), "last_update": 0,
                    "arrival_rate": 0.0,
                },
                "centerline": lane_info["centerline"] if lane_info else None,
                "lane_type": lane_info["lane_type"] if lane_info else "unknown",
                "lane_info": lane_info,
            }
        if lane_info is not None:
            self.lane_data[lane_idx]["centerline"] = lane_info["centerline"]
            self.lane_data[lane_idx]["lane_type"] = lane_info["lane_type"]
            self.lane_data[lane_idx]["lane_info"] = lane_info
            self.lane_info_cache[frame_num] = lane_info
        return lane_info

    def set_lane_info(self, lane_info: Optional[dict], lane_idx: int = 1) -> None:
        """Prime static geometry loaded from a deployment cache.

        This deliberately shares the same lane-data shape as the first live
        detection, so vehicle tracking starts normally without invoking the
        lane model on each frame.
        """
        if lane_idx not in self.lane_data:
            self.lane_data[lane_idx] = {
                "vehicles": defaultdict(_new_vehicle_entry),
                "metrics": {
                    "vehicle_count": 0, "vehicle_count_history": deque(maxlen=100),
                    "speeds": deque(maxlen=100), "accelerations": deque(maxlen=100),
                    "vehicle_types": defaultdict(int), "queue_length": 0.0,
                    "queue_history": deque(maxlen=100), "density": 0.0,
                    "density_history": deque(maxlen=100), "last_update": 0,
                    "arrival_rate": 0.0,
                },
                "centerline": None, "lane_type": "unknown", "lane_info": None,
            }
        if lane_info is not None:
            self.lane_data[lane_idx].update({
                "centerline": lane_info["centerline"],
                "lane_type": lane_info["lane_type"],
                "lane_info": lane_info,
            })

    def update_vehicle_in_lane(self, track_id, bbox, cls_id: int, confidence: float,
                                frame_num: int, lane_info: Optional[dict],
                                lane_idx: int = 1,
                                intersection_y_range: Optional[Tuple[float, float]] = None,
                                timestamp_s: Optional[float] = None,
                                metric_point: Optional[Tuple[float, float]] = None,
                                update_metrics: bool = True) -> Optional[dict]:
        x1, y1, x2, y2 = bbox
        center_x, center_y = (x1 + x2) / 2, (y1 + y2) / 2
        lane_position = self.lane_assigner.assign_vehicle_to_lane(bbox, lane_info) \
            if (self.lane_assigner is not None and lane_info is not None) else -1

        if lane_idx not in self.lane_data:
            return None
        lane_data = self.lane_data[lane_idx]
        vehicle_info = lane_data["vehicles"][track_id]

        current_time_s = float(timestamp_s) if timestamp_s is not None else float(frame_num) / self.fps
        previous_time_s = vehicle_info.get("last_seen_time_s")
        if previous_time_s is not None and current_time_s <= previous_time_s:
            raise ValueError("source timestamps must increase strictly for each track")

        is_new_track = vehicle_info["class_id"] is None
        if is_new_track:
            vehicle_info["class_id"] = cls_id
            vehicle_info["first_seen"] = frame_num
            vehicle_info["first_seen_time_s"] = current_time_s
            self._arrival_events[lane_idx].append(current_time_s)

        vehicle_info["positions"].append((center_x, center_y, current_time_s))
        vehicle_info["frames"].append(frame_num)
        vehicle_info["last_seen"] = frame_num
        vehicle_info["last_seen_time_s"] = current_time_s
        vehicle_info["source_time_enabled"] = timestamp_s is not None

        kinematics = self._kin(lane_idx)
        if metric_point is not None:
            kinematics_x, kinematics_y = metric_point
        elif timestamp_s is not None:
            # A road-plane homography needs an approximate tire/road contact
            # location. Bottom-centre is the documented box-only estimate.
            kinematics_x, kinematics_y = center_x, y2
        else:
            # Timestamp-free callers retain the legacy box-centre history.
            kinematics_x, kinematics_y = center_x, center_y
        velocity, acceleration = kinematics.update(
            track_id, kinematics_x, kinematics_y, frame_num, timestamp_s=current_time_s)
        velocity_mps, acceleration_mps2 = kinematics.metric_result(track_id)
        if velocity:
            vehicle_info["velocities"].append(velocity)
        if acceleration:
            vehicle_info["accelerations"].append(acceleration)

        # Stopped-vehicle-for-N-frames incident heuristic.
        if velocity < self.stop_speed_px_s:
            if vehicle_info["stopped_since_time_s"] is None:
                vehicle_info["stopped_since_time_s"] = current_time_s
            stopped_duration_s = max(0.0, current_time_s - vehicle_info["stopped_since_time_s"])
            if timestamp_s is None:
                # Preserve the legacy per-update counter exactly for callers
                # that do not supply a source clock.
                vehicle_info["stopped_frames"] += 1
            else:
                vehicle_info["stopped_frames"] = int(stopped_duration_s * self.fps)
        else:
            vehicle_info["stopped_since_time_s"] = None
            stopped_duration_s = 0.0
            vehicle_info["stopped_frames"] = 0

        # Live, per-frame trajectory classification (not once-per-completed-track).
        traj_code = classify_vehicle_trajectory(
            list(vehicle_info["positions"]), intersection_y_range, self.dx_limit)
        if traj_code is not None:
            vehicle_info["trajectory_code"] = traj_code

        if update_metrics:
            self.update_lane_metrics(lane_idx, frame_num, timestamp_s=current_time_s)

        return {
            "lane_id": lane_idx, "lane_position": lane_position, "track_id": track_id,
            "center": (center_x, center_y), "velocity": velocity, "acceleration": acceleration,
            "velocity_mps": velocity_mps, "acceleration_mps2": acceleration_mps2,
            "stopped_duration_s": stopped_duration_s,
            "class_id": cls_id, "confidence": confidence, "bbox": bbox,
            "trajectory_code": vehicle_info["trajectory_code"],
            "stopped_frames": vehicle_info["stopped_frames"],
        }

    def update_lane_metrics(self, lane_id: int, frame_num: int,
                            timestamp_s: Optional[float] = None) -> None:
        if lane_id not in self.lane_data:
            return
        lane_info = self.lane_data[lane_id]
        vehicles = lane_info["vehicles"]
        metrics = lane_info["metrics"]

        current_vehicles = []
        now_s = float(timestamp_s) if timestamp_s is not None else float(frame_num) / self.fps
        for track_id, vehicle_info in list(vehicles.items()):
            last_seen_s = vehicle_info.get("last_seen_time_s")
            is_recent = (now_s - last_seen_s < 10.0 / max(self.fps, 1e-6)
                         if timestamp_s is not None and last_seen_s is not None
                         else frame_num - vehicle_info["last_seen"] < 10)
            if is_recent:
                current_vehicles.append(track_id)
            else:
                self._kin(lane_id).forget(track_id)
                del vehicles[track_id]

        metrics["vehicle_count"] = len(current_vehicles)
        metrics["vehicle_count_history"].append(len(current_vehicles))

        speeds, accelerations, queue_positions = [], [], []
        vehicle_types = defaultdict(int)
        for track_id in current_vehicles:
            vi = vehicles[track_id]
            if vi["velocities"]:
                speeds.append(vi["velocities"][-1])
            if vi["accelerations"]:
                accelerations.append(vi["accelerations"][-1])
            vehicle_types[self.class_map.name_for(vi["class_id"])] += 1
            if vi["positions"]:
                _, y, _ = vi["positions"][-1]
                if y > 400:
                    queue_positions.append(y)

        if speeds:
            metrics["speeds"].extend(speeds)
        if accelerations:
            metrics["accelerations"].extend(accelerations)
        for vt, count in vehicle_types.items():
            metrics["vehicle_types"][vt] = count

        metrics["queue_length"] = (max(queue_positions) - min(queue_positions)) if len(queue_positions) > 1 else 0.0
        metrics["queue_history"].append(metrics["queue_length"])

        if self.lane_area_px > 0:
            metrics["density"] = len(current_vehicles) / self.lane_area_px * 10000
        metrics["density_history"].append(metrics["density"])

        # Rolling arrival rate (new tracks / minute), documented cap of 12
        # arrivals/min mirroring src/cmnn/dataset.py's flow_rate cap of 8
        # (slightly higher here since this is per-LANE, not per-approach).
        events = self._arrival_events[lane_id]
        cutoff = now_s - self.arrival_window_seconds
        while events and events[0] < cutoff:
            events.popleft()
        arrivals_per_min = len(events) * (60.0 / max(self.arrival_window_seconds, 1e-6))
        metrics["arrival_rate"] = float(np.clip(arrivals_per_min / 12.0, 0.0, 1.0))

        metrics["last_update"] = frame_num

    def advance_time(self, frame_num: int, timestamp_s: Optional[float] = None) -> None:
        """Advance stale-track/arrival windows on frames with no detections."""
        for lane_id in tuple(self.lane_data):
            self.update_lane_metrics(lane_id, frame_num, timestamp_s=timestamp_s)

    def reset_temporal_state(self) -> None:
        """Clear per-episode tracks and time windows while retaining lane geometry."""
        self._kinematics.clear()
        self._arrival_events.clear()
        for lane in self.lane_data.values():
            lane["vehicles"] = defaultdict(_new_vehicle_entry)
            metrics = lane["metrics"]
            metrics.update({
                "vehicle_count": 0, "vehicle_count_history": deque(maxlen=100),
                "speeds": deque(maxlen=100), "accelerations": deque(maxlen=100),
                "vehicle_types": defaultdict(int), "queue_length": 0.0,
                "queue_history": deque(maxlen=100), "density": 0.0,
                "density_history": deque(maxlen=100), "last_update": 0,
                "arrival_rate": 0.0,
            })

    # -- per-frame live signals (Module 6 additions over the notebook) -----
    def get_lane_trajectory_pattern(self, lane_id: int) -> float:
        """Fraction of currently-tracked vehicles in `lane_id` whose latest
        classification is turning (code 1 or 2), matching `LaneState.
        trajectory_pattern`'s documented definition exactly (Module 4:
        "fraction of vehicles in the lane currently executing a turning
        maneuver"). 0.0 if the lane has no tracked vehicles."""
        if lane_id not in self.lane_data:
            return 0.0
        vehicles = self.lane_data[lane_id]["vehicles"]
        if not vehicles:
            return 0.0
        codes = [v["trajectory_code"] for v in vehicles.values() if v["trajectory_code"] is not None]
        if not codes:
            return 0.0
        turning = sum(1 for c in codes if c != 0)
        return float(turning / len(codes))

    def get_lane_arrival_rate(self, lane_id: int) -> float:
        if lane_id not in self.lane_data:
            return 0.0
        return float(self.lane_data[lane_id]["metrics"].get("arrival_rate", 0.0))

    def get_lane_incident_flag(self, lane_id: int) -> float:
        """1.0 if ANY currently-tracked vehicle in this lane has been below
        `stop_speed_px_s` for >= `incident_stopped_frames` consecutive
        frames (documented heuristic -- a genuinely stalled/crashed vehicle,
        not just a vehicle queued at a red light for a normal cycle length;
        `incident_stopped_frames` defaults to 300 frames = 10s at 30fps,
        deliberately longer than a typical signal cycle's red phase so this
        does not fire on ordinary queuing)."""
        if lane_id not in self.lane_data:
            return 0.0
        for vi in self.lane_data[lane_id]["vehicles"].values():
            stopped_since = vi.get("stopped_since_time_s")
            stopped_duration = (vi.get("last_seen_time_s", 0.0) - stopped_since
                                if stopped_since is not None else 0.0)
            incident = (stopped_duration >= self.incident_stopped_frames / max(self.fps, 1e-6)
                        if vi.get("source_time_enabled", False)
                        else vi["stopped_frames"] >= self.incident_stopped_frames)
            if incident:
                return 1.0
        return 0.0

    def get_lane_metrics_summary(self, lane_id: int) -> Optional[dict]:
        if lane_id not in self.lane_data:
            return None
        metrics = self.lane_data[lane_id]["metrics"]
        total_vehicles = sum(metrics["vehicle_types"].values())
        vehicle_type_ratio = {vt: c / total_vehicles for vt, c in metrics["vehicle_types"].items()} \
            if total_vehicles > 0 else {}
        speeds = list(metrics["speeds"])
        accels = list(metrics["accelerations"])
        return {
            "lane_id": lane_id,
            "vehicle_count": metrics["vehicle_count"],
            "average_speed": float(np.mean(speeds)) if speeds else 0.0,
            "average_acceleration": float(np.mean(accels)) if accels else 0.0,
            "traffic_density": metrics["density"],
            "queue_length": metrics["queue_length"],
            "vehicle_type_ratio": vehicle_type_ratio,
            "max_speed": float(np.max(speeds)) if speeds else 0.0,
            "min_speed": float(np.min(speeds)) if speeds else 0.0,
            "speed_std": float(np.std(speeds)) if len(speeds) > 1 else 0.0,
            "acceleration_std": float(np.std(accels)) if len(accels) > 1 else 0.0,
            "vehicle_types": dict(metrics["vehicle_types"]),
            "arrival_rate": metrics.get("arrival_rate", 0.0),
            "trajectory_pattern": self.get_lane_trajectory_pattern(lane_id),
            "incident_flag": self.get_lane_incident_flag(lane_id),
            "timestamp": datetime.now().strftime("%H:%M:%S"),
        }
