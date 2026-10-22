"""
Module 5 -- canonical CMNN feature schema.

THE SINGLE SOURCE OF TRUTH for "what goes into the CMNN". Both the CSV-based
training pipeline (`dataset.py`) and live inference from a `TrafficState`
(`inference.py`, and the `use_cmnn` env integration in
`src/sumo_env/*.py`) build their input vector by calling into this module, so
the trained network's input contract can never silently diverge between
train-time and inference-time -- exactly the same discipline Module 4 applied
to `TrafficStateMetadata` for the main 115-dim observation.

--------------------------------------------------------------------------
Paper Sec 5.6 names 18 input features. Several of those are inherently
multi-valued once actually represented as a fixed-length numeric vector
(vehicle_type_ratio = 3 floats, weather_condition = 4-way one-hot,
time_of_day/day_of_week = cyclical sin/cos pairs -- Module 4 made exactly
this same decision for the same features in the main 115-dim state vector,
see HANDOFF_MODULE_4.md Assumption 2/6). Expanding all 18 named features to
their real scalar width gives **25 scalar input dimensions**. This is
documented loudly here (not hidden as a surprise in network.py) because it's
the #1 fact anyone re-deriving CMNN_INPUT_DIM needs.
--------------------------------------------------------------------------

Mapping from the paper's 18 names to these 25 scalar columns (see also
HANDOFF_MODULE_4.md Sec 19's mapping table, which this module implements):

| # | scalar column(s)                                  | paper name                    |
|---|-----------------------------------------------------|--------------------------------|
| 1 | traffic_density_per_lane                             | traffic_density_per_lane      |
| 2 | vehicle_count_per_lane                               | vehicle_count_per_lane        |
| 3 | average_speed                                        | average_speed                 |
| 4 | queue_length                                         | queue_length                  |
| 5,6 | time_of_day_sin, time_of_day_cos                   | time_of_day                   |
| 7,8 | day_of_week_sin, day_of_week_cos                   | day_of_week                   |
| 9-12 | weather_clear, weather_rain, weather_fog, weather_storm | weather_condition        |
| 13 | weather_impact_factor                                | weather_impact_factor         |
| 14 | waiting_time_avg                                     | waiting_time_avg              |
| 15 | flow_rate                                            | flow_rate                     |
| 16-18 | vehicle_type_light, vehicle_type_medium, vehicle_type_heavy | vehicle_type_ratio     |
| 19 | road_occupancy_rate                                  | road_occupancy_rate           |
| 20 | historical_congestion_factor                         | historical_congestion_factor  |
| 21 | incident_flag                                        | incident_flag                 |
| 22 | signal_phase                                         | signal_phase                  |
| 23 | time_since_last_green                                | time_since_last_green         |
| 24 | lane_connectivity_score                              | lane_connectivity_score       |
| 25 | camera_confidence_mean                               | camera_confidence_mean        |
"""
from dataclasses import dataclass
from typing import List, Optional
import numpy as np

CMNN_FEATURE_NAMES: List[str] = [
    "traffic_density_per_lane",
    "vehicle_count_per_lane",
    "average_speed",
    "queue_length",
    "time_of_day_sin",
    "time_of_day_cos",
    "day_of_week_sin",
    "day_of_week_cos",
    "weather_clear",
    "weather_rain",
    "weather_fog",
    "weather_storm",
    "weather_impact_factor",
    "waiting_time_avg",
    "flow_rate",
    "vehicle_type_light",
    "vehicle_type_medium",
    "vehicle_type_heavy",
    "road_occupancy_rate",
    "historical_congestion_factor",
    "incident_flag",
    "signal_phase",
    "time_since_last_green",
    "lane_connectivity_score",
    "camera_confidence_mean",
]

CMNN_INPUT_DIM = len(CMNN_FEATURE_NAMES)  # 25

_WEATHER_CONDITIONS = ["clear", "rain", "fog", "storm"]

# Documented calibration constant (paper does not specify lane capacity):
# used to turn a live [0,1] `vehicle_density` fraction back into an
# approximate raw per-lane vehicle count, so the live feature is expressed in
# roughly the same units as the CSV-derived `vehicle_count_per_lane` training
# feature (see dataset.py's own ASSUMED_LANE_CAPACITY for the training side
# of this same assumption).
ASSUMED_LANE_CAPACITY = 20.0


def weather_condition_onehot(condition: str) -> List[float]:
    vec = [0.0, 0.0, 0.0, 0.0]
    try:
        vec[_WEATHER_CONDITIONS.index(condition)] = 1.0
    except ValueError:
        vec[0] = 1.0
    return vec


