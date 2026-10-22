from dataclasses import dataclass, field
from typing import List, Dict, Optional, Tuple
import numpy as np

from src.state.weather import WeatherState
from src.state.temporal import TemporalContext
from src.state.historical import HistoricalContext
# Module 5: pure-python (no torch) analytical congestion formula, reused as
# the collapsed-vector's fallback whenever an ApproachState hasn't had its
# `cmnn_congestion_score` set by a live CMNN.predict_from_state() call (e.g.
# a caller that constructs TrafficState directly, or use_cmnn=True before
# models/cmnn.pth has ever been trained). See src/cmnn/features.py.
from src.cmnn.features import analytical_fallback_score


@dataclass
class LaneState:
    lane_id: str
    road_id: str
    vehicle_density: float      # vehicles/lane_capacity (normalized 0..1)
    queue_length: float         # number of queued vehicles (normalized 0..1)
    avg_speed: float            # current average speed / speed limit (normalized 0..1)
    avg_waiting_time: float     # wait time / max wait (normalized 0..1)
    lane_occupancy: float       # space occupied / total space (normalized 0..1)
    vehicle_arrival_rate: float # arrivals per min (normalized 0..1)
    emergency_present: bool     # True if present
    is_incoming: bool = True    # Paper Sec 5.1: binary incoming(1)/outgoing(0) lane flag.
                                 # Only incoming lanes should ever be fed into the state
                                 # vector -- outgoing lanes carry no control signal. This
                                 # flag lets state producers self-document that filtering
                                 # and lets to_vector() encode it explicitly.

    # ---- Module 4 additions (paper Sec 5.5 missing fields) ---------------
    # vehicle_type_ratio: (light_frac, medium_frac, heavy_frac), sums to 1.0.
    # "light"=car/motorcycle, "medium"=van/auto, "heavy"=bus/truck. Chosen as
    # 3 floats (not 1 scalar) so the mix is not lossy-compressed into a
    # single ordinal number -- a lane that's 50/50 light/heavy is very
    # different from one that's all-medium, and a scalar can't distinguish
    # them.
    vehicle_type_ratio: Tuple[float, float, float] = (1.0, 0.0, 0.0)
    # vehicle_acceleration_mean: normalized to [0,1], where 0.5 = zero mean
    # acceleration, 0 = maximum comfortable deceleration, 1 = maximum
    # acceleration. i.e. (a + max_decel) / (max_accel + max_decel).
    vehicle_acceleration_mean: float = 0.5
    # trajectory_pattern: the paper does not define this precisely. Adopted
    # interpretation: fraction of vehicles in this lane currently executing
    # a turning maneuver (vs. going straight) -- 0.0 = all straight-through,
    # 1.0 = all turning. This is a reasonable proxy available from both a
    # SUMO route/turn query and a camera-side lane-change/turn classifier
    # (Module 6 scope).
    trajectory_pattern: float = 0.0
    # past_signal_state: 1.0 if this lane's approach had a green phase on the
    # immediately preceding control decision, else 0.0.
    past_signal_state: float = 0.0
    # time_since_last_green: seconds since this approach last had a green
    # phase, normalized by a documented horizon (120s) and clipped to [0,1].
    time_since_last_green: float = 0.0
    # lane_priority_index: composite priority score in [0,1], documented
    # formula: 0.5*emergency_present + 0.3*queue_length + 0.2*time_since_last_green.
    lane_priority_index: float = 0.0
    # intersection_connectivity: static, derived from the adjacency matrix --
    # this lane's approach's row-sum in the 4-way adjacency matrix, normalized
    # by (n_approaches - 1) so a fully-connected approach reads 1.0.
    intersection_connectivity: float = 1.0
    # camera_confidence_score: 1.0 for SUMO/synthetic ground truth (no
    # detection uncertainty); real value in [0,1] from YOLO detection
    # confidence on the camera path (Module 6/StateExtractor).
    camera_confidence_score: float = 1.0
    # incident_flag: 1.0 if an incident (stall, crash, debris) is flagged on
    # this lane, else 0.0. Synthetic in SUMO (randomly injected), sensor/
    # camera-derived in deployment.
    incident_flag: float = 0.0
    # emergency_override_status: 1.0 if the edge-case governor (Module 8) has
    # currently overridden normal control to prioritize this lane, else 0.0.
    # Module 4 only wires the FIELD through; the governor itself is Module 8.
    emergency_override_status: float = 0.0

    def to_vector(self) -> List[float]:
        return [
            self.vehicle_density,
            self.queue_length,
            self.avg_speed,
            self.avg_waiting_time,
            self.lane_occupancy,
            self.vehicle_arrival_rate,
            1.0 if self.emergency_present else 0.0,
            1.0 if self.is_incoming else 0.0,
            self.vehicle_type_ratio[0], self.vehicle_type_ratio[1], self.vehicle_type_ratio[2],
            self.vehicle_acceleration_mean,
            self.trajectory_pattern,
            self.past_signal_state,
            self.time_since_last_green,
            self.lane_priority_index,
            self.intersection_connectivity,
            self.camera_confidence_score,
            self.incident_flag,
            self.emergency_override_status,
        ]


