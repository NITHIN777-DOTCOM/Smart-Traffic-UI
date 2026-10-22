from typing import Iterable, List, Dict, Optional, Set, Union
from datetime import datetime
import numpy as np
from src.perception.vehicle_table import VehicleRecord
from src.perception.vehicle_classes import DEFAULT_CLASS_MAP, VehicleClassMap
from src.perception.kinematics import normalize_acceleration
from src.state.traffic_state import TrafficState, LaneState, ApproachState, TrafficStateMetadata
from src.perception.lane_direction import LaneDirectionResolver
from src.state.weather import WeatherState, SensorWeatherSource
from src.state.temporal import TemporalContext
from src.state.historical import HistoricalContext, HistoryBuffer

# Emergency-class vehicle types (paper Sec 5.3's ambulance/fire/police set).
# Module 6: superseded by src.perception.vehicle_classes.DEFAULT_CLASS_MAP's
# real 21-class taxonomy (VehicleClassMap.is_emergency()) for anything routed
# through CameraBridge; this small set is kept ONLY as a fallback for callers
# that construct VehicleRecord directly with a free-text vehicle_type string
# not drawn from the real class map (e.g. hand-written tests, SUMO's own
# vClass names).
_EMERGENCY_TYPES = {"ambulance", "fire", "police", "emergency", "policecar"}
# Coarse light/medium/heavy classification used to fill LaneState.vehicle_type_ratio
# (Module 4 -- see traffic_state.py docstring). Module 6: real detections
# routed through CameraBridge now carry one of vehicle_classes.py's 21 real
# class names, classified via VehicleClassMap.size_bucket() (see
# _vehicle_type_ratio below); this small legacy set remains the fallback for
# any vehicle_type string the class map doesn't recognize.
_HEAVY_TYPES = {"bus", "truck"}
_MEDIUM_TYPES = {"van", "auto", "rickshaw"}