def build_features_from_live_state(
    *,
    vehicle_density: float,
    queue_length: float,
    avg_speed: float,
    avg_waiting_time: float,
    lane_occupancy: float,
    vehicle_arrival_rate: float,
    vehicle_type_light: float,
    vehicle_type_medium: float,
    vehicle_type_heavy: float,
    incident_flag: float,
    time_since_last_green: float,
    intersection_connectivity: float,
    camera_confidence_score: float,
    time_of_day_sin: float,
    time_of_day_cos: float,
    day_of_week_sin: float,
    day_of_week_cos: float,
    weather_condition: str,
    weather_impact_factor: float,
    historical_traffic_pattern: float,
    current_phase_idx: int,
    num_phases: int,
) -> np.ndarray:
    """Build one 25-scalar CMNN input row from a live `ApproachState` /
    `TrafficState` (SUMO / SUMO-free / camera path -- all three already
    produce these exact fields per Module 4).

    KNOWN, DOCUMENTED LIMITATION (see HANDOFF_MODULE_5.md "Assumptions"):
    the CMNN is trained on the notebook perception CSVs, whose raw units
    (pixel-space velocity, pixel queue-length, raw vehicle counts) differ
    from this repo's live [0,1]-normalized fields. `dataset.py` normalizes
    its CSV columns onto a comparable [0,1]-ish scale specifically so this
    live-state path and the CSV-training path are as unit-compatible as
    reasonably achievable without a real pixel-to-metre calibration (which
    does not exist yet -- Module 6's homography work is the fix). This is a
    best-effort alignment, not exact metric parity.
    """
    # `vehicle_count_per_lane` is not itself in the live observation (only
    # density is -- see HANDOFF_MODULE_4.md Sec 19's mapping table). Kept as
    # the density fraction directly (a count-per-capacity fraction), which is
    # exactly what dataset.py's CSV-side `vehicle_count_per_lane` is also
    # normalized to (raw count / ASSUMED_LANE_CAPACITY) -- see that module's
    # ASSUMED_LANE_CAPACITY docstring for the training-side half of this
    # documented alignment choice.
    vehicle_count_per_lane = float(np.clip(vehicle_density, 0.0, 1.0))

    row = [
        float(np.clip(vehicle_density, 0.0, 1.0)),           # traffic_density_per_lane
        vehicle_count_per_lane,                                # vehicle_count_per_lane
        float(np.clip(avg_speed, 0.0, 1.0)),                   # average_speed
        float(np.clip(queue_length, 0.0, 1.0)),                # queue_length
        float((time_of_day_sin + 1.0) / 2.0) if abs(time_of_day_sin) <= 1.0001 else float(np.clip(time_of_day_sin, 0, 1)),
        float((time_of_day_cos + 1.0) / 2.0) if abs(time_of_day_cos) <= 1.0001 else float(np.clip(time_of_day_cos, 0, 1)),
        float((day_of_week_sin + 1.0) / 2.0) if abs(day_of_week_sin) <= 1.0001 else float(np.clip(day_of_week_sin, 0, 1)),
        float((day_of_week_cos + 1.0) / 2.0) if abs(day_of_week_cos) <= 1.0001 else float(np.clip(day_of_week_cos, 0, 1)),
    ]
    row += weather_condition_onehot(weather_condition)
    row += [
        float(np.clip(weather_impact_factor, 0.0, 1.0)),       # weather_impact_factor
        float(np.clip(avg_waiting_time, 0.0, 1.0)),             # waiting_time_avg
        float(np.clip(vehicle_arrival_rate, 0.0, 1.0)),         # flow_rate
        float(np.clip(vehicle_type_light, 0.0, 1.0)),
        float(np.clip(vehicle_type_medium, 0.0, 1.0)),
        float(np.clip(vehicle_type_heavy, 0.0, 1.0)),
        float(np.clip(lane_occupancy, 0.0, 1.0)),                # road_occupancy_rate
        float(np.clip(historical_traffic_pattern, 0.0, 1.0)),    # historical_congestion_factor
        float(np.clip(incident_flag, 0.0, 1.0)),
        float(np.clip(current_phase_idx / max(1, num_phases - 1), 0.0, 1.0)),  # signal_phase
        float(np.clip(time_since_last_green, 0.0, 1.0)),
        float(np.clip(intersection_connectivity, 0.0, 1.0)),     # lane_connectivity_score
        float(np.clip(camera_confidence_score, 0.0, 1.0)),       # camera_confidence_mean
    ]
    assert len(row) == CMNN_INPUT_DIM, f"expected {CMNN_INPUT_DIM} features, built {len(row)}"
    return np.asarray(row, dtype=np.float32)


def analytical_fallback_score(density: float, speed_ratio: float, queue: float,
                               w_density: float = 0.4, w_speed: float = 0.35,
                               w_queue: float = 0.25) -> float:
    """Simple weighted-sum congestion heuristic -- SAME formula style as the
    weak label used to train the CMNN (dataset.py's `weak_congestion_label`),
    so the fallback and the trained model are directionally consistent.

    Used by `inference.py::CMNN.predict()` whenever `models/cmnn.pth` is
    missing, so no downstream caller ever hard-crashes for lack of a trained
    checkpoint.
    """
    d = float(np.clip(density, 0.0, 1.0))
    s = float(np.clip(speed_ratio, 0.0, 1.0))
    q = float(np.clip(queue, 0.0, 1.0))
    score = w_density * d + w_speed * (1.0 - s) + w_queue * q
    return float(np.clip(score, 0.0, 1.0))
