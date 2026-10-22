from dataclasses import dataclass
from typing import Optional, Tuple

@dataclass
class VehicleRecord:
    vehicle_id: str
    lane_id: str
    road_id: str
    vehicle_type: str       # car, truck, bus, emergency (see
                             # src.perception.vehicle_classes for the real
                             # 21-class taxonomy the camera path now uses)
    speed: float            # m/s
    position: float         # lane position (0..1)
    waiting_time: float     # seconds
    emergency_status: bool

    # ---- Module 6 addition --------------------------------------------
    # Real cross-frame acceleration (m/s^2), populated by camera_bridge.py
    # via kinematics.VelocityAccelerationTracker. Defaults to 0.0 (neutral)
    # so every pre-Module-6 positional-arg call site (e.g.
    # tests/test_validation.py's 8-positional-arg VehicleRecord(...) calls)
    # keeps working unchanged -- appended as the LAST field specifically so
    # it never shifts any existing positional argument's meaning.
    acceleration: float = 0.0
    # ---- Violation-detection additions -----------------------------------
    # Pixel bbox (x1, y1, x2, y2) in the source frame, populated by
    # camera_bridge.py. Optional/default None for the same backward-
    # compatibility reason as `acceleration` above. Needed by
    # src.violations.plate_matcher.PlateMatcher to spatially match a tracked
    # vehicle against an independently-produced ANPR plate-read event.
    bbox: Optional[Tuple[float, float, float, float]] = None

    # YOLO detection confidence for THIS vehicle in THIS frame (not the
    # per-frame mean CameraBridge.mean_detection_confidence() already
    # exposes). Used by src.violations.violation_detector to gate flags
    # against low-confidence, jittery detections. Defaults to 1.0 (neutral,
    # "trust it") for any caller that doesn't set it.
    confidence: float = 1.0

    # Live per-frame trajectory classification from tracker.py's
    # classify_vehicle_trajectory(): 0=straight, 1=right, 2=left, None=not
    # yet classified (too few position samples). Used by
    # src.violations.violation_detector's illegal-turn rule.
    turn_code: Optional[int] = None

    # Explicit semantics assigned from intersection.yaml, not inferred from
    # image-space lane ids.  Appended for positional-call compatibility.
    is_incoming: bool = True
    # Centre in the frame supplied to CameraBridge.  This makes direction
    # validation possible for cameras whose incoming corridor is not aligned
    # with image Y (for example the WIBAM intersection cameras).
    image_x: Optional[float] = None
    image_y: Optional[float] = None
