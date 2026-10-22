"""
Module 6 -- lane centerline detection & vehicle-to-lane assignment, ported
from `folder specific.ipynb` (the "bug-free iteration approach" the OLD
`camera_bridge.py` stub's own comment already referenced but never actually
used). `mpmc new.ipynb` has the same algorithm but contains real Python
syntax errors (`&&` instead of `and`, a missing `:`) -- it does not parse,
so `folder specific.ipynb`'s cells (which are syntactically valid and
functionally identical) are the ported source of truth here, per the task's
"port, don't rewrite" instruction applied to the one working copy of this
logic.

Paper Sec 5.3: "Lane detection: scatter analysis -> stepwise approximation
-> polynomial/spline fitting for curved roads -> vehicle-to-lane assignment
by bbox containment." Mapped onto this module:
- scatter analysis    -> `LaneCenterlineDetector.detect_lane_boxes()` +
                          `is_straight_lane()`/`calculate_curvature()`
- stepwise approx.     -> `fit_curved_centerline_stepwise()`'s per-strip
                          center-of-mass binning
- polynomial/spline    -> `fit_straight_centerline()` (RANSAC/linregress)
                          and `fit_curved_centerline_stepwise()`'s
                          `scipy.interpolate.splprep`/`splev` B-spline fit
- vehicle-to-lane by   -> `VehicleLaneAssigner.assign_vehicle_to_lane()`
  bbox containment        (tangent/normal projection + boundary distance)

The ONE deliberate refactor over the notebook (functional behavior
unchanged): the notebook used a module-level global `lane_model = YOLO(...)`
loaded at import time from a hard-coded "E:/datasets/..." path.
`LaneCenterlineDetector` now takes an injected model (or a path) in its
constructor -- required so this module has no import-time hard dependency on
a specific absolute path (the exact "E:/ Windows path" problem
`MODULAR_PLAN.md` calls out for `camera_bridge.py`), and so tests can pass a
mock/stub model without touching disk.
"""
from typing import List, Optional, Tuple

import numpy as np

try:
    import cv2
    _CV2_AVAILABLE = True
except ImportError:  # pragma: no cover
    _CV2_AVAILABLE = False

try:
    from scipy import stats
    from scipy.interpolate import splprep, splev
    _SCIPY_AVAILABLE = True
except ImportError:  # pragma: no cover
    _SCIPY_AVAILABLE = False