@dataclass
class ApproachState:
    """Aggregates LaneState across the incoming lanes of one approach.

    Module 4 extends this from 8 to 20 fields per approach: the original 8
    (vehicle_density..incoming_fraction) plus 12 aggregated versions of the
    new LaneState paper-Sec-5.5 fields (vehicle_type_ratio expands to 3
    floats, so 9 new scalar fields + 3 = 12).
    """
    approach_name: str
    vehicle_density: float = 0.0
    queue_length: float = 0.0
    avg_speed: float = 0.0
    avg_waiting_time: float = 0.0
    lane_occupancy: float = 0.0
    vehicle_arrival_rate: float = 0.0
    emergency_count: float = 0.0
    incoming_fraction: float = 1.0  # mean of the (binary) is_incoming flag across the
                                     # lanes that were aggregated -- 1.0 whenever the
                                     # aggregation is fed only incoming lanes, which is
                                     # the contract SumoIntersectionEnv now enforces.

    # ---- Module 4 additions (aggregated from LaneState, mean unless noted)
    vehicle_type_light: float = 1.0
    vehicle_type_medium: float = 0.0
    vehicle_type_heavy: float = 0.0
    vehicle_acceleration_mean: float = 0.5
    trajectory_pattern: float = 0.0
    past_signal_state: float = 0.0
    time_since_last_green: float = 0.0
    lane_priority_index: float = 0.0
    intersection_connectivity: float = 1.0
    camera_confidence_score: float = 1.0
    incident_flag: float = 0.0             # max() across lanes -- any incident matters
    emergency_override_status: float = 0.0 # max() across lanes

    # ---- Module 5 addition (paper Sec 5.7 use_cmnn collapsed observation) --
    # Populated by the env/StateExtractor via CMNN.predict_from_state() once
    # per step, per approach, when metadata.use_cmnn is True. Left as None
    # otherwise (or if the caller never wired a CMNN in) -- collapsed_vector()
    # below falls back to the analytical heuristic in that case, exactly the
    # same fallback CMNN.predict() itself uses when no trained model exists,
    # so this can never silently emit an unset/garbage value.
    cmnn_congestion_score: Optional[float] = None

    def collapsed_vector(self) -> List[float]:
        """Paper Sec 5.7 collapsed per-approach block: [C_i, special_vehicle_flag].
        (weather/time_of_day/historical_pattern/signal_phase are NOT
        per-approach -- they are shared, single global values appended once
        by TrafficState.to_vector(), not duplicated per approach. See
        TrafficStateMetadata's use_cmnn docstring.)
        """
        if self.cmnn_congestion_score is not None:
            c_i = float(np.clip(self.cmnn_congestion_score, 0.0, 1.0))
        else:
            c_i = analytical_fallback_score(self.vehicle_density, self.avg_speed, self.queue_length)
        special_vehicle_flag = 1.0 if self.emergency_count > 0 else 0.0
        return [c_i, special_vehicle_flag]

    @classmethod
    def from_lanes(cls, approach_name: str, lanes: List[LaneState]) -> "ApproachState":
        # Only incoming lanes should ever be aggregated into an approach state
        # (paper Sec 5.1 binary incoming/outgoing encoding is used here as a
        # *filter*, not just a passthrough field).
        incoming_lanes = [l for l in lanes if l.is_incoming]
        if not incoming_lanes:
            return cls(approach_name=approach_name, incoming_fraction=0.0)

        return cls(
            approach_name=approach_name,
            vehicle_density=float(np.mean([l.vehicle_density for l in incoming_lanes])),
            queue_length=float(np.sum([l.queue_length for l in incoming_lanes])), # Or max? Usually max queue or sum
            avg_speed=float(np.mean([l.avg_speed for l in incoming_lanes])),
            avg_waiting_time=float(np.max([l.avg_waiting_time for l in incoming_lanes])), # Max waiting time is better for approaches
            lane_occupancy=float(np.mean([l.lane_occupancy for l in incoming_lanes])),
            vehicle_arrival_rate=float(np.mean([l.vehicle_arrival_rate for l in incoming_lanes])),
            emergency_count=float(np.sum([1.0 if l.emergency_present else 0.0 for l in incoming_lanes])),
            incoming_fraction=1.0,
            vehicle_type_light=float(np.mean([l.vehicle_type_ratio[0] for l in incoming_lanes])),
            vehicle_type_medium=float(np.mean([l.vehicle_type_ratio[1] for l in incoming_lanes])),
            vehicle_type_heavy=float(np.mean([l.vehicle_type_ratio[2] for l in incoming_lanes])),
            vehicle_acceleration_mean=float(np.mean([l.vehicle_acceleration_mean for l in incoming_lanes])),
            trajectory_pattern=float(np.mean([l.trajectory_pattern for l in incoming_lanes])),
            past_signal_state=float(np.mean([l.past_signal_state for l in incoming_lanes])),
            time_since_last_green=float(np.mean([l.time_since_last_green for l in incoming_lanes])),
            lane_priority_index=float(np.mean([l.lane_priority_index for l in incoming_lanes])),
            intersection_connectivity=float(np.mean([l.intersection_connectivity for l in incoming_lanes])),
            camera_confidence_score=float(np.mean([l.camera_confidence_score for l in incoming_lanes])),
            incident_flag=float(np.max([l.incident_flag for l in incoming_lanes])),
            emergency_override_status=float(np.max([l.emergency_override_status for l in incoming_lanes])),
        )

    def to_vector(self) -> List[float]:
        return [
            self.vehicle_density,
            self.queue_length,
            self.avg_speed,
            self.avg_waiting_time,
            self.lane_occupancy,
            self.vehicle_arrival_rate,
            self.emergency_count,
            self.incoming_fraction,
            self.vehicle_type_light,
            self.vehicle_type_medium,
            self.vehicle_type_heavy,
            self.vehicle_acceleration_mean,
            self.trajectory_pattern,
            self.past_signal_state,
            self.time_since_last_green,
            self.lane_priority_index,
            self.intersection_connectivity,
            self.camera_confidence_score,
            self.incident_flag,
            self.emergency_override_status,
        ]


