"""
Module 6 -- cross-frame velocity/acceleration estimation, ported from
`mpmc velocity and acc.ipynb`, plus a pixel<->metre calibrator (homography or
simple scale) so speed/density/queue-length can be reported in real units
instead of raw pixels.

Ported logic (kept faithful to the notebook, not rewritten):
- `calculate_velocity(prev_point, curr_point, dt)`: straight-line pixel
  distance / dt -- notebook cell "def calculate_velocity(prev_point,
  curr_point, dt=1/FPS)".
- `VelocityAccelerationTracker`: object-oriented replacement for the
  notebook's two module-level globals `TRACK_HISTORY` / `VEHICLE_VELOCITIES`
  plus its `update_velocity_history()` / `get_average_velocity()` functions.
  Kept as a class (not globals) so multiple cameras/lanes can each own an
  independent tracker instance without cross-talk -- the notebook's global
  dicts would silently merge state across camera_bridge instances.

New in this module (not in the notebook, needed to close Module 5's
Assumption 9 "live-inference unit mismatch" caveat and the paper's Sec 5.3
"homography ... pixel-to-metre calibration" requirement):
- `PixelToMetreCalibrator`: full 4-point homography (`cv2.findHomography`,
  the same call `each lane.ipynb`'s `analyze_turning_with_lane_metrics()`
  and `mpmc velocity and acc.ipynb`'s turning-analysis section already use
  for a bird's-eye "warped" view) OR a simple single-scale-factor fallback
  when only a known reference length (e.g. a lane's real-world width) is
  available -- the common case for a first deployment where the full 4-point
  ground-truth correspondence hasn't been surveyed yet.
"""
import math
from collections import defaultdict, deque
from typing import Deque, Dict, Optional, Tuple

import numpy as np

try:
    import cv2
    _CV2_AVAILABLE = True
except ImportError:  # pragma: no cover
    _CV2_AVAILABLE = False

# Documented comfort-range bound for normalizing acceleration to the
# LaneState.vehicle_acceleration_mean convention (see traffic_state.py
# docstring, which is off-limits to modify in this module): "0.5 = zero mean
# acceleration ... (a + max_decel) / (max_accel + max_decel)". That formula
# only evaluates to exactly 0.5 at a=0 when max_accel == max_decel, so a
# SINGLE symmetric bound is used (not independent accel/decel limits) --
# 4.0 m/s^2 is a typical passenger-vehicle hard-braking/hard-acceleration
# bound, NOT paper-specified -- documented assumption.
MAX_COMFORTABLE_ACCEL_MPS2 = 4.0
MAX_COMFORTABLE_DECEL_MPS2 = 4.0

# Fallback assumed scale when no real camera calibration exists yet (no
# camera is physically installed for this project -- see camera_bridge.py's
# module docstring). 25 px/metre is a documented placeholder or of the
# same order as a 720p camera viewing a ~15m-wide 4-lane approach from a
# moderate mounting height; MUST be replaced with a real calibration once a
# camera is installed (see PixelToMetreCalibrator.from_lane_width /
# .from_homography for how to supply the real one).
DEFAULT_ASSUMED_PIXELS_PER_METRE = 25.0


def normalize_acceleration(acceleration_mps2: float) -> float:
    """Module-level version of `VelocityAccelerationTracker.
    normalized_acceleration()` -- standalone so callers that already have a
    real m/s^2 value (e.g. `StateExtractor.extract()` averaging
    `VehicleRecord.acceleration` across a lane) don't need to construct a
    whole tracker instance just to reuse the normalization formula. Both
    implementations MUST stay identical (single source of truth is really
    this function; the instance method delegates to it)."""
    denom = MAX_COMFORTABLE_ACCEL_MPS2 + MAX_COMFORTABLE_DECEL_MPS2
    val = (acceleration_mps2 + MAX_COMFORTABLE_DECEL_MPS2) / denom
    return float(np.clip(val, 0.0, 1.0))


