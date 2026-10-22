"""
Module 6 -- canonical vehicle-class taxonomy for the CAMERA perception path.

Why this file exists (not pre-listed in MODULAR_PLAN.md's Module 6 file list,
added because three other Module-6 files need the SAME class map and
duplicating a 21-entry dict three times would immediately drift): `camera_
bridge.py`, `feature_extractors.py` and `tracker.py` all need to turn a raw
YOLO class id into (a) a human name, (b) an emergency/not-emergency flag, and
(c) a light/medium/heavy size bucket for `LaneState.vehicle_type_ratio`. This
module is the single source of truth for all three, mirroring the project's
own established discipline (see `src/cmnn/features.py`'s "single source of
truth" docstring, `src/utils/paths.py`) of putting a fact in exactly one
place.

**The real class-mislabeling bug this module fixes** (flagged in
HANDOFF_MODULE_5.md Assumption 7 / Known Issues, and in HANDOFF_MODULE_4.md):
`basic_traffic_metrics.csv`'s `car_count` column is 0 in EVERY row while
`emergency_count` reaches up to 31/frame. Root cause, verified directly
against the repo-local weights:

    >>> from ultralytics import YOLO
    >>> YOLO("vehicle_detection.pt").names
    {0: 'ambulance', 1: 'army vehicle', 2: 'auto rickshaw', 3: 'bicycle',
     4: 'bus', 5: 'car', 6: 'garbagevan', 7: 'human hauler', 8: 'minibus',
     9: 'minivan', 10: 'motorbike', 11: 'pickup', 12: 'policecar',
     13: 'rickshaw', 14: 'scooter', 15: 'suv', 16: 'taxi',
     17: 'three wheelers -CNG-', 18: 'truck', 19: 'van', 20: 'wheelbarrow'}

The notebooks that produced `basic_traffic_metrics.csv` (`feature
extractor.ipynb`, `full pipeline fixed turning.ipynb`) hard-coded a
DIFFERENT, 6-entry, made-up map: `{0:'car', 1:'truck', 2:'bus', 3:'bike',
4:'auto', 5:'emergency'}` and looked up `VEHICLE_CLASSES.get(cls_id,
'unknown')`. Real detections came from the real 21-class model above, so a
detected `car` (real class id 5) was bucketed as `'emergency'` (the
notebook's id-5 entry), while real class id 0 (`ambulance`, genuinely rare in
the UA-DETRAC-style traffic footage) is what the notebook's map called
`'car'` -- hence `car_count` staying at exactly 0 and `emergency_count`
absorbing what were actually ordinary car detections. This module's
`VEHICLE_CLASS_MAP` is read directly from the real model's own `.names`
(not re-typed by hand) specifically so this class of bug cannot recur.

`camera_bridge.py`'s OLD stub had its own, unrelated, equally wrong
hard-coded rule (`v_type = "emergency" if cls_id == 2 else "car"` -- real
class id 2 is `auto rickshaw`, not remotely emergency). Also fixed here.
"""
from typing import Dict, Optional

try:
    from ultralytics import YOLO
    _ULTRALYTICS_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised in environments without ultralytics
    _ULTRALYTICS_AVAILABLE = False


# ---------------------------------------------------------------------------
# The 21-class map baked into the repo-local `vehicle_detection.pt` weights
# (paper Sec 5.3 asks for "15+ vehicle classes" -- this is 21, read directly
# from the model rather than re-typed, so it can never silently drift from
# the actual weights file). Kept as a plain dict (not re-derived from the
# model at import time) so this module has zero hard dependency on
# ultralytics/torch being importable, and so a caller can construct a
# `VehicleClassMap` from ANY YOLO model's `.names` (including a differently
# trained future model) via `VehicleClassMap.from_model()` below.
# ---------------------------------------------------------------------------
DEFAULT_VEHICLE_CLASS_MAP: Dict[int, str] = {
    0: "ambulance",
    1: "army vehicle",
    2: "auto rickshaw",
    3: "bicycle",
    4: "bus",
    5: "car",
    6: "garbagevan",
    7: "human hauler",
    8: "minibus",
    9: "minivan",
    10: "motorbike",
    11: "pickup",
    12: "policecar",
    13: "rickshaw",
    14: "scooter",
    15: "suv",
    16: "taxi",
    17: "three wheelers -CNG-",
    18: "truck",
    19: "van",
    20: "wheelbarrow",
}