@dataclass
class TrafficStateMetadata:
    """
    **Module 4 observation-schema contract** (bumped from `"approach_v2"` to
    `"paper_v2"` -- "paper_v2" chosen over a bare "v2" to make the lineage
    explicit: this version is the point at which the observation schema
    directly tracks the paper's Sec 5.5 field list, not just an incremental
    engineering fix like `"approach_v2"` was).

    Module 4 changes from `"approach_v2"` (41-dim):
    - Each approach block grew from 8 to 20 fields (see ApproachState) --
      the paper Sec 5.5 fields not yet present after Module 3:
      vehicle_type_ratio (3), vehicle_acceleration_mean, trajectory_pattern,
      past_signal_state, time_since_last_green, lane_priority_index,
      intersection_connectivity, camera_confidence_score, incident_flag,
      emergency_override_status.
    - Three NEW top-level (not per-approach) blocks are appended AFTER the
      41-entry Module-3 prefix, per Module 3's handoff recommendation (append,
      don't interleave, so the prefix stays stable during any transition):
      WeatherState (10 dims, paper Sec 5.2.1), TemporalContext (6 dims),
      HistoricalContext (10 dims, paper Sec 5.9).

    **New total dimension = 115** for the default 4-approach / 8-phase /
    no-adjacency configuration:
      4 approaches * 20 fields           = 80
      + 8-dim phase one-hot              = 8
      + 1 remaining_phase_time           = 1
      + 10 WeatherState                  = 10
      + 6 TemporalContext                = 6
      + 10 HistoricalContext             = 10
      ------------------------------------------
      = 115

    This is a computed property (`dimension`), not a magic number -- it
    recalculates automatically from `approaches`, `features`, `num_phases`,
    `include_adjacency`, `include_weather`, `include_temporal`,
    `include_historical`.
    """
    # ---- Module 5 addition ------------------------------------------------
    # Paper Sec 5.7: "PPO consumes [C_i, special_vehicle_flag, weather,
    # time_of_day, historical_pattern, signal_phase] -- i.e. CMNN output
    # replaces most raw features." When True, each 20-field ApproachState
    # block collapses to 2 fields (ApproachState.collapsed_vector():
    # [C_i, special_vehicle_flag]), and the three full top-level
    # weather(10)/temporal(6)/historical(10) blocks are themselves replaced
    # by 4 compact global scalars (weather_impact_factor, time_of_day_sin,
    # time_of_day_cos, historical_traffic_pattern) -- signal_phase remains
    # the existing shared 8-dim phase one-hot (already global, not
    # per-approach, so it needs no change). `include_weather`/
    # `include_temporal`/`include_historical` are IGNORED while
    # `use_cmnn=True` (the collapsed context scalars supersede them) --
    # this is documented here, not a silent override.
    #
    # New dimension when use_cmnn=True (default 4 approaches / 8 phases):
    #   4 approaches * 2 fields   = 8
    #   + 8-dim phase one-hot     = 8
    #   + 1 remaining_phase_time  = 1
    #   + 4 collapsed context     = 4
    #   -------------------------------
    #   = 21   (vs. 115 when use_cmnn=False -- see `dimension` property,
    #            verify directly, never hand-derive).
    use_cmnn: bool = False

    version: str = "demo_4way_v1"
    features: List[str] = field(default_factory=lambda: [
        "vehicle_density", "queue_length", "avg_speed",
        "avg_waiting_time", "lane_occupancy", "vehicle_arrival_rate",
        "emergency_count", "incoming_fraction",
        "vehicle_type_light", "vehicle_type_medium", "vehicle_type_heavy",
        "vehicle_acceleration_mean", "trajectory_pattern", "past_signal_state",
        "time_since_last_green", "lane_priority_index",
        "intersection_connectivity", "camera_confidence_score",
        "incident_flag", "emergency_override_status",
    ])
    approaches: List[str] = field(default_factory=lambda: ["North", "East", "South", "West"])
    num_phases: int = 8
    include_adjacency: bool = True
    include_weather: bool = True
    include_temporal: bool = True
    include_historical: bool = True

    @property
    def dimension(self) -> int:
        """Computed, not a magic number -- see class docstring for the field order."""
        if self.use_cmnn:
            dim = len(self.approaches) * 2  # [C_i, special_vehicle_flag] per approach
            dim += self.num_phases          # one-hot current phase (shared, unchanged)
            dim += 1                        # remaining_phase_time
            dim += 4                        # collapsed global context (see use_cmnn docstring)
            return dim

        dim = len(self.approaches) * len(self.features)
        dim += self.num_phases  # one-hot current phase
        dim += 1                # remaining_phase_time
        if self.include_adjacency:
            n = len(self.approaches)
            dim += n * n
        if self.include_weather:
            dim += WeatherState.dimension()
        if self.include_temporal:
            dim += TemporalContext.dimension()
        if self.include_historical:
            dim += HistoricalContext.dimension()
        return dim

    def field_order(self) -> List[str]:
        """Human-readable, ordered list of every scalar field name in
        to_vector()'s output -- the single source of truth also serialized to
        configs/state_schema.json by scripts/export_state_schema.py."""
        if self.use_cmnn:
            names = []
            for approach in self.approaches:
                names.append(f"{approach}.cmnn_congestion_score")
                names.append(f"{approach}.special_vehicle_flag")
            for i in range(self.num_phases):
                names.append(f"phase_onehot.{i}")
            names.append("remaining_phase_time")
            names += ["context.weather_impact_factor", "context.time_of_day_sin",
                      "context.time_of_day_cos", "context.historical_traffic_pattern"]
            return names

        names = []
        for approach in self.approaches:
            for feat in self.features:
                names.append(f"{approach}.{feat}")
        for i in range(self.num_phases):
            names.append(f"phase_onehot.{i}")
        names.append("remaining_phase_time")
        if self.include_adjacency:
            n = len(self.approaches)
            for i in range(n):
                for j in range(n):
                    names.append(f"adjacency.{i}.{j}")
        if self.include_weather:
            for n in ["temperature", "humidity", "rainfall_intensity", "fog_density",
                      "visibility_index", "weather_impact_factor"]:
                names.append(f"weather.{n}")
            for c in ["clear", "rain", "fog", "storm"]:
                names.append(f"weather.condition_{c}")
        if self.include_temporal:
            for n in ["time_of_day_sin", "time_of_day_cos", "day_of_week_sin",
                      "day_of_week_cos", "is_weekend", "is_peak_hour"]:
                names.append(f"temporal.{n}")
        if self.include_historical:
            for w in (15, 30, 60):
                for n in ["density_mean", "queue_mean", "speed_mean"]:
                    names.append(f"historical.{n}_{w}m")
            names.append("historical.historical_traffic_pattern")
        return names


