"""
Module 6 -- CameraBridge: the real camera-frame -> VehicleRecord bridge.

This REPLACES the Module-5-era stub, which had every defect
`MODULAR_PLAN.md`'s Module 6 section calls out by name:
- hard-coded `E:/datasets/smart traffic system/weights/...` Windows paths
  (fatal off-Windows and off-this-machine) -> now resolved from
  `configs/camera.yaml`, defaulting to the repo-local `vehicle_detection.pt`
  / `lane_weight.pt` via `src.utils.paths.get_project_root()`.
- `model(frame)` (a bare forward pass) followed by reading `boxes.id`, which
  is always `None` because tracking was never enabled -> now
  `model.track(frame, persist=True, tracker=...)`, so `boxes.id` is real.
- a naive `cx // (frame.shape[1] / 2)` 2-way x-coordinate lane split -> now
  `lane_detector.VehicleLaneAssigner` (ported from `folder specific.ipynb`),
  centerline tangent/normal projection + boundary-distance assignment.
- hard-coded `speed = 5.0` -> now real cross-frame kinematics via
  `tracker.IntegratedLaneVehicleTracker` / `kinematics.py`, converted to m/s
  through a `PixelToMetreCalibrator`.
- `cls_id == 2 -> "emergency"` (class id 2 in the REAL `vehicle_detection.pt`
  model is `"auto rickshaw"`, not remotely emergency) -> now the real
  21-class map in `vehicle_classes.py`, read directly from the model's own
  `.names`.

**No physical camera exists for this project** (confirmed: no sample
images/video anywhere in the repo, and `MODULAR_PLAN.md`'s own audit lists
"Hardware availability (M12)" as an open decision item never yet answered).
This module is therefore verified against synthetic frames (see
`tests/test_module6.py` and this module's own `if __name__ == "__main__"`
block) -- documented honestly, not silently assumed to have been tested on
real footage. Every piece of logic is a faithful port of the notebooks'
algorithms, which WERE developed and validated against the real
UA-DETRAC-style dataset referenced throughout those notebooks.
"""
import csv
import json
import os
import tempfile
import time
from typing import Dict, List, Optional, Set, Tuple

import numpy as np

try:
    from ultralytics import YOLO
    ULTRALYTICS_AVAILABLE = True
except ImportError:  # pragma: no cover
    ULTRALYTICS_AVAILABLE = False

from src.perception.vehicle_table import VehicleRecord
from src.perception.lane_direction import LaneDirectionResolver
from src.perception.vehicle_classes import VehicleClassMap, DEFAULT_CLASS_MAP
from src.perception.lane_detector import LaneCenterlineDetector, VehicleLaneAssigner
from src.perception.tracker import IntegratedLaneVehicleTracker
from src.perception.kinematics import PixelToMetreCalibrator, DEFAULT_ASSUMED_PIXELS_PER_METRE
from src.utils.paths import (get_project_root, get_logs_dir, get_weights_dir,
                            get_configs_dir)


# ---------------------------------------------------------------------------
# Config loading
# ---------------------------------------------------------------------------
_DEFAULT_CONFIG = {
    "vehicle_weights_path": "vehicle_detection.pt",
    "lane_weights_path": "lane_weight.pt",
    "device": "cpu",
    "tracker": "bytetrack.yaml",
    "track_confidence_threshold": 0.25,
    "logging": {
        "enabled": True, "subdir": "perception", "max_rows_per_file": 50000,
        "max_bytes_per_file": 10 * 1024 * 1024, "backup_count": 5,
    },
    "calibration": {
        "assumed_pixels_per_metre": DEFAULT_ASSUMED_PIXELS_PER_METRE,
        "lane_width_px": None, "lane_width_m": 3.5,
        "homography_src_points_px": None, "homography_dst_points_m": None,
    },
    "intersection_y_range": [400, 600],
    "turning_dx_limit_px": 60.0,
    "incident_stopped_frames": 300,
    "stop_speed_px_s": 5.0,
    "sync_tolerance_seconds": 0.5,
}


def load_camera_config(config_path: Optional[str] = None) -> dict:
    """Loads `configs/camera.yaml`, merged over documented built-in defaults
    (so a missing/partial config file never crashes -- mirrors
    `src/cmnn/inference.py`'s "never hard-crash for a missing file"
    discipline)."""
    path = config_path or os.path.join(get_configs_dir(), "camera.yaml")
    merged = {k: (dict(v) if isinstance(v, dict) else v) for k, v in _DEFAULT_CONFIG.items()}
    if os.path.exists(path):
        try:
            import yaml
            with open(path, "r", encoding="utf-8") as f:
                loaded = yaml.safe_load(f) or {}
            for k, v in loaded.items():
                if isinstance(v, dict) and isinstance(merged.get(k), dict):
                    merged[k] = {**merged[k], **v}
                else:
                    merged[k] = v
        except Exception as e:  # pragma: no cover - defensive
            print(f"[CameraBridge] Failed to load {path} ({e}); using built-in defaults.")
    return merged