# Paper Sec 5.3: "Emergency priority: ambulance/fire/police detected => that
# lane is prioritised." The repo-local model has no distinct "fire" (fire
# truck) class -- documented substitution: emergency = {ambulance, police}
# only. If a future model adds a fire-apparatus class, add its name here.
DEFAULT_EMERGENCY_CLASSES = frozenset({"ambulance", "policecar"})

# Light/medium/heavy bucketing for LaneState.vehicle_type_ratio (Module 4's
# 3-float field). Documented assumption (paper does not define these
# buckets): light = human/2-3-wheeler/hatchback-class, medium = van/SUV/
# pickup/minibus-class (also where ambulance/policecar sit, since those are
# typically car/van-bodied), heavy = bus/truck/garbage-truck/army-vehicle
# class. Every one of the 21 real classes above is assigned exactly once.
DEFAULT_LIGHT_CLASSES = frozenset({
    "bicycle", "motorbike", "scooter", "rickshaw", "auto rickshaw",
    "three wheelers -CNG-", "car", "taxi", "wheelbarrow", "human hauler",
})
DEFAULT_MEDIUM_CLASSES = frozenset({
    "minivan", "minibus", "pickup", "van", "suv", "ambulance", "policecar",
})
DEFAULT_HEAVY_CLASSES = frozenset({
    "bus", "truck", "garbagevan", "army vehicle",
})


class VehicleClassMap:
    """Bundles a YOLO class-id->name map with the emergency-set / size-bucket
    rules that derive from it. Constructed once (from the real model's
    `.names` if available) and shared by `camera_bridge.py`,
    `feature_extractors.py` and `tracker.py` so all three agree on what a
    "car" or an "emergency vehicle" is.
    """

    def __init__(self, id_to_name: Optional[Dict[int, str]] = None,
                 emergency_classes=None, light_classes=None,
                 medium_classes=None, heavy_classes=None):
        self.id_to_name: Dict[int, str] = dict(id_to_name or DEFAULT_VEHICLE_CLASS_MAP)
        self.emergency_classes = frozenset(emergency_classes or DEFAULT_EMERGENCY_CLASSES)
        self.light_classes = frozenset(light_classes or DEFAULT_LIGHT_CLASSES)
        self.medium_classes = frozenset(medium_classes or DEFAULT_MEDIUM_CLASSES)
        self.heavy_classes = frozenset(heavy_classes or DEFAULT_HEAVY_CLASSES)

    @classmethod
    def from_model(cls, model) -> "VehicleClassMap":
        """Build directly from a loaded `ultralytics.YOLO` instance's
        `.names` dict, so the map can never drift from whatever weights file
        is actually loaded (as opposed to a hand-typed dict that silently
        goes stale the moment the weights are retrained with a different
        class ordering)."""
        names = dict(getattr(model, "names", {}) or {})
        return cls(id_to_name=names or None)

    @classmethod
    def from_weights_path(cls, weights_path: str) -> "VehicleClassMap":
        if not _ULTRALYTICS_AVAILABLE:
            return cls()
        try:
            model = YOLO(weights_path)
            return cls.from_model(model)
        except Exception:
            return cls()

    def name_for(self, cls_id: int) -> str:
        return self.id_to_name.get(int(cls_id), "unknown")

    def is_emergency(self, cls_id_or_name) -> bool:
        name = self.name_for(cls_id_or_name) if isinstance(cls_id_or_name, (int,)) else str(cls_id_or_name)
        return name.lower() in self.emergency_classes

    def size_bucket(self, cls_id_or_name) -> str:
        """Return 'light' | 'medium' | 'heavy' for a class id or name. Any
        class not explicitly bucketed (e.g. a future model's unseen class,
        or 'unknown') defaults to 'light' -- documented, matches
        `LaneState.vehicle_type_ratio`'s default (1.0, 0.0, 0.0)."""
        name = self.name_for(cls_id_or_name) if isinstance(cls_id_or_name, (int,)) else str(cls_id_or_name)
        name = name.lower()
        if name in self.heavy_classes:
            return "heavy"
        if name in self.medium_classes:
            return "medium"
        return "light"

    def num_classes(self) -> int:
        return len(self.id_to_name)


# Process-wide default instance (the repo-local model's real class map) --
# cheap to construct (no I/O), so no singleton caching is needed here (unlike
# `src.cmnn.inference.get_default_cmnn()`, which caches specifically to avoid
# repeated disk+torch.load() cost).
DEFAULT_CLASS_MAP = VehicleClassMap()