# Per-approach fields that ApproachState.from_lanes() aggregates by SUM rather
# than by mean/max -- these are the only observation entries that can exceed
# 1.0, and they do so in proportion to the number of incoming lanes aggregated.
_SUM_AGGREGATED_FEATURES = ("queue_length", "emergency_count")


def observation_high(metadata: "TrafficStateMetadata",
                     lanes_per_approach: int = 1) -> np.ndarray:
    """Per-dimension upper bound for `to_vector()`'s output.

    Both envs previously declared `Box(low=0, high=1, shape=(dim,))`, but
    `ApproachState.from_lanes()` aggregates `queue_length` and
    `emergency_count` by SUM across a whole approach's incoming lanes, so
    those entries genuinely span [0, n_lanes] -- e.g. SumoIntersectionEnv
    clips each lane's queue to 1.0 and then sums ~3 of them. The declared box
    was therefore wrong for any approach with more than one lane; it simply
    never tripped because `_assert_in_space()` only runs under `debug=True`.
    (configs/reward.yaml's `queue_scale: 3.0` and `gridlock_queue_threshold`
    are calibrated for exactly this [0, n_lanes] range, which is independent
    confirmation that the SUM is the intended semantics and the *box* was the
    mistake.)

    `use_cmnn=True` collapses each approach to [C_i, special_vehicle_flag],
    both of which are genuinely in [0,1], so the bound stays 1.0 there.
    """
    dim = metadata.dimension
    high = np.ones(dim, dtype=np.float32)
    if metadata.use_cmnn:
        return high
    n_lanes = max(1, int(lanes_per_approach))
    if n_lanes == 1:
        return high
    for ai in range(len(metadata.approaches)):
        base = ai * len(metadata.features)
        for feat in _SUM_AGGREGATED_FEATURES:
            if feat in metadata.features:
                high[base + metadata.features.index(feat)] = float(n_lanes)
    return high