class StateExtractor:
    """
    Extracts abstract traffic state from a list of structured vehicle records.
    This bridges the real-world perception pipeline (the "camera path") to
    the RL state space. Module 4: populates every new paper-Sec-5.5 field so
    this path stays a byte-compatible sibling of the SUMO envs' state
    contract (see tests/test_module4.py for the parity assertion).
    """
    def __init__(self, lane_capacities: dict = None, max_waiting_time: float = 300.0, max_speed: float = 15.0,
                 weather_source: Optional[SensorWeatherSource] = None,
                 time_since_green_horizon: float = 120.0,
                 class_map: Optional[VehicleClassMap] = None,
                 use_cmnn: bool = False, cmnn=None,
                 road_directions: Optional[LaneDirectionResolver] = None):
        self.lane_capacities = lane_capacities or {}
        self.max_waiting_time = max_waiting_time
        self.max_speed = max_speed
        self.time_since_green_horizon = time_since_green_horizon
        # Module 6: real 21-class taxonomy (see vehicle_classes.py) used to
        # classify VehicleRecord.vehicle_type into light/medium/heavy and
        # emergency/not-emergency when the string matches a real class name;
        # falls back to the legacy _HEAVY_TYPES/_MEDIUM_TYPES/_EMERGENCY_TYPES
        # sets above for anything else (e.g. SUMO's own vClass strings).
        self.class_map = class_map or DEFAULT_CLASS_MAP
        self.road_directions = road_directions

        # Module 6, paper Sec 5.7: same use_cmnn wiring pattern as
        # SumoIntersectionEnv/SumoFreeIntersectionEnv (src/cmnn/inference.py's
        # score_approaches(), reused here rather than reinvented -- see
        # HANDOFF_MODULE_5.md Sec 19's explicit instruction to follow this
        # exact pattern on the camera path). When True, extract() populates
        # ApproachState.cmnn_congestion_score in place before returning, so a
        # caller doing `TrafficStateMetadata(use_cmnn=True)` and
        # `state.to_vector()` gets the real 21-dim collapsed observation from
        # camera-derived features -- this is the piece Module 5's own
        # handoff flagged as "Requires testing" / out of its scope.
        self.use_cmnn = use_cmnn
        self.cmnn = cmnn
        if self.use_cmnn and self.cmnn is None:
            from src.cmnn.inference import get_default_cmnn
            self.cmnn = get_default_cmnn()

        # Real-deployment weather source: sensor-fed (Module 4 spec). No
        # physical sensor exists yet -- SensorWeatherSource is a documented
        # stub (see src/state/weather.py) returning a default reading unless
        # fed live values via .update().
        self.weather_source = weather_source or SensorWeatherSource()

        # Per-approach rolling-window history buffers for HistoricalContext
        # (paper Sec 5.9) -- populated incrementally across successive
        # extract() calls within one run. Cold-start fallback documented in
        # src/state/historical.py.
        self._history_buffers: Dict[str, HistoryBuffer] = {
            a: HistoryBuffer() for a in ["North", "South", "East", "West"]
        }
        # Per-approach signal history. A shared phase can serve two opposing
        # approaches, so a single "last green" slot loses half the junction.
        self._last_green_time: Dict[str, Optional[float]] = {
            approach: None for approach in ("North", "South", "East", "West")
        }

        # Legacy SUMO ids remain explicit mappings for test/simulation callers.
        self.approach_mapping = {
            "N2C": "North", "S2C": "South", "E2C": "East", "W2C": "West",
            "N": "North", "S": "South", "E": "East", "W": "West",
            "top": "North", "bottom": "South", "left": "West", "right": "East",
        }

    def reset_temporal_state(self) -> None:
        """Clear episode-local signal and rolling-history state."""
        self._history_buffers = {
            a: HistoryBuffer() for a in ("North", "South", "East", "West")
        }
        self._last_green_time = {
            approach: None for approach in ("North", "South", "East", "West")
        }

    def _map_to_approach(self, road_id: str) -> str:
        if self.road_directions is not None:
            return self.road_directions.approach_for(road_id)
        try:
            return self.approach_mapping[road_id]
        except KeyError as exc:
            raise ValueError(f"Unmapped road_id {road_id!r}; provide LaneDirectionResolver configuration") from exc

    def _size_bucket(self, vehicle_type: str) -> str:
        """Module 6: real 21-class bucketing via vehicle_classes.py when the
        string matches a real class name; falls back to the legacy
        _HEAVY_TYPES/_MEDIUM_TYPES sets otherwise (e.g. SUMO vClass strings
        like 'passenger'/'truck'/'bus' that aren't in the camera model's
        vocabulary)."""
        name = vehicle_type.lower()
        if name in self.class_map.id_to_name.values():
            return self.class_map.size_bucket(name)
        if name in _HEAVY_TYPES:
            return "heavy"
        if name in _MEDIUM_TYPES:
            return "medium"
        return "light"

    def _vehicle_type_ratio(self, vehs: List[VehicleRecord]):
        if not vehs:
            return (1.0, 0.0, 0.0)
        heavy = sum(1 for v in vehs if self._size_bucket(v.vehicle_type) == "heavy")
        medium = sum(1 for v in vehs if self._size_bucket(v.vehicle_type) == "medium")
        light = len(vehs) - heavy - medium
        n = float(len(vehs))
        return (light / n, medium / n, heavy / n)

    def _is_emergency(self, v: VehicleRecord) -> bool:
        name = v.vehicle_type.lower()
        if name in self.class_map.id_to_name.values():
            return self.class_map.is_emergency(name)
        return v.emergency_status or name in _EMERGENCY_TYPES

    def extract(self, vehicles: List[VehicleRecord], phase: Optional[int],
                remaining_time: float, adjacency: np.ndarray, timestamp: float,
                current_approach_name: Optional[Union[str, Iterable[str]]] = None,
                detection_confidence: Union[float, Dict[str, float]] = 1.0,
                incident_lanes: Optional[set] = None,
                lane_trajectory_patterns: Optional[Dict[str, float]] = None,
                lane_arrival_rates: Optional[Dict[str, float]] = None,
                wall_clock: Optional[datetime] = None) -> TrafficState:
        """
        Args (Module 4 additions over Module 3's signature, all optional so
        existing callers keep working):
            current_approach_name: approach or approaches served by the current
                green (e.g. ``("North", "South")`` for an NS phase). Used to
                populate past_signal_state / time_since_last_green. If None,
                inferred as the approach with the lowest observed waiting time
                this call (best-effort).
            detection_confidence: mean YOLO-style detection confidence for
                this frame, in [0,1], or ``{road_id: confidence}`` for
                per-camera degradation. Feeds camera_confidence_score.
                Defaults to 1.0 (Module 6 wires in the real per-frame value,
                see CameraBridge).
            incident_lanes: optional set of lane_ids to flag incident_flag=1.0
                for. Module 6: CameraBridge now passes a REAL set here,
                computed from tracker.IntegratedLaneVehicleTracker's
                stopped-vehicle-for-N-frames heuristic
                (get_lane_incident_flag()) -- still a heuristic, not a true
                incident-detection model, but no longer always empty.

        Args (Module 6 additions, all optional so existing callers keep
        working -- see HANDOFF_MODULE_5.md Sec 19's explicit list of fields
        this module was expected to wire to real detection):
            lane_trajectory_patterns: optional {lane_id: fraction_turning}
                from tracker.IntegratedLaneVehicleTracker.
                get_lane_trajectory_pattern() -- real per-frame turn
                classification instead of the previous hard-coded 0.0.
            lane_arrival_rates: optional {lane_id: rate_in_[0,1]} from
                tracker.IntegratedLaneVehicleTracker.get_lane_arrival_rate()
                -- real rolling arrival-rate instead of the previous
                hard-coded 0.0 (the gap Module 4/5 both flagged as open).

        vehicle_acceleration_mean is no longer hard-coded to 0.5: it is now
        the mean of the lane's VehicleRecord.acceleration values (m/s^2, set
        by CameraBridge from kinematics.VelocityAccelerationTracker),
        normalized via kinematics.normalize_acceleration(). A lane with no
        vehicles, or vehicles whose acceleration was never set (default
        0.0, e.g. legacy callers), still reads exactly 0.5 -- the
        normalization formula maps a=0 to 0.5 by construction, so this is a
        strict generalization, not a behavior change, for every pre-Module-6
        caller.
        """
        # wall_clock: LOCAL civil time of this observation, used only for the
        # time-of-day / day-of-week / peak-hour fields. `timestamp` stays the
        # monotonic clock for signal history and kinematics, and is the
        # fallback source (read as UTC seconds) when no wall clock is given --
        # which is wrong for a deployment outside UTC and meaningless for a
        # replay whose clock starts at 0, so real callers should pass it.
        incident_lanes = incident_lanes or set()
        lane_trajectory_patterns = lane_trajectory_patterns or {}
        lane_arrival_rates = lane_arrival_rates or {}
        valid_approaches = {"North", "South", "East", "West"}
        if current_approach_name is None:
            green_approaches: Optional[Set[str]] = None
        elif isinstance(current_approach_name, str):
            green_approaches = {current_approach_name}
        else:
            green_approaches = set(current_approach_name)
        if green_approaches is not None and not green_approaches <= valid_approaches:
            raise ValueError(f"Unknown green approach(es): {sorted(green_approaches - valid_approaches)}")

        # Group vehicles by lane AND direction. A `toward_point` camera labels
        # direction per track, so one image lane can hold both; grouping by
        # lane alone marked the whole lane outgoing as soon as one vehicle was,
        # and its inbound vehicles vanished from the approach.
        lane_vehicles = {}
        for v in vehicles:
            lane_vehicles.setdefault((v.lane_id, v.road_id, bool(v.is_incoming)), []).append(v)

        # A configured camera with no inbound vehicle in this frame is an EMPTY
        # approach, not an absent one. Without this the approach was emitted
        # as all zeros -- connectivity 0 (reads as a closed road), signal
        # history 0 even while green, incoming_fraction 0 -- where the training
        # env always reports a real, empty, free-flowing approach.
        if self.road_directions is not None:
            observed = {self._map_to_approach(road_id)
                        for (_lane, road_id, incoming) in lane_vehicles if incoming}
            for road_id in self.road_directions.road_ids():
                if self.road_directions.approach_for(road_id) not in observed:
                    sub_lane = self.road_directions.incoming_sub_lane(road_id)
                    lane_vehicles[(f"{road_id}_lane_{sub_lane}", road_id, True)] = []

        lane_states = []
        approach_lanes = {"North": [], "South": [], "East": [], "West": []}

        for (lane_id, road_id, lane_incoming), vehs in lane_vehicles.items():

            capacity = self.lane_capacities.get(lane_id, 50.0) # default roughly 50 vehicles
            density = len(vehs) / capacity

            # Queue: speed < 0.1 m/s
            queued_vehs = [v for v in vehs if v.speed < 0.1]
            queue = len(queued_vehs) / (capacity * 0.4) # queue takes less space

            # An empty lane is free-flowing (sumo_free_env._refresh_derived at
            # zero density reports speed 1.0), not stationary.
            avg_speed = np.mean([v.speed for v in vehs]) / self.max_speed if vehs else 1.0
            avg_wait = np.mean([v.waiting_time for v in vehs]) / self.max_waiting_time if vehs else 0.0

            occupancy = density * 0.8
            emergency = any(self._is_emergency(v) for v in vehs)

            approach = self._map_to_approach(road_id)
            approach_index = ("North", "East", "South", "West").index(approach)

            active_green = green_approaches is not None and approach in green_approaches
            last_green = self._last_green_time[approach]
            past_signal = 1.0 if active_green else 0.0
            time_since_green = 0.0 if active_green else (
                min(1.0, (timestamp - last_green) / self.time_since_green_horizon)
                if last_green is not None else 1.0)

            accel_vals = [v.acceleration for v in vehs]
            mean_accel_mps2 = float(np.mean(accel_vals)) if accel_vals else 0.0

            confidence = (detection_confidence.get(road_id, 1.0)
                          if isinstance(detection_confidence, dict)
                          else detection_confidence)
            ls = LaneState(
                lane_id=lane_id,
                road_id=road_id,
                vehicle_density=min(1.0, max(0.0, density)),
                queue_length=min(1.0, max(0.0, queue)),
                avg_speed=min(1.0, max(0.0, avg_speed)),
                avg_waiting_time=min(1.0, max(0.0, avg_wait)),
                lane_occupancy=min(1.0, max(0.0, occupancy)),
                vehicle_arrival_rate=float(np.clip(lane_arrival_rates.get(lane_id, 0.0), 0.0, 1.0)),
                emergency_present=emergency,
                vehicle_type_ratio=self._vehicle_type_ratio(vehs),
                # Module 6: real cross-frame acceleration when CameraBridge
                # populated VehicleRecord.acceleration; normalizes to exactly
                # 0.5 (neutral) when no real signal exists, matching the
                # previous hard-coded default for every legacy caller.
                vehicle_acceleration_mean=normalize_acceleration(mean_accel_mps2),
                # Module 6: real per-frame turn-fraction from
                # tracker.IntegratedLaneVehicleTracker when supplied.
                trajectory_pattern=float(np.clip(lane_trajectory_patterns.get(lane_id, 0.0), 0.0, 1.0)),
                past_signal_state=past_signal,
                time_since_last_green=time_since_green,
                lane_priority_index=min(1.0, 0.5 * (1.0 if emergency else 0.0)
                                         + 0.3 * min(1.0, queue) + 0.2 * time_since_green),
                intersection_connectivity=float(np.clip(adjacency[approach_index].sum() / max(1, adjacency.shape[0] - 1), 0.0, 1.0))
                    if adjacency is not None and adjacency.size else 1.0,
                is_incoming=lane_incoming,
                camera_confidence_score=float(np.clip(confidence, 0.0, 1.0)),
                incident_flag=1.0 if lane_id in incident_lanes else 0.0,
                emergency_override_status=0.0,  # wired by the governor (Module 8), not here
            )
            lane_states.append(ls)

            if ls.is_incoming and approach in approach_lanes:
                approach_lanes[approach].append(ls)

        # Create ApproachStates
        approaches = []
        for app_name, l_states in approach_lanes.items():
            approaches.append(ApproachState.from_lanes(app_name, l_states))

        # Infer only when callers do not know the physical signal state.
        if green_approaches is None and approaches:
            # Best-effort inference: the approach currently observed as
            # "having a green" is not otherwise available to this method, so
            # fall back to whichever approach has the lowest avg_waiting_time
            # (a weak proxy -- callers should pass current_approach_name
            # explicitly whenever the actual signal state is known).
            green_approaches = {min(approaches, key=lambda a: a.avg_waiting_time).approach_name}
        for approach in green_approaches or ():
            self._last_green_time[approach] = timestamp

        # Historical rolling-window context, one buffer per approach.
        if wall_clock is not None:
            hour_of_day = wall_clock.hour + wall_clock.minute / 60.0 + wall_clock.second / 3600.0
            day_of_week = wall_clock.weekday()
        else:
            hour_of_day = (timestamp / 3600.0) % 24.0
            # Monday = 0, the convention TemporalContext's weekend test and
            # SimulatedClock use. Epoch day 0 was a Thursday, so the bare
            # `days % 7` this replaced reported Tuesday/Wednesday as the weekend.
            day_of_week = (int(timestamp // 86400) + 3) % 7
        hist_per_approach = {}
        for a in approaches:
            buf = self._history_buffers[a.approach_name]
            buf.add(timestamp, a.vehicle_density, a.queue_length, a.avg_speed, hour_of_day=hour_of_day)
            hist_per_approach[a.approach_name] = buf.get_context(
                timestamp, a.vehicle_density, a.queue_length, a.avg_speed, current_hour=hour_of_day)
        # TrafficState carries ONE HistoricalContext (top-level, not per
        # approach -- matches Module 4's schema decision to append
        # HistoricalContext once after the 41-entry prefix). Aggregate across
        # approaches by mean so the single block still reflects the whole
        # intersection.
        if hist_per_approach:
            historical = HistoricalContext(
                density_mean_15m=float(np.mean([h.density_mean_15m for h in hist_per_approach.values()])),
                queue_mean_15m=float(np.mean([h.queue_mean_15m for h in hist_per_approach.values()])),
                speed_mean_15m=float(np.mean([h.speed_mean_15m for h in hist_per_approach.values()])),
                density_mean_30m=float(np.mean([h.density_mean_30m for h in hist_per_approach.values()])),
                queue_mean_30m=float(np.mean([h.queue_mean_30m for h in hist_per_approach.values()])),
                speed_mean_30m=float(np.mean([h.speed_mean_30m for h in hist_per_approach.values()])),
                density_mean_60m=float(np.mean([h.density_mean_60m for h in hist_per_approach.values()])),
                queue_mean_60m=float(np.mean([h.queue_mean_60m for h in hist_per_approach.values()])),
                speed_mean_60m=float(np.mean([h.speed_mean_60m for h in hist_per_approach.values()])),
                historical_traffic_pattern=float(np.mean([h.historical_traffic_pattern for h in hist_per_approach.values()])),
            )
        else:
            historical = HistoricalContext()

        temporal = TemporalContext.from_hour_and_day(hour_of_day, day_of_week=day_of_week)
        weather = self.weather_source.get()

        # Module 6, paper Sec 5.7: populate ApproachState.cmnn_congestion_score
        # in place before returning, exactly the same call pattern
        # SumoIntersectionEnv.get_state()/SumoFreeIntersectionEnv.get_state()
        # already use (src/cmnn/inference.py::score_approaches(), reused not
        # reinvented). Only when use_cmnn=True -- otherwise a no-op, and the
        # returned TrafficState is byte-identical to every pre-Module-6 call.
        metadata = TrafficStateMetadata(use_cmnn=self.use_cmnn)
        if self.use_cmnn and self.cmnn is not None:
            from src.cmnn.inference import score_approaches
            num_phases = metadata.num_phases
            score_approaches(self.cmnn, approaches, weather, temporal, historical,
                              int(phase) if phase is not None else -1, num_phases)

        return TrafficState(
            lanes=lane_states,
            approaches=approaches,
            current_phase=int(phase) if phase is not None else -1,
            remaining_phase_time=remaining_time,
            adjacency_matrix=adjacency,
            timestamp=timestamp,
            metadata=metadata,
            weather=weather,
            temporal=temporal,
            historical=historical,
        )