class LaneCenterlineDetector:
    """Ported from `folder specific.ipynb`'s `LaneCenterlineDetector`.

    Detects lane-marking point clusters via a lane-segmentation YOLO model,
    classifies the lane as straight or curved, and fits a centerline (straight
    line via RANSAC/linregress, or curved via stepwise strip-binning +
    B-spline) plus left/right boundary point sets.
    """

    def __init__(self, model=None, slope_threshold: float = 0.1,
                 min_points_for_line: int = 5, curvature_threshold: float = 0.01,
                 step_size: int = 20, confidence_threshold: float = 0.5):
        self.model = model
        self.slope_threshold = slope_threshold
        self.min_points = min_points_for_line
        self.curvature_threshold = curvature_threshold
        self.step_size = step_size
        self.confidence_threshold = confidence_threshold

    # -- detection --------------------------------------------------------
    def detect_lane_boxes(self, image) -> np.ndarray:
        """`image`: a path (str) OR an already-loaded BGR ndarray (the
        notebook only accepted a path; ndarray support is added so
        `camera_bridge.py` can feed live frames without a disk round-trip).
        Returns an (N, 2) array of lane-marking box centers."""
        if self.model is None:
            return np.empty((0, 2))
        results = self.model(image, verbose=False)
        lane_points = []
        if results and results[0].boxes is not None:
            boxes = results[0].boxes.xyxy.cpu().numpy()
            confs = results[0].boxes.conf.cpu().numpy()
            for box, conf in zip(boxes, confs):
                if conf > self.confidence_threshold:
                    x1, y1, x2, y2 = box
                    cx = (x1 + x2) / 2
                    cy = (y1 + y2) / 2
                    lane_points.append((cx, cy))
        return np.array(lane_points)

    # -- shape analysis -----------------------------------------------------
    def is_straight_lane(self, points: np.ndarray) -> bool:
        if len(points) < self.min_points:
            return False
        slopes = []
        for i in range(1, len(points)):
            x1, y1 = points[i - 1]
            x2, y2 = points[i]
            if abs(x2 - x1) > 1e-5:
                slopes.append((y2 - y1) / (x2 - x1))
        if len(slopes) == 0:
            return True
        return float(np.std(slopes)) < self.slope_threshold

    def calculate_curvature(self, points: np.ndarray) -> float:
        if len(points) < 3:
            return 0.0
        x, y = points[:, 0], points[:, 1]
        try:
            sorted_idx = np.argsort(y)
            x_sorted, y_sorted = x[sorted_idx], y[sorted_idx]
            coeffs = np.polyfit(y_sorted, x_sorted, 2)
            a, _, _ = coeffs
            return float(abs(2 * a))
        except Exception:
            return 0.0

    # -- centerline fitting ---------------------------------------------
    def fit_straight_centerline(self, points: np.ndarray) -> Optional[Tuple[np.ndarray, Tuple[float, float]]]:
        if not _SCIPY_AVAILABLE:
            return None
        if len(points) < self.min_points:
            x, y = points[:, 0], points[:, 1]
            if len(np.unique(x)) < 2 and len(np.unique(y)) < 2:
                return None
            if len(np.unique(x)) >= 2:
                m, b, _, _, _ = stats.linregress(x, y)
            else:
                m = float("inf")
                b = float(np.mean(x))
            y_min, y_max = np.min(y), np.max(y)
            y_line = np.linspace(y_min, y_max, 50)
            if m != float("inf"):
                x_line = (y_line - b) / m if m != 0 else np.full_like(y_line, b)
            else:
                x_line = np.full_like(y_line, b)
            centerline = np.column_stack((x_line, y_line))
            return centerline, (m, b)

        try:
            from sklearn.linear_model import RANSACRegressor
            x = points[:, 0].reshape(-1, 1)
            y = points[:, 1]
            ransac = RANSACRegressor(random_state=42)
            ransac.fit(x, y)
            m = float(ransac.estimator_.coef_[0])
            b = float(ransac.estimator_.intercept_)
            y_min, y_max = np.min(y), np.max(y)
            y_line = np.linspace(y_min, y_max, 50)
            x_line = (y_line - b) / m if m != 0 else np.full_like(y_line, b)
            centerline = np.column_stack((x_line, y_line))
            return centerline, (m, b)
        except Exception:
            x, y = points[:, 0], points[:, 1]
            m, b, _, _, _ = stats.linregress(x, y)
            y_min, y_max = np.min(y), np.max(y)
            y_line = np.linspace(y_min, y_max, 50)
            x_line = (y_line - b) / m if m != 0 else np.full_like(y_line, b)
            centerline = np.column_stack((x_line, y_line))
            return centerline, (m, b)

    def fit_curved_centerline_stepwise(self, points: np.ndarray, image_shape=None):
        sorted_idx = np.argsort(points[:, 1])
        sorted_points = points[sorted_idx]

        if image_shape is not None:
            strip_height = self.step_size
            num_strips = int(image_shape[0] / strip_height) + 1
            y_min = float(np.min(points[:, 1]))
        else:
            y_min, y_max = float(np.min(points[:, 1])), float(np.max(points[:, 1]))
            num_strips = max(3, int((y_max - y_min) / self.step_size) + 1)
            strip_height = (y_max - y_min) / num_strips

        strip_centers = []
        for i in range(num_strips):
            strip_y_min = y_min + i * strip_height
            strip_y_max = strip_y_min + strip_height
            mask = (sorted_points[:, 1] >= strip_y_min) & (sorted_points[:, 1] < strip_y_max)
            strip_points = sorted_points[mask]
            if len(strip_points) > 0:
                strip_centers.append((float(np.mean(strip_points[:, 0])), float(np.mean(strip_points[:, 1]))))

        if len(strip_centers) < 2:
            return None
        strip_centers = np.array(strip_centers)

        if not _SCIPY_AVAILABLE:
            return None
        try:
            strip_centers = strip_centers[np.argsort(strip_centers[:, 1])]
            tck, _ = splprep([strip_centers[:, 0], strip_centers[:, 1]], s=0,
                              k=min(3, len(strip_centers) - 1))
            u_new = np.linspace(0, 1, 100)
            x_new, y_new = splev(u_new, tck)
            centerline = np.column_stack((x_new, y_new))
            return centerline, tck
        except Exception:
            x, y = strip_centers[:, 0], strip_centers[:, 1]
            degree = min(3, len(strip_centers) - 1)
            coeffs = np.polyfit(y, x, degree)
            y_new = np.linspace(np.min(y), np.max(y), 100)
            x_new = np.polyval(coeffs, y_new)
            centerline = np.column_stack((x_new, y_new))
            return centerline, coeffs

    def find_lane_boundaries(self, lane_points: np.ndarray, centerline: Optional[np.ndarray]):
        if centerline is None or len(lane_points) == 0:
            return None, None
        left_boundary, right_boundary = [], []
        for i in range(len(centerline) - 1):
            p1, p2 = centerline[i], centerline[i + 1]
            tangent = p2 - p1
            tangent_norm = tangent / (np.linalg.norm(tangent) + 1e-6)
            normal = np.array([-tangent_norm[1], tangent_norm[0]])
            for point in lane_points:
                v = point - p1
                proj = np.dot(v, normal)
                if abs(proj) < 100:
                    (left_boundary if proj > 0 else right_boundary).append(point)
        return np.array(left_boundary), np.array(right_boundary)

    def detect_centerline(self, image, visualize: bool = False, image_shape=None) -> Optional[dict]:
        """`image`: path (str) or ndarray. `image_shape` must be supplied
        when `image` is an ndarray already loaded elsewhere (avoids a second
        `cv2.imread`); inferred via `cv2.imread` when `image` is a path."""
        if isinstance(image, str):
            if not _CV2_AVAILABLE:
                return None
            loaded = cv2.imread(image)
            if loaded is None:
                return None
            image_shape = loaded.shape
        lane_points = self.detect_lane_boxes(image)
        if len(lane_points) < 3:
            return None

        is_straight = self.is_straight_lane(lane_points)
        curvature = self.calculate_curvature(lane_points)

        if is_straight or curvature < self.curvature_threshold:
            result = self.fit_straight_centerline(lane_points)
            lane_type = "straight"
        else:
            result = self.fit_curved_centerline_stepwise(lane_points, image_shape)
            lane_type = "curved"
        if result is None:
            return None
        centerline, params = result
        left_boundary, right_boundary = self.find_lane_boundaries(lane_points, centerline)

        return {
            "lane_points": lane_points,
            "centerline": centerline,
            "lane_type": lane_type,
            "left_boundary": left_boundary,
            "right_boundary": right_boundary,
            "parameters": params,
            "image_shape": image_shape,
        }