def _build_calibrator(cfg: dict) -> PixelToMetreCalibrator:
    calib = cfg.get("calibration", {})
    src_pts, dst_pts = calib.get("homography_src_points_px"), calib.get("homography_dst_points_m")
    strict = bool(cfg.get("strict_calibration", False))
    if strict and ((src_pts is None) != (dst_pts is None)):
        raise ValueError("strict calibration requires both homography source and destination points")
    if src_pts and dst_pts:
        if strict:
            return PixelToMetreCalibrator.from_homography(src_pts, dst_pts)
        try:
            return PixelToMetreCalibrator.from_homography(src_pts, dst_pts)
        except Exception as e:  # pragma: no cover - legacy configuration compatibility
            print(f"[CameraBridge] Homography calibration failed ({e}); falling back.")
    lane_width_px = calib.get("lane_width_px")
    if lane_width_px is not None:
        lane_width_m = calib.get("lane_width_m")
        if lane_width_m is None:
            if strict:
                raise ValueError("strict lane-width calibration requires lane_width_m")
            lane_width_m = 3.5
        return PixelToMetreCalibrator.from_lane_width(lane_width_px, lane_width_m)
    if strict and calib.get("lane_width_m") is not None:
        raise ValueError("strict lane-width calibration requires lane_width_px and lane_width_m together")
    return PixelToMetreCalibrator(pixels_per_metre=calib.get("assumed_pixels_per_metre",
                                                               DEFAULT_ASSUMED_PIXELS_PER_METRE),
                                   calibrated=False)


# ---------------------------------------------------------------------------
# Per-detection CSV logging with rotation (paper Sec 5.3: "bbox + class +
# confidence + timestamp -> CSV on SD card")
# ---------------------------------------------------------------------------
class RotatingCSVLogger:
    """Size- AND count-based rotating CSV logger. When either the row count
    or the file size on disk crosses its configured limit, the current file
    is renamed to `<path>.1` (existing `.1..N-1` shift up to `.2..N`, the
    oldest `.N` is dropped) and a fresh file with a new header is opened --
    the standard `logging.handlers.RotatingFileHandler` rotation scheme,
    applied to CSV rows instead of log lines (Python's own rotating handler
    is line-oriented and would split a CSV row's header awkwardly across
    rotations, so this is a small dedicated implementation instead of reusing
    it directly)."""

    def __init__(self, base_path: str, fieldnames: List[str], max_rows: int = 50000,
                 max_bytes: int = 10 * 1024 * 1024, backup_count: int = 5):
        self.base_path = base_path
        self.fieldnames = fieldnames
        self.max_rows = max_rows
        self.max_bytes = max_bytes
        self.backup_count = backup_count
        self._row_count = 0
        self._file = None
        self._writer = None
        self._open()

    def _open(self) -> None:
        need_header = (not os.path.exists(self.base_path)) or os.path.getsize(self.base_path) == 0
        self._file = open(self.base_path, "a", newline="", encoding="utf-8")
        self._writer = csv.DictWriter(self._file, fieldnames=self.fieldnames)
        if need_header:
            self._writer.writeheader()
            self._file.flush()
            self._row_count = 0
        else:
            # Resuming an existing file: count its rows once at startup (O(n),
            # acceptable -- only happens once per process, not per detection)
            # so max_rows rotation stays correct across restarts.
            try:
                with open(self.base_path, "r", encoding="utf-8") as f:
                    self._row_count = max(0, sum(1 for _ in f) - 1)
            except Exception:
                self._row_count = 0

    def log_row(self, row: dict) -> None:
        self._writer.writerow(row)
        self._file.flush()
        self._row_count += 1
        if self._row_count >= self.max_rows or os.path.getsize(self.base_path) >= self.max_bytes:
            self._rotate()

    def _rotate(self) -> None:
        self._file.close()
        for i in range(self.backup_count - 1, 0, -1):
            src, dst = f"{self.base_path}.{i}", f"{self.base_path}.{i + 1}"
            if os.path.exists(src):
                if os.path.exists(dst):
                    os.remove(dst)
                os.rename(src, dst)
        first_backup = f"{self.base_path}.1"
        if os.path.exists(first_backup):
            os.remove(first_backup)
        os.rename(self.base_path, first_backup)
        self._row_count = 0
        self._open()

    def close(self) -> None:
        try:
            self._file.close()
        except Exception:
            pass