@dataclass
class TrafficState:
    lanes: List[LaneState] # Internal lane-level data for analysis/extensions
    approaches: List[ApproachState] # Aggregated data for PPO
    current_phase: int
    remaining_phase_time: float # Normalized (time / max_phase_time), expected in [0,1]
    adjacency_matrix: np.ndarray # (n_roads x n_roads) -- carried for future use, see metadata docstring
    timestamp: float
    metadata: TrafficStateMetadata = field(default_factory=TrafficStateMetadata)
    weather: WeatherState = field(default_factory=WeatherState)
    temporal: TemporalContext = field(default_factory=TemporalContext)
    historical: HistoricalContext = field(default_factory=HistoricalContext)

    def to_vector(self) -> np.ndarray:
        """Flatten to fixed-length tensor for PPO input using ApproachStates.

        Field order (see TrafficStateMetadata for the authoritative contract
        and `TrafficStateMetadata.field_order()` for the fully expanded name
        list):
          [approach_0 (20 fields), approach_1 (20), approach_2 (20), approach_3 (20),
           phase_one_hot (num_phases), remaining_phase_time (1),
           (optional) adjacency_matrix.flatten() if metadata.include_adjacency,
           weather (10) if metadata.include_weather,
           temporal (6) if metadata.include_temporal,
           historical (10) if metadata.include_historical]

        This is also exposed, wrapped for testability, as
        `src.preprocessing.pipeline.assemble_state_vector()`.
        """
        vec = []

        # Ensure we always process approaches in deterministic order defined in metadata
        approach_dict = {a.approach_name: a for a in self.approaches}

        if self.metadata.use_cmnn:
            # Module 5, paper Sec 5.7: collapsed per-approach block.
            for approach_name in self.metadata.approaches:
                if approach_name in approach_dict:
                    vec.extend(approach_dict[approach_name].collapsed_vector())
                else:
                    vec.extend([0.0, 0.0])

            phase_one_hot = [0.0] * self.metadata.num_phases
            phase_idx = int(self.current_phase)
            if 0 <= phase_idx < self.metadata.num_phases:
                phase_one_hot[phase_idx] = 1.0
            vec.extend(phase_one_hot)

            vec.append(float(np.clip(self.remaining_phase_time, 0.0, 1.0)))

            # Collapsed global context (shared, not per-approach): weather +
            # time_of_day + historical_pattern, per the use_cmnn docstring.
            vec.append(float(np.clip(self.weather.weather_impact_factor, 0.0, 1.0)))
            vec.append(float((self.temporal.time_of_day_sin + 1.0) / 2.0))
            vec.append(float((self.temporal.time_of_day_cos + 1.0) / 2.0))
            vec.append(float(np.clip(self.historical.historical_traffic_pattern, 0.0, 1.0)))

            return np.array(vec, dtype=np.float32)

        for approach_name in self.metadata.approaches:
            if approach_name in approach_dict:
                vec.extend(approach_dict[approach_name].to_vector())
            else:
                # Fallback to zero vector if approach is missing
                vec.extend(ApproachState(approach_name, incoming_fraction=0.0,
                                          vehicle_type_light=0.0, intersection_connectivity=0.0,
                                          camera_confidence_score=0.0).to_vector())

        # One-hot current phase instead of a raw unbounded index, so every
        # entry of the observation genuinely lies in [0, 1].
        phase_one_hot = [0.0] * self.metadata.num_phases
        phase_idx = int(self.current_phase)
        if 0 <= phase_idx < self.metadata.num_phases:
            phase_one_hot[phase_idx] = 1.0
        vec.extend(phase_one_hot)

        vec.append(float(np.clip(self.remaining_phase_time, 0.0, 1.0)))

        if self.metadata.include_adjacency:
            vec.extend(self.adjacency_matrix.flatten().tolist())

        if self.metadata.include_weather:
            vec.extend(self.weather.to_vector())

        if self.metadata.include_temporal:
            vec.extend(self.temporal.to_vector())

        if self.metadata.include_historical:
            vec.extend(self.historical.to_vector())

        return np.array(vec, dtype=np.float32)