def calculate_velocity(prev_point: Optional[Tuple[float, float]],
                        curr_point: Optional[Tuple[float, float]],
                        dt: float) -> float:
    """Ported verbatim (semantics) from `mpmc velocity and acc.ipynb`'s
    `calculate_velocity()`: straight-line pixel distance / dt. Returns 0 if
    either point is missing or dt <= 0."""
    if prev_point is None or curr_point is None or dt <= 0:
        return 0.0
    x1, y1 = prev_point
    x2, y2 = curr_point
    dx = x2 - x1
    dy = y2 - y1
    distance = math.sqrt(dx ** 2 + dy ** 2)
    return distance / dt


class PixelToMetreCalibrator:
    """Paper Sec 5.3 homography / pixel-to-metre calibration.

    Two construction paths:
    1. `from_homography(src_points_px, dst_points_m)` -- full 4-point
       `cv2.findHomography` (the ground-truth-survey path: 4 known
       real-world points, e.g. lane-marking corners measured with a tape
       measure, and their pixel coordinates in the camera view). This is
       the geometrically correct general-position transform, and the same
       `cv2.findHomography`/`cv2.perspectiveTransform` pair already used in
       `each lane.ipynb`/`mpmc velocity and acc.ipynb`'s turning-analysis
       "warped view" sections.
    2. `from_lane_width(lane_width_px, lane_width_m)` -- a single
       isotropic scale factor from one known reference length (e.g. the
       painted lane width, easy to measure without a full survey). Coarser
       (assumes uniform scale across the whole frame, wrong under strong
       perspective) but requires only one measurement -- the realistic
       first-deployment case before a full 4-point survey exists.

    If neither is available, `PixelToMetreCalibrator()` (no args) falls back
    to `DEFAULT_ASSUMED_PIXELS_PER_METRE` -- loudly logged as uncalibrated so
    nobody mistakes the resulting "metres" for a real measurement.
    """

    def __init__(self, pixels_per_metre: float = DEFAULT_ASSUMED_PIXELS_PER_METRE,
                 homography: Optional[np.ndarray] = None, calibrated: bool = False):
        pixels_per_metre = float(pixels_per_metre)
        if not math.isfinite(pixels_per_metre) or pixels_per_metre <= 0:
            raise ValueError("pixels_per_metre must be finite and positive")
        self.pixels_per_metre = pixels_per_metre
        self.homography = homography
        self.calibrated = calibrated
        if not calibrated:
            print(
                "[PixelToMetreCalibrator] WARNING: using an UNCALIBRATED "
                f"assumed scale of {pixels_per_metre:.1f} px/m -- speed/density/"
                "queue-length real-unit outputs are NOT metrically accurate "
                "until a real calibration is supplied via "
                "from_homography()/from_lane_width(). See kinematics.py "
                "module docstring."
            )

    @classmethod
    def from_lane_width(cls, lane_width_px: float, lane_width_m: float = 3.5) -> "PixelToMetreCalibrator":
        """Simple single-scale calibration from one known reference length.
        `lane_width_m=3.5` is the common Indian Roads Congress standard lane
        width (documented assumption, not measured -- override with a real
        survey value when available)."""
        lane_width_px, lane_width_m = float(lane_width_px), float(lane_width_m)
        if (not math.isfinite(lane_width_px) or not math.isfinite(lane_width_m)
                or lane_width_px <= 0 or lane_width_m <= 0):
            raise ValueError("lane_width_px and lane_width_m must be finite and positive")
        return cls(pixels_per_metre=lane_width_px / lane_width_m, calibrated=True)

    @classmethod
    def from_homography(cls, src_points_px, dst_points_m) -> "PixelToMetreCalibrator":
        """Full 4-point (or more) homography from pixel coordinates to
        real-world metre coordinates in a bird's-eye (top-down) frame.
        `src_points_px`/`dst_points_m`: Nx2 array-likes, N>=4."""
        if not _CV2_AVAILABLE:
            raise ImportError("cv2 (opencv-python) is required for homography calibration.")
        src = np.asarray(src_points_px, dtype=np.float32)
        dst = np.asarray(dst_points_m, dtype=np.float32)
        if (src.ndim != 2 or dst.ndim != 2 or src.shape != dst.shape
                or src.shape[1:] != (2,) or src.shape[0] < 4
                or not np.isfinite(src).all() or not np.isfinite(dst).all()):
            raise ValueError("homography points must be matching finite Nx2 arrays with N >= 4")
        H, _ = cv2.findHomography(src, dst)
        if H is None:
            raise ValueError("cv2.findHomography failed to compute a homography from the given points.")
        # Also derive an approximate isotropic scale (average of the two
        # axis scales at the centroid) so callers that only need a scalar
        # px/s -> m/s speed conversion (not a full point transform) still
        # get a sane number without re-deriving it per call.
        pts_m = cls._transform_points(H, src)
        span_px = np.linalg.norm(src.max(axis=0) - src.min(axis=0))
        span_m = np.linalg.norm(pts_m.max(axis=0) - pts_m.min(axis=0))
        approx_scale = span_px / span_m if span_m > 1e-6 else DEFAULT_ASSUMED_PIXELS_PER_METRE
        return cls(pixels_per_metre=approx_scale, homography=H, calibrated=True)

    @staticmethod
    def _transform_points(H: np.ndarray, points_px: np.ndarray) -> np.ndarray:
        pts = points_px.reshape(-1, 1, 2).astype(np.float32)
        warped = cv2.perspectiveTransform(pts, H)
        return warped.reshape(-1, 2)

    def pixel_point_to_metres(self, x: float, y: float) -> Tuple[float, float]:
        if self.homography is not None:
            out = self._transform_points(self.homography, np.array([[x, y]], dtype=np.float32))
            return float(out[0, 0]), float(out[0, 1])
        # No full homography: approximate by isotropic scale from origin.
        return x / self.pixels_per_metre, y / self.pixels_per_metre

    def px_to_m(self, distance_px: float) -> float:
        """Scalar pixel distance/speed/acceleration-magnitude -> metres,
        using the isotropic scale (exact when constructed via
        from_lane_width; an approximation of the true homography scale when
        constructed via from_homography, since a real homography's scale
        varies with position -- documented, acceptable for a single scalar
        speed/accel conversion)."""
        return distance_px / self.pixels_per_metre