_DETECTION_LOG_FIELDS = [
    "timestamp", "frame_num", "road_id", "track_id", "class_id", "class_name",
    "confidence", "bbox_x1", "bbox_y1", "bbox_x2", "bbox_y2",
    "lane_id", "speed_mps", "acceleration_mps2", "is_emergency",
]


class CameraBridge:
    """Single-camera bridge: raw frames -> `List[VehicleRecord]`, matching
    the interface the OLD stub already exposed (`process_frame()`) so
    existing/future callers (e.g. `src/perception/state_extractor.py`) don't
    need to change their call sites, just the quality of what comes back.
    """

    def __init__(self,
                 vehicle_weights_path: Optional[str] = None,
                 lane_weights_path: Optional[str] = None,
                 vehicle_model=None,
                 lane_model=None,
                 per_road_tracker: bool = False,
                 device: Optional[str] = None,
                 config_path: Optional[str] = None,
                 road_id: str = "camera_1",
                 fps: float = 30.0,
                 lane_direction_resolver: Optional[LaneDirectionResolver] = None,
                 calibrator: Optional[PixelToMetreCalibrator] = None,
                 enable_logging: Optional[bool] = None,
                 lane_buffer: float = 20.0,
                 lane_cache_path: Optional[str] = None,
                 accepted_vehicle_names: Optional[Set[str]] = None,
                 strict_model_loading: bool = False,
                 camera_prefixed_ids: bool = False):
        cfg = load_camera_config(config_path)
        self.cfg = cfg
        self.road_id = road_id
        self.fps = fps
        self.per_road_tracker = bool(per_road_tracker)
        self.lane_direction_resolver = lane_direction_resolver
        self.device = device or cfg.get("device", "cpu")
        self.tracker_name = cfg.get("tracker", "bytetrack.yaml")
        self.track_confidence_threshold = cfg.get("track_confidence_threshold", 0.25)
        self.tracker_confidence_threshold = cfg.get("tracker_confidence_threshold")
        self.accepted_vehicle_names = (None if accepted_vehicle_names is None else
                                       frozenset(str(name).strip().lower()
                                                 for name in accepted_vehicle_names))
        self.strict_model_loading = bool(strict_model_loading or cfg.get("strict_model_loading", False))
        self.camera_prefixed_ids = bool(camera_prefixed_ids)

        # Resolution order for each weight file:
        #   1. explicit constructor kwarg
        #   2. $STS_VEHICLE_WEIGHTS / $STS_LANE_WEIGHTS (set by run_pipeline.py)
        #   3. configs/camera.yaml, relative to get_weights_dir()
        # An absolute path in the YAML is respected as-is, so a deployment can
        # point at weights outside the repo.
        def _resolve(kwarg, env_var, cfg_key, default_name):
            if kwarg:
                return os.path.abspath(kwarg)
            env = os.environ.get(env_var)
            if env:
                return os.path.abspath(env)
            configured = cfg.get(cfg_key, default_name)
            if os.path.isabs(configured):
                return configured
            return os.path.join(get_weights_dir(), configured)

        vw_path = _resolve(vehicle_weights_path, "STS_VEHICLE_WEIGHTS",
                           "vehicle_weights_path", "vehicle_detection.pt")
        lw_path = _resolve(lane_weights_path, "STS_LANE_WEIGHTS",
                           "lane_weights_path", "lane_weight.pt")
        # A bare filename (not already absolute) in the config is resolved
        # relative to the project root, NOT the current working directory --
        # this is exactly the "no absolute drive letters, no CWD-dependent
        # relative paths" fix the task calls for.
        if not os.path.isabs(vw_path):
            vw_path = os.path.join(get_project_root(), vw_path)
        if not os.path.isabs(lw_path):
            lw_path = os.path.join(get_project_root(), lw_path)
        self.vehicle_weights_path = vw_path
        self.lane_weights_path = lw_path

        self.vehicle_model = vehicle_model
        self.lane_model = lane_model
        self.models_loaded = False
        self.class_map: VehicleClassMap = DEFAULT_CLASS_MAP
        if ULTRALYTICS_AVAILABLE:
            try:
                if self.vehicle_model is None:
                    self.vehicle_model = YOLO(self.vehicle_weights_path)
                if self.lane_model is None:
                    self.lane_model = YOLO(self.lane_weights_path)
                self.class_map = VehicleClassMap.from_model(self.vehicle_model)
                self.models_loaded = True
            except Exception as e:  # pragma: no cover - defensive
                print(f"[CameraBridge] Failed to load YOLO models ({e}); operating in stub mode "
                      f"(process_frame() will return an empty list).")
                if self.strict_model_loading:
                    raise RuntimeError(
                        f"Requested detector assets could not be loaded: vehicle={vw_path}; lane={lw_path}"
                    ) from e
        else:
            print("[CameraBridge] ultralytics not installed -- operating in stub mode.")
            if self.strict_model_loading:
                raise RuntimeError("Ultralytics is required by this camera configuration")

        # The lane model's boxes are sparse on the UA-DETRAC scenes.  Keep
        # this threshold explicit and configurable rather than silently
        # treating a failed 0.50 default as "no traffic" downstream.
        self.lane_detector = LaneCenterlineDetector(
            model=self.lane_model,
            confidence_threshold=float(cfg.get("lane_confidence_threshold", 0.30)),
        )
        self.lane_assigner = VehicleLaneAssigner(lane_buffer=lane_buffer)

        self.calibrator = calibrator or _build_calibrator(cfg)

        self.tracker = IntegratedLaneVehicleTracker(
            fps=fps, lane_detector=self.lane_detector, lane_assigner=self.lane_assigner,
            class_map=self.class_map, calibrator=self.calibrator,
            dx_limit=cfg.get("turning_dx_limit_px", 60.0),
            incident_stopped_frames=cfg.get("incident_stopped_frames", 300),
            stop_speed_px_s=cfg.get("stop_speed_px_s", 5.0),
        )
        self.intersection_y_range: Tuple[float, float] = tuple(cfg.get("intersection_y_range", [400, 600]))
        # The single internal lane-tracking "region" this camera owns --
        # sub-lane 0/1 (left/right) distinctions from VehicleLaneAssigner are
        # reported per-VehicleRecord (lane_id string) but aggregate metrics
        # (trajectory pattern, arrival rate, incident flag) are tracked once
        # per camera/region, matching the notebook's own `lane_idx = 1`
        # single-region design -- documented simplification, see this
        # module's docstring / HANDOFF_MODULE_6.md.
        self._region_idx = 1
        self.lane_cache_path = os.path.abspath(lane_cache_path) if lane_cache_path else None
        cached_lane_info = self._load_lane_cache()
        self._lane_geometry_initialised = cached_lane_info is not None
        if cached_lane_info is not None:
            self.tracker.set_lane_info(cached_lane_info, self._region_idx)

        self.frame_num = 0
        self._last_mean_confidence = 1.0
        self._last_stage_timings_ms = {"lane": 0.0, "detect": 0.0, "track_extract": 0.0}
        # Raw vehicle detections are intentionally retained separately from
        # VehicleRecords.  A record additionally needs a track id and a valid
        # lane assignment, so it is not an appropriate measure of detector
        # quality (nor of the Phase-1 detection-rate gate).
        self._last_raw_detections: List[dict] = []
        self._next_local_track_id = 1
        self._local_tracks: Dict[int, Tuple[np.ndarray, int]] = {}
        self._last_source_timestamp_s: Optional[float] = None
        self._last_source_frame_index: Optional[int] = None

        do_log = enable_logging if enable_logging is not None else cfg.get("logging", {}).get("enabled", True)
        self.logger: Optional[RotatingCSVLogger] = None
        if do_log:
            log_cfg = cfg.get("logging", {})
            log_dir = os.path.join(get_logs_dir(), log_cfg.get("subdir", "perception"))
            os.makedirs(log_dir, exist_ok=True)
            log_path = os.path.join(log_dir, f"detections_{road_id}.csv")
            self.logger = RotatingCSVLogger(
                log_path, fieldnames=_DETECTION_LOG_FIELDS,
                max_rows=log_cfg.get("max_rows_per_file", 50000),
                max_bytes=log_cfg.get("max_bytes_per_file", 10 * 1024 * 1024),
                backup_count=log_cfg.get("backup_count", 5),
            )

    @staticmethod
    def _json_lane_info(lane_info: dict) -> dict:
        """Convert NumPy lane geometry to a portable operator-reviewable cache."""
        def convert(value):
            if isinstance(value, np.ndarray):
                return convert(value.tolist())
            if isinstance(value, np.generic):
                return value.item()
            if isinstance(value, dict):
                return {str(key): convert(item) for key, item in value.items()}
            if isinstance(value, (tuple, list)):
                return [convert(item) for item in value]
            return value

        return convert(lane_info)

    def _load_lane_cache(self) -> Optional[dict]:
        if not self.lane_cache_path or not os.path.isfile(self.lane_cache_path):
            return None
        try:
            with open(self.lane_cache_path, encoding="utf-8") as f:
                payload = json.load(f)
            if payload.get("road_id") != self.road_id:
                raise ValueError("road_id mismatch")
            info = payload["lane_info"]
            for key in ("lane_points", "centerline", "left_boundary", "right_boundary"):
                if info.get(key) is not None:
                    info[key] = np.asarray(info[key], dtype=float)
            return info
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
            print(f"[CameraBridge] Ignoring invalid lane cache {self.lane_cache_path}: {exc}")
            return None

    def initialise_lanes(self, frame: np.ndarray, refresh: bool = False) -> Optional[dict]:
        """Detect static lane geometry once, persist it, and reuse it thereafter."""
        cached = self.tracker.lane_data.get(self._region_idx, {}).get("lane_info")
        if self._lane_geometry_initialised and not refresh:
            return cached
        info = self.tracker.detect_and_update_lanes(frame, self.frame_num,
                                                    lane_idx=self._region_idx, refresh=refresh)
        # A failed first calibration is still a completed attempt: retrying a
        # second YOLO model on every frame would defeat the edge budget. An
        # operator can explicitly request ``refresh=True`` after fixing ROI.
        self._lane_geometry_initialised = True
        if info is not None and self.lane_cache_path:
            cache_dir = os.path.dirname(self.lane_cache_path)
            os.makedirs(cache_dir, exist_ok=True)
            fd, temporary = tempfile.mkstemp(prefix=".lane-cache-", suffix=".json", dir=cache_dir)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump({"version": 1, "road_id": self.road_id,
                               "lane_info": self._json_lane_info(info)}, f, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(temporary, self.lane_cache_path)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        return info

    def _local_track_ids(self, boxes: np.ndarray) -> np.ndarray:
        """Associate detections within one camera when the YOLO session is shared.

        Ultralytics stores ByteTrack state on the model predictor.  Sharing a
        ``model.track(..., persist=True)`` session across cameras therefore
        mixes identities between scenes.  The runner uses this deliberately
        small, scene-local nearest-centre associator instead; kinematics and
        history still live in this bridge's IntegratedLaneVehicleTracker.
        """
        active = {track_id: (center, frame)
                  for track_id, (center, frame) in self._local_tracks.items()
                  if self.frame_num - frame <= 10}
        assigned, used = [], set()
        for box in boxes:
            center = np.asarray([(box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0], dtype=float)
            candidates = [(float(np.linalg.norm(center - previous)), track_id)
                          for track_id, (previous, _frame) in active.items()
                          if track_id not in used]
            distance, track_id = min(candidates, default=(float("inf"), None))
            if track_id is None or distance > 120.0:
                track_id = self._next_local_track_id
                self._next_local_track_id += 1
            used.add(track_id)
            active[track_id] = (center, self.frame_num)
            assigned.append(track_id)
        self._local_tracks = active
        return np.asarray(assigned, dtype=int)

    # -- main entry point ---------------------------------------------------
    def process_frame(self, frame: np.ndarray, timestamp: Optional[float] = None, *,
                      source_timestamp_s: Optional[float] = None,
                      source_frame_index: Optional[int] = None) -> List[VehicleRecord]:
        """Process one BGR frame (as `cv2.imread`/video-capture would
        produce) into a list of `VehicleRecord`s with real per-vehicle
        tracking id, lane assignment, speed/acceleration (m/s, m/s^2 via the
        attached calibrator), and class/emergency status."""
        if not self.models_loaded:
            return []
        timestamp = timestamp if timestamp is not None else time.time()
        if source_timestamp_s is not None:
            source_timestamp_s = float(source_timestamp_s)
            if not np.isfinite(source_timestamp_s):
                raise ValueError("source_timestamp_s must be finite")
            if (self._last_source_timestamp_s is not None
                    and source_timestamp_s <= self._last_source_timestamp_s):
                raise ValueError("source timestamps must increase strictly; reset the stream at a discontinuity")
        if source_frame_index is not None:
            source_frame_index = int(source_frame_index)
            if (self._last_source_frame_index is not None
                    and source_frame_index <= self._last_source_frame_index):
                raise ValueError("source frame indices must increase strictly; reset the stream at a discontinuity")
        self.frame_num += 1
        if source_timestamp_s is not None:
            self._last_source_timestamp_s = source_timestamp_s
        if source_frame_index is not None:
            self._last_source_frame_index = source_frame_index

        lane_started = time.perf_counter()
        lane_info = self.initialise_lanes(frame)
        self._last_stage_timings_ms["lane"] = (time.perf_counter() - lane_started) * 1000.0
        # A cropped approach using point-motion semantics does not require a
        # visible painted centreline to distinguish incoming from outgoing.
        # Still initialise tracker state with a neutral centreline so its
        # kinematic history remains available when a lane detector cannot see
        # enough markings in that crop (common in the WIBAM public footage).
        motion_direction = (self.lane_direction_resolver is not None and
                            self.lane_direction_resolver.direction_mode_for(self.road_id) == "toward_point")
        if lane_info is None and motion_direction:
            height, width = frame.shape[:2]
            lane_info = {"centerline": np.asarray([[width / 2.0, 0.0], [width / 2.0, float(height)]]),
                         "lane_points": np.empty((0, 2)), "lane_type": "synthetic_motion_roi",
                         "is_straight": True, "num_points": 0}
            self.tracker.set_lane_info(lane_info, self._region_idx)

        detection_started = time.perf_counter()
        if self.per_road_tracker:
            results = self.vehicle_model.predict(frame, verbose=False, device=self.device)
        else:
            track_kwargs = {"persist": True, "tracker": self.tracker_name,
                            "verbose": False, "device": self.device}
            # Keep legacy call defaults intact. The separate YOLO26 config
            # lowers association confidence so ByteTrack can use its low-score
            # detections, while reportable VehicleRecords still use the
            # independent track_confidence_threshold below.
            if self.tracker_confidence_threshold is not None:
                track_kwargs["conf"] = float(self.tracker_confidence_threshold)
            results = self.vehicle_model.track(frame, **track_kwargs)
        self._last_stage_timings_ms["detect"] = (time.perf_counter() - detection_started) * 1000.0

        tracking_started = time.perf_counter()
        records: List[VehicleRecord] = []
        confidences: List[float] = []
        self._last_raw_detections = []
        if results and len(results) > 0 and results[0].boxes is not None:
            boxes = results[0].boxes.xyxy.cpu().numpy()
            cls_ids = results[0].boxes.cls.cpu().numpy().astype(int)
            confs = results[0].boxes.conf.cpu().numpy()
            ids = results[0].boxes.id
            track_ids = (self._local_track_ids(boxes) if self.per_road_tracker
                         else (ids.cpu().numpy().astype(int) if ids is not None else None))

            names = [self.class_map.name_for(cls_id).strip().lower() for cls_id in cls_ids]
            accepted = np.asarray([
                self.accepted_vehicle_names is None or name in self.accepted_vehicle_names
                for name in names
            ], dtype=bool)

            self._last_raw_detections = [
                {"class_id": int(cls_id), "class_name": self.class_map.name_for(int(cls_id)),
                 "confidence": float(conf), "track_id": (int(track_id) if track_ids is not None else None),
                 "accepted_vehicle": bool(is_vehicle), "box": [float(value) for value in box]}
                for box, track_id, cls_id, conf, is_vehicle in zip(
                    boxes, track_ids if track_ids is not None else [None] * len(boxes),
                    cls_ids, confs, accepted)
                if conf >= self.track_confidence_threshold
            ]
            # ByteTrack may withhold ids on the first frame.  The raw result
            # above still counts for detector validation; records must remain
            # track-backed to preserve velocity semantics.
            if track_ids is None:
                self._last_mean_confidence = (float(np.mean([d["confidence"] for d in self._last_raw_detections]))
                                              if self._last_raw_detections else 1.0)
                self.tracker.advance_time(self.frame_num, timestamp_s=source_timestamp_s)
                self._last_stage_timings_ms["track_extract"] = (time.perf_counter() - tracking_started) * 1000.0
                return records

            for box, track_id, cls_id, conf, is_vehicle in zip(boxes, track_ids, cls_ids, confs, accepted):
                if not is_vehicle:
                    continue
                if conf < self.track_confidence_threshold:
                    continue
                confidences.append(float(conf))

                vd = self.tracker.update_vehicle_in_lane(
                    int(track_id), box.tolist(), int(cls_id), float(conf), self.frame_num,
                    lane_info, lane_idx=self._region_idx, intersection_y_range=self.intersection_y_range,
                    timestamp_s=source_timestamp_s,
                    metric_point=((float((box[0] + box[2]) / 2.0), float(box[3]))
                                  if source_timestamp_s is not None else None),
                    update_metrics=False)
                if vd is None:
                    continue

                # An unassigned detection has no defensible incoming/outgoing
                # direction.  Do not silently count it as lane 0/incoming.
                if vd["lane_position"] not in (0, 1) and not motion_direction:
                    continue
                # In point-motion mode the ROI owns one approach and the
                # incoming/outgoing flag derives from the track vector, not
                # an arbitrary side of an often-invisible centreline.
                sub_lane = vd["lane_position"] if vd["lane_position"] in (0, 1) else 0
                lane_id = f"{self.road_id}_lane_{sub_lane}"
                class_name = self.class_map.name_for(cls_id)
                is_emergency = self.class_map.is_emergency(cls_id)

                if source_timestamp_s is not None:
                    speed_mps = max(0.0, vd["velocity_mps"])
                    accel_mps2 = vd["acceleration_mps2"]
                else:
                    # Keep legacy callers on their established scalar
                    # calibration path; source-clocked replay uses the
                    # pointwise homography-aware metric values above.
                    speed_mps = max(0.0, self.calibrator.px_to_m(vd["velocity"]))
                    accel_mps2 = self.calibrator.px_to_m(vd["acceleration"])
                waiting_time_s = (vd["stopped_duration_s"] if source_timestamp_s is not None
                                  else vd["stopped_frames"] / max(self.fps, 1e-6))
                cx, cy = vd["center"]

                records.append(VehicleRecord(
                    vehicle_id=(f"{self.road_id}:{track_id}" if self.camera_prefixed_ids
                                else str(track_id)), lane_id=lane_id, road_id=self.road_id,
                    vehicle_type=class_name, speed=speed_mps,
                    position=float(np.clip(cy / max(frame.shape[0], 1), 0.0, 1.0)),
                    waiting_time=waiting_time_s, emergency_status=is_emergency,
                    acceleration=accel_mps2,
                    bbox=tuple(box.tolist()),
                    confidence=float(conf),
                    turn_code=vd.get("trajectory_code"),
                    is_incoming=(self.lane_direction_resolver.is_incoming(
                                     self.road_id, sub_lane, track_id=track_id, center=(cx, cy))
                                 if self.lane_direction_resolver is not None else True),
                    image_x=float(cx), image_y=float(cy),
                ))

                if self.logger is not None:
                    x1, y1, x2, y2 = box.tolist()
                    self.logger.log_row({
                        "timestamp": (source_timestamp_s if source_timestamp_s is not None else timestamp),
                        "frame_num": (source_frame_index if source_frame_index is not None else self.frame_num),
                        "road_id": self.road_id,
                        "track_id": int(track_id), "class_id": int(cls_id), "class_name": class_name,
                        "confidence": float(conf), "bbox_x1": x1, "bbox_y1": y1, "bbox_x2": x2, "bbox_y2": y2,
                        "lane_id": lane_id, "speed_mps": speed_mps, "acceleration_mps2": accel_mps2,
                        "is_emergency": int(is_emergency),
                    })

        # Update/prune after every observation in this frame has been applied.
        # A per-detection update can otherwise delete another track during an
        # irregular sampling gap before its current-frame box is processed.
        self.tracker.advance_time(self.frame_num, timestamp_s=source_timestamp_s)
        self._last_mean_confidence = float(np.mean(confidences)) if confidences else 1.0
        self._last_stage_timings_ms["track_extract"] = (time.perf_counter() - tracking_started) * 1000.0
        return records

    def reset_stream(self) -> None:
        """Reset temporal state at episode/clip boundaries, retaining lane geometry."""
        self.frame_num = 0
        self._last_source_timestamp_s = None
        self._last_source_frame_index = None
        self._next_local_track_id = 1
        self._local_tracks.clear()
        self.tracker.reset_temporal_state()
        predictor = getattr(self.vehicle_model, "predictor", None)
        trackers = getattr(predictor, "trackers", None)
        if trackers is not None:
            for tracker in trackers:
                reset = getattr(tracker, "reset", None)
                if not callable(reset):
                    raise RuntimeError("ByteTrack session does not expose reset(); recreate this camera predictor")
                reset()
            if hasattr(predictor, "vid_path"):
                predictor.vid_path = [None] * len(trackers)
        self._last_raw_detections = []
        self._last_mean_confidence = 1.0

    # -- StateExtractor integration hooks (paper Sec 5.5 field wiring) ------
    def mean_detection_confidence(self) -> float:
        """Mean YOLO confidence over the last `process_frame()` call's
        detections -- feeds `StateExtractor.extract(detection_confidence=...)`.
        Defaults to 1.0 (matches the pre-Module-6 default) if the last frame
        had zero detections."""
        return self._last_mean_confidence

    def last_raw_detections(self) -> List[dict]:
        """Return detector outputs from the most recently processed frame.

        This deliberately excludes lane/tracker filtering and is therefore
        suitable for detector health checks only, not traffic-state assembly.
        """
        return list(self._last_raw_detections)

    def last_stage_timings_ms(self) -> dict:
        """Return the latest lane/detect/track-extract timing breakdown."""
        return dict(self._last_stage_timings_ms)

    def get_lane_trajectory_patterns(self) -> Dict[str, float]:
        """{lane_id: fraction_turning} for both sub-lanes of this camera's
        approach -- both currently read the same per-camera/region value
        (see `_region_idx` docstring above for why: the tracker keeps one
        turning-classification pool per camera, not per left/right
        sub-lane)."""
        pattern = self.tracker.get_lane_trajectory_pattern(self._region_idx)
        return {f"{self.road_id}_lane_0": pattern, f"{self.road_id}_lane_1": pattern}

    def get_lane_arrival_rates(self) -> Dict[str, float]:
        rate = self.tracker.get_lane_arrival_rate(self._region_idx)
        return {f"{self.road_id}_lane_0": rate, f"{self.road_id}_lane_1": rate}

    def get_incident_lanes(self) -> Set[str]:
        if self.tracker.get_lane_incident_flag(self._region_idx) > 0.5:
            return {f"{self.road_id}_lane_0", f"{self.road_id}_lane_1"}
        return set()

    def close(self) -> None:
        if self.logger is not None:
            self.logger.close()


class MultiCameraBridge:
    """Owns one `CameraBridge` per camera/approach (`road_id`), giving each
    its own `IntegratedLaneVehicleTracker` -- i.e. an independent per-lane
    "memory bank" per camera, per paper Sec 5.3's "multi-camera temporal
    synchronization; per-lane memory banks" requirement. Frames are submitted
    per-camera as they arrive (`submit_frame`) and processed together only
    once a frame from every configured camera is available and their
    timestamps mutually lie within `sync_tolerance_seconds` -- the practical
    software-only approximation of hardware-triggered synchronized capture
    (a real deployment with hardware sync would not need the tolerance
    check at all; documented as the honest fallback here).
    """

    def __init__(self, road_ids: List[str], sync_tolerance_seconds: Optional[float] = None,
                 config_path: Optional[str] = None, **shared_kwargs):
        cfg = load_camera_config(config_path)
        self.sync_tolerance_seconds = (sync_tolerance_seconds
                                        if sync_tolerance_seconds is not None
                                        else cfg.get("sync_tolerance_seconds", 0.5))
        self.bridges: Dict[str, CameraBridge] = {}
        shared_vehicle_model = shared_kwargs.pop("vehicle_model", None)
        shared_lane_model = shared_kwargs.pop("lane_model", None)
        # Every bridge below reuses one YOLO session, and ByteTrack's state
        # lives on that session's predictor: `model.track(persist=True)` from
        # several cameras would interleave their identities (see
        # CameraBridge._local_track_ids). Scene-local association is therefore
        # the only correct default here; a caller can still override it.
        shared_kwargs.setdefault("per_road_tracker", True)
        for road_id in road_ids:
            bridge = CameraBridge(road_id=road_id, config_path=config_path,
                                  vehicle_model=shared_vehicle_model,
                                  lane_model=shared_lane_model, **shared_kwargs)
            shared_vehicle_model = bridge.vehicle_model
            shared_lane_model = bridge.lane_model
            self.bridges[road_id] = bridge
        self._buffers: Dict[str, List[Tuple[float, np.ndarray]]] = {r: [] for r in road_ids}

    def submit_frame(self, road_id: str, frame: np.ndarray, timestamp: Optional[float] = None) -> None:
        if road_id not in self._buffers:
            raise KeyError(f"Unknown camera road_id: {road_id!r}")
        self._buffers[road_id].append((timestamp if timestamp is not None else time.time(), frame))

    def process_synchronized(self) -> Dict:
        """Pops the oldest buffered frame from EVERY camera (best-effort
        temporal alignment) and processes each through its own
        `CameraBridge`. Returns `{}` if any camera has no buffered frame
        yet. Returns `{"synchronized": bool, "spread_seconds": float,
        "records": {road_id: [VehicleRecord, ...]}}` otherwise --
        `synchronized=False` flags (without discarding the data) that the
        chosen frames' timestamps spread beyond `sync_tolerance_seconds`."""
        if not self._buffers or any(len(buf) == 0 for buf in self._buffers.values()):
            return {}
        chosen = {road_id: buf.pop(0) for road_id, buf in self._buffers.items()}
        timestamps = [ts for ts, _ in chosen.values()]
        spread = max(timestamps) - min(timestamps) if len(timestamps) > 1 else 0.0
        records = {road_id: self.bridges[road_id].process_frame(frame, timestamp=ts)
                   for road_id, (ts, frame) in chosen.items()}
        return {"synchronized": spread <= self.sync_tolerance_seconds, "spread_seconds": spread,
                "records": records}

    def close(self) -> None:
        for bridge in self.bridges.values():
            bridge.close()


if __name__ == "__main__":
    # Minimal manual smoke check against a synthetic frame -- see
    # tests/test_module6.py for the real (documented, honest) verification.
    bridge = CameraBridge(road_id="demo")
    print(f"models_loaded={bridge.models_loaded}, "
          f"vehicle_weights={bridge.vehicle_weights_path}, "
          f"lane_weights={bridge.lane_weights_path}")
    synthetic = (np.random.rand(480, 640, 3) * 255).astype(np.uint8)
    records = bridge.process_frame(synthetic)
    print(f"process_frame() -> {len(records)} VehicleRecord(s) on a random synthetic frame "
          f"(expected near-zero on noise; this only checks the pipeline runs end to end).")
    bridge.close()