class VehicleLaneAssigner:
    """Ported from `folder specific.ipynb`'s `VehicleLaneAssigner`: assigns a
    vehicle bbox to lane 0 (left) or lane 1 (right) of a SINGLE detected lane
    centerline, using tangent/normal projection with a boundary-distance
    override when the vehicle sits closer than `lane_buffer` px to a known
    left/right boundary point set."""

    def __init__(self, lane_buffer: float = 15):
        self.lane_buffer = lane_buffer

    def assign_vehicle_to_lane(self, vehicle_bbox, lane_info: Optional[dict]) -> int:
        if lane_info is None or "centerline" not in lane_info or lane_info["centerline"] is None:
            return -1

        x1, y1, x2, y2 = vehicle_bbox
        vehicle_point = np.array([(x1 + x2) / 2.0, (y1 + y2) / 2.0])

        centerline = lane_info["centerline"]
        distances = np.linalg.norm(centerline - vehicle_point, axis=1)
        closest_idx = int(np.argmin(distances))
        closest_point = centerline[closest_idx]

        if 0 < closest_idx < len(centerline) - 1:
            tangent = centerline[closest_idx + 1] - centerline[closest_idx - 1]
        elif closest_idx == 0:
            tangent = centerline[1] - centerline[0]
        else:
            tangent = centerline[-1] - centerline[-2]

        tangent_norm = tangent / (np.linalg.norm(tangent) + 1e-6)
        normal = np.array([-tangent_norm[1], tangent_norm[0]])
        signed_distance = np.dot(vehicle_point - closest_point, normal)

        left_b = lane_info.get("left_boundary")
        right_b = lane_info.get("right_boundary")
        if left_b is not None and right_b is not None:
            avg_left_dist = float(np.min(np.linalg.norm(left_b - vehicle_point, axis=1))) if len(left_b) > 0 else float("inf")
            avg_right_dist = float(np.min(np.linalg.norm(right_b - vehicle_point, axis=1))) if len(right_b) > 0 else float("inf")
            if avg_left_dist < self.lane_buffer:
                return 0
            if avg_right_dist < self.lane_buffer:
                return 1
            return 0 if signed_distance > 0 else 1
        return 0 if signed_distance > 0 else 1


class MultiLaneDetector:
    """Ported from `folder specific.ipynb`'s `MultiLaneDetector`: clusters
    lane-marking points into separate lanes via DBSCAN, then fits an
    independent centerline per cluster -- the multi-lane-per-approach case
    (paper Sec 5.3: "2-3 lanes per approach")."""

    def __init__(self, cluster_threshold: float = 100):
        self.cluster_threshold = cluster_threshold

    def cluster_lane_points(self, lane_points: np.ndarray) -> List[np.ndarray]:
        from sklearn.cluster import DBSCAN

        if len(lane_points) < 10:
            return [lane_points]
        clustering = DBSCAN(eps=self.cluster_threshold, min_samples=3)
        labels = clustering.fit_predict(lane_points)
        clusters = [lane_points[labels == label] for label in np.unique(labels) if label != -1]
        return clusters if clusters else [lane_points]

    def detect_multiple_lanes(self, image, detector: Optional[LaneCenterlineDetector] = None) -> List[dict]:
        detector = detector or LaneCenterlineDetector()
        lane_points = detector.detect_lane_boxes(image)
        if len(lane_points) < 5:
            return []

        lanes_info = []
        for i, cluster in enumerate(self.cluster_lane_points(lane_points)):
            if len(cluster) < 3:
                continue
            is_straight = detector.is_straight_lane(cluster)
            result = detector.fit_straight_centerline(cluster) if is_straight \
                else detector.fit_curved_centerline_stepwise(cluster)
            if result:
                centerline, _params = result
                lanes_info.append({
                    "lane_id": i,
                    "lane_points": cluster,
                    "centerline": centerline,
                    "lane_type": "straight" if is_straight else "curved",
                    "num_points": len(cluster),
                })
        return lanes_info