class VelocityAccelerationTracker:
    """Object-oriented port of `mpmc velocity and acc.ipynb`'s
    `TRACK_HISTORY`/`VEHICLE_VELOCITIES` globals + `update_velocity_history()`/
    `get_average_velocity()`. One instance per camera (or per lane, if a
    caller wants isolated per-lane histories); NOT shared as a module global,
    unlike the notebook, so multiple `CameraBridge` instances (multi-camera
    support, task 6) never cross-contaminate each other's vehicle tracks.
    """

    def __init__(self, fps: float = 30.0, history_len: int = 10,
                 calibrator: Optional[PixelToMetreCalibrator] = None):
        self.fps = float(fps)
        if not math.isfinite(self.fps) or self.fps <= 0:
            raise ValueError("fps must be finite and positive")
        self.history_len = history_len
        self.calibrator = calibrator or PixelToMetreCalibrator()
        self._track_history: Dict[int, Deque[Tuple[float, float, float]]] = defaultdict(
            lambda: deque(maxlen=history_len))
        self._velocities: Dict[int, Deque[Dict]] = defaultdict(lambda: deque(maxlen=history_len))
        self._metric_velocity: Dict[int, Deque[float]] = defaultdict(lambda: deque(maxlen=history_len))
        self._metric_results: Dict[int, Tuple[float, float]] = {}

    def update(self, track_id: int, x: float, y: float, frame_num: int,
               timestamp_s: Optional[float] = None) -> Tuple[float, float]:
        """Feed one detection for `track_id` at pixel position (x, y) on
        `frame_num`. Returns (velocity_px_per_s, acceleration_px_per_s2) for
        THIS update -- 0.0 for either until enough history exists (matches
        the notebook's behavior on a track's first/second observation)."""
        history = self._track_history[track_id]
        now_s = float(timestamp_s) if timestamp_s is not None else float(frame_num) / self.fps
        velocity = 0.0
        acceleration = 0.0
        velocity_mps = 0.0
        acceleration_mps2 = 0.0

        if history:
            prev_time_s, prev_x, prev_y = history[-1]
            dt = now_s - prev_time_s
            if dt <= 0:
                raise ValueError("source timestamps must increase strictly for each track")
            velocity = calculate_velocity((prev_x, prev_y), (x, y), dt)
            if self.calibrator.homography is not None:
                prev_ground = self.calibrator.pixel_point_to_metres(prev_x, prev_y)
                curr_ground = self.calibrator.pixel_point_to_metres(x, y)
                velocity_mps = calculate_velocity(prev_ground, curr_ground, dt)
            else:
                velocity_mps = self.calibrator.px_to_m(velocity)
            vel_hist = self._velocities[track_id]
            if vel_hist and dt > 0:
                prev_velocity = vel_hist[-1]["velocity"]
                acceleration = (velocity - prev_velocity) / dt
            metric_hist = self._metric_velocity[track_id]
            if metric_hist:
                acceleration_mps2 = (velocity_mps - metric_hist[-1]) / dt
            vel_hist.append({"frame": frame_num, "time_s": now_s, "velocity": velocity})
            metric_hist.append(velocity_mps)
        history.append((now_s, x, y))
        self._metric_results[track_id] = (velocity_mps, acceleration_mps2)
        return velocity, acceleration

    def metric_result(self, track_id: int) -> Tuple[float, float]:
        """Return the latest (m/s, m/s^2), using pointwise homography when set."""
        return self._metric_results.get(track_id, (0.0, 0.0))

    def get_average_velocity(self, track_id: int, window: int = 5) -> float:
        """Ported from the notebook's `get_average_velocity()`: mean of the
        last `window` recorded velocities (smoothing, paper Sec 5.4)."""
        vel_hist = self._velocities.get(track_id)
        if not vel_hist:
            return 0.0
        recent = [v["velocity"] for v in list(vel_hist)[-window:]]
        return float(np.mean(recent)) if recent else 0.0

    def velocity_mps(self, track_id: int, x: float, y: float, frame_num: int) -> Tuple[float, float]:
        """Same as `update()`, but converts the result through the attached
        calibrator to real m/s and m/s^2 -- the paper Sec 5.3 homography
        requirement's actual consumer."""
        self.update(track_id, x, y, frame_num)
        return self.metric_result(track_id)

    def normalized_acceleration(self, acceleration_mps2: float) -> float:
        """Maps a real m/s^2 acceleration to LaneState's documented [0,1]
        convention: 0.5=zero, 0=max comfortable decel, 1=max comfortable
        accel -- (a + max_decel) / (max_accel + max_decel), clipped."""
        return normalize_acceleration(acceleration_mps2)

    def forget(self, track_id: int) -> None:
        """Drop history for a track that has left the scene (called by
        tracker.py's stale-track eviction, mirroring the notebooks'
        `if frame_num - vehicle_info['last_seen'] < 10: ... else: del`
        pattern)."""
        self._track_history.pop(track_id, None)
        self._velocities.pop(track_id, None)
        self._metric_velocity.pop(track_id, None)
        self._metric_results.pop(track_id, None)

    def reset(self) -> None:
        self._track_history.clear()
        self._velocities.clear()
        self._metric_velocity.clear()
        self._metric_results.clear()
