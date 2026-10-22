"""Open-loop, camera-derived observations for recorded-video integration runs.

This adapter consumes source-clocked frames and never owns a traffic simulator,
scorer, checkpoint, signal output client, or ground-truth observation provider.
Recorded frames do not respond to policy actions; callers must preserve the
``video_replay_open_loop`` label in every report.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import math
import os
from pathlib import Path
import time
from typing import Dict, Mapping, Optional

import numpy as np

from src.perception.camera_bridge import CameraBridge, _build_calibrator
from src.perception.lane_direction import LaneDirectionResolver
from src.perception.state_extractor import StateExtractor
from src.sumo_env.sumo_generator import PHASE_NAMES
from src.utils.paths import get_project_root


@dataclass(frozen=True)
class VideoFramePacket:
    camera_id: str
    frame_index: int
    timestamp_s: float
    frame: np.ndarray
    clock_source: str


class VideoFrameStream:
    """Sequential, non-looping decoder that preserves source frame/time."""

    def __init__(self, path: str, camera_id: str, fps_fallback: float, stride: int = 1):
        import cv2

        self.cv2 = cv2
        self.path = os.path.abspath(path)
        self.camera_id = str(camera_id)
        self.stride = max(1, int(stride))
        self.capture = cv2.VideoCapture(self.path)
        if not self.capture.isOpened():
            raise RuntimeError(f"Cannot open replay video for {self.camera_id}: {self.path}")
        measured_fps = float(self.capture.get(cv2.CAP_PROP_FPS))
        self.fps = measured_fps if math.isfinite(measured_fps) and measured_fps > 0 else float(fps_fallback)
        if not math.isfinite(self.fps) or self.fps <= 0:
            self.close()
            raise ValueError(f"Replay FPS must be positive for {self.camera_id}")
        self._last_index: Optional[int] = None
        self._last_timestamp_s: Optional[float] = None
        self._eof = False
        self._has_read = False

    def read_packet(self) -> Optional[VideoFramePacket]:
        if self._eof:
            return None
        if self._has_read:
            for _ in range(self.stride - 1):
                if not self.capture.grab():
                    self._eof = True
                    return None
        ok, frame = self.capture.read()
        if not ok or frame is None:
            self._eof = True
            return None

        frame_index = int(self.capture.get(self.cv2.CAP_PROP_POS_FRAMES)) - 1
        timestamp_ms = float(self.capture.get(self.cv2.CAP_PROP_POS_MSEC))
        if frame_index < 0:
            raise ValueError(f"Decoder returned an invalid source frame index for {self.camera_id}")
        if math.isfinite(timestamp_ms) and timestamp_ms >= 0:
            timestamp_s = timestamp_ms / 1000.0
            clock_source = "container_presentation_timestamp"
        else:
            timestamp_s = frame_index / self.fps
            clock_source = "source_frame_index_over_fps"
        if self._last_index is not None and frame_index <= self._last_index:
            raise ValueError(f"Non-increasing source frame index for {self.camera_id}; reset at discontinuity")
        if self._last_timestamp_s is not None and timestamp_s <= self._last_timestamp_s:
            raise ValueError(f"Non-increasing presentation timestamp for {self.camera_id}; reset at discontinuity")
        self._last_index = frame_index
        self._last_timestamp_s = timestamp_s
        self._has_read = True
        return VideoFramePacket(self.camera_id, frame_index, timestamp_s, frame, clock_source)

    def reset(self) -> None:
        self.capture.set(self.cv2.CAP_PROP_POS_FRAMES, 0)
        self._last_index = None
        self._last_timestamp_s = None
        self._eof = False
        self._has_read = False
        self._eof = False

    def close(self) -> None:
        capture = getattr(self, "capture", None)
        if capture is not None:
            capture.release()


class PerceptionObservationAdapter:
    """Combine per-camera, independent tracker streams into trained TrafficState."""

    def __init__(self, config_path: str, *, vehicle_model_factory=None, lane_model=None,
                 bridge_factory=CameraBridge, decode_videos: bool = True):
        import yaml

        self.config_path = os.path.abspath(config_path)
        self.project_root = Path(get_project_root())
        with open(self.config_path, encoding="utf-8") as stream:
            self.config = yaml.safe_load(stream) or {}
        if self.config.get("mode") != "video_replay_open_loop":
            raise ValueError("replay config mode must be video_replay_open_loop")
        if self.config.get("physical_output_enabled", False):
            raise ValueError("video replay requires physical_output_enabled: false")
        self.roads = list(self.config.get("roads", []))
        if len(self.roads) != 4:
            raise ValueError("YOLO26 replay requires exactly four configured camera views")
        ids = [str(road.get("id", "")) for road in self.roads]
        if any(not value for value in ids) or len(set(ids)) != len(ids):
            raise ValueError("replay camera IDs must be non-empty and unique")
        approaches = [road.get("approach") for road in self.roads]
        if set(approaches) != {"North", "East", "South", "West"}:
            raise ValueError("replay roads must map once each to North, East, South and West")

        self.sync_tolerance_seconds = float(self.config.get("sync_tolerance_seconds", 0.5))
        self.feature_inputs = dict(self.config.get("feature_inputs", {}))
        # Local civil time of source second 0. The source clock starts at 0,
        # which the state extractor would otherwise read as midnight on
        # 1 Jan 1970 for the time-of-day/peak-hour inputs.
        start = self.config.get("capture_start_time")
        self.capture_start_time = (start if isinstance(start, datetime) or start is None
                                   else datetime.fromisoformat(str(start)))
        camera_config = self._resolve(self.config["camera_config"])
        with open(camera_config, encoding="utf-8") as stream:
            self.camera_config = yaml.safe_load(stream) or {}
        if not self.camera_config.get("strict_model_loading", False):
            raise ValueError("YOLO26 replay camera config must set strict_model_loading: true")
        self.accepted_vehicle_names = self.camera_config.get("accepted_vehicle_names")
        if not isinstance(self.accepted_vehicle_names, list) or not self.accepted_vehicle_names:
            raise ValueError("YOLO26 replay needs an explicit non-empty accepted_vehicle_names list")

        vehicle_path = self._resolve(self.camera_config["vehicle_weights_path"])
        lane_path = self._resolve(self.camera_config["lane_weights_path"])
        self.asset_paths = {"vehicle_weights": vehicle_path, "lane_weights": lane_path}
        if not os.path.isfile(vehicle_path):
            raise FileNotFoundError(
                "YOLO26 replay weights are missing; supply the approved asset explicitly at "
                f"{vehicle_path}. No download or detector fallback is performed."
            )
        if not os.path.isfile(lane_path):
            raise FileNotFoundError(f"Configured lane model does not exist: {lane_path}")

        if vehicle_model_factory is None:
            try:
                from ultralytics import YOLO
            except ImportError as exc:
                raise RuntimeError("Ultralytics is required by the YOLO26 replay config") from exc
            vehicle_model_factory = YOLO
        if lane_model is None:
            lane_model = vehicle_model_factory(lane_path)
        self.lane_model = lane_model
        self.bridges: Dict[str, CameraBridge] = {}
        self.streams: Dict[str, VideoFrameStream] = {}
        self.road_by_id = {str(road["id"]): road for road in self.roads}
        self.resolver = LaneDirectionResolver(self.roads, "left_to_right")
        self.extractor = StateExtractor(road_directions=self.resolver)
        self.closed = False
        self.episode_id: Optional[str] = None
        self.step_index = 0
        self._last_time_by_camera: Dict[str, float] = {}
        self._last_frame_by_camera: Dict[str, int] = {}

        try:
            for road in self.roads:
                camera_id = str(road["id"])
                vehicle_model = vehicle_model_factory(vehicle_path)
                calibration = _build_calibrator({
                    "calibration": road.get("calibration", {}), "strict_calibration": True,
                })
                bridge = bridge_factory(
                    road_id=camera_id,
                    fps=float(road.get("fps", 25.0)),
                    config_path=camera_config,
                    lane_direction_resolver=self.resolver,
                    lane_cache_path=self._resolve(road["lane_cache"]),
                    vehicle_model=vehicle_model,
                    lane_model=self.lane_model,
                    per_road_tracker=False,
                    calibrator=calibration,
                    enable_logging=False,
                    accepted_vehicle_names=set(self.accepted_vehicle_names),
                    strict_model_loading=True,
                    camera_prefixed_ids=True,
                )
                if not bridge.models_loaded:
                    raise RuntimeError(f"Models did not load for camera {camera_id}")
                self.bridges[camera_id] = bridge
                if decode_videos:
                    video_path = self._resolve(road["video"])
                    if not os.path.isfile(video_path):
                        raise FileNotFoundError(f"Replay video missing for {camera_id}: {video_path}")
                    self.streams[camera_id] = VideoFrameStream(
                        video_path, camera_id, float(road.get("fps", 25.0)),
                        stride=int(self.config.get("perception_stride", 1)))
        except Exception:
            self.close()
            raise

    def _resolve(self, path: str) -> str:
        value = Path(path)
        if not value.is_absolute():
            value = self.project_root / value
        return str(value.resolve())

    def reset(self, episode_id: str) -> None:
        if self.closed:
            raise RuntimeError("cannot reset a closed replay adapter")
        self.episode_id = str(episode_id)
        self.step_index = 0
        self._last_time_by_camera.clear()
        self._last_frame_by_camera.clear()
        self.extractor.reset_temporal_state()
        self.resolver.reset()
        for stream in self.streams.values():
            stream.reset()
        for bridge in self.bridges.values():
            bridge.reset_stream()

    def read_frame_packets(self) -> dict:
        """Read one source-clocked frame from each configured video stream."""
        if not self.streams:
            raise RuntimeError("video decoding is disabled for this adapter")
        return {camera_id: stream.read_packet() for camera_id, stream in self.streams.items()}

    def observe(self, frame_packets: Optional[Mapping[str, VideoFramePacket]] = None, *,
                phase_index: Optional[int], remaining_phase_time: float, adjacency: np.ndarray,
                active_green_approaches: Optional[tuple[str, ...]] = None,
                timestamp_s: Optional[float] = None) -> dict:
        if self.closed:
            raise RuntimeError("cannot observe with a closed replay adapter")
        if self.episode_id is None:
            raise RuntimeError("reset(episode_id) is required before observe()")
        if frame_packets is None:
            frame_packets = self.read_frame_packets()
        if set(frame_packets) != set(self.bridges):
            raise ValueError("one frame packet is required for every configured camera")
        if any(packet is None for packet in frame_packets.values()):
            return {"eof": True, "state": None, "diagnostics": {"reason": "source_video_eof"}}
        packets = dict(frame_packets)
        times = {camera_id: float(packet.timestamp_s) for camera_id, packet in packets.items()}
        spread = max(times.values()) - min(times.values())
        if spread > self.sync_tolerance_seconds:
            raise ValueError(f"replay source timestamps exceed sync tolerance: {spread:.6f}s")
        clock_s = float(timestamp_s) if timestamp_s is not None else float(np.mean(list(times.values())))
        if not math.isfinite(clock_s):
            raise ValueError("observation clock must be finite")

        all_records = []
        confidence = {}
        per_camera = {}
        arrival_rates = {}
        incident_lanes = set()
        started = time.perf_counter()
        for camera_id, packet in packets.items():
            if packet.camera_id != camera_id:
                raise ValueError(f"frame packet camera mismatch: key={camera_id}, packet={packet.camera_id}")
            last_time = self._last_time_by_camera.get(camera_id)
            last_index = self._last_frame_by_camera.get(camera_id)
            if last_time is not None and packet.timestamp_s <= last_time:
                raise ValueError(f"non-increasing replay timestamp for {camera_id}; reset this episode")
            if last_index is not None and packet.frame_index <= last_index:
                raise ValueError(f"non-increasing replay frame index for {camera_id}; reset this episode")
            self._last_time_by_camera[camera_id] = float(packet.timestamp_s)
            self._last_frame_by_camera[camera_id] = int(packet.frame_index)
            road = self.road_by_id[camera_id]
            frame = packet.frame
            roi = road.get("crop_roi")
            if roi is not None:
                from src.deployment.intersection_runner import crop_road_frame
                frame = crop_road_frame(frame, road)
            camera_started = time.perf_counter()
            records = self.bridges[camera_id].process_frame(
                frame, source_timestamp_s=packet.timestamp_s,
                source_frame_index=packet.frame_index)
            elapsed_ms = (time.perf_counter() - camera_started) * 1000.0
            all_records.extend(records)
            confidence[camera_id] = self.bridges[camera_id].mean_detection_confidence()
            per_camera[camera_id] = {
                "source_frame_index": packet.frame_index,
                "source_timestamp_s": packet.timestamp_s,
                "clock_source": packet.clock_source,
                "detector": str(self.asset_paths["vehicle_weights"]),
                "tracker": "ultralytics_bytetrack_persisted_camera_local",
                "local_track_namespace": camera_id,
                "detections": len(self.bridges[camera_id].last_raw_detections()),
                "vehicle_records": len(records),
                "vehicle_record_ids": [record.vehicle_id for record in records],
                "mean_vehicle_confidence": confidence[camera_id],
                "calibrated": bool(self.bridges[camera_id].calibrator.calibrated),
                "excluded_detections_available": True,
                "latency_ms": elapsed_ms,
            }
            if self.feature_inputs.get("arrival_rates", False):
                arrival_rates.update(self.bridges[camera_id].get_lane_arrival_rates())
            if self.feature_inputs.get("stopped_vehicle_incident_heuristic", False):
                incident_lanes.update(self.bridges[camera_id].get_incident_lanes())

        phase_names = ("NS-through", "NS-protected", "EW-through", "EW-protected")
        if phase_index is not None and not 0 <= int(phase_index) < len(phase_names):
            raise ValueError("phase_index must be in [0, 3]")
        # The checkpoint's one-hot spans the full 8-phase program (greens at
        # 0/2/4/6, sumo_free_env.py:177-178); the caller's index is the 4-wide
        # action index. Slots 1 and 3 are yellow phases the policy never saw
        # set, so passing the action index through lands on a +1000 sigma input.
        state = self.extractor.extract(
            all_records,
            PHASE_NAMES.index(phase_names[int(phase_index)]) if phase_index is not None else None,
            float(remaining_phase_time), np.asarray(adjacency), clock_s,
            current_approach_name=(
                active_green_approaches if active_green_approaches is not None else
                (("North", "South") if phase_index is not None and phase_index < 2 else
                 ("East", "West") if phase_index is not None else ())
            ),
            detection_confidence=confidence,
            incident_lanes=incident_lanes if self.feature_inputs.get(
                "stopped_vehicle_incident_heuristic", False) else None,
            lane_arrival_rates=arrival_rates if self.feature_inputs.get("arrival_rates", False) else None,
            wall_clock=(self.capture_start_time + timedelta(seconds=clock_s)
                        if self.capture_start_time is not None else None),
        )
        vector = np.asarray(state.to_vector(), dtype=np.float32)
        expected_dim = int(state.metadata.dimension) if hasattr(state, "metadata") else 131
        if vector.shape != (expected_dim,) or vector.shape != (131,):
            raise ValueError(f"replay observation shape {vector.shape} does not match checkpoint schema (131,)")
        if not np.isfinite(vector).all():
            raise ValueError("replay observation contains non-finite values")
        self.step_index += 1
        return {
            "eof": False,
            "state": state,
            "vector": vector,
            "state_hash": hashlib.sha256(vector.tobytes()).hexdigest(),
            "diagnostics": {
                "mode": "video_replay_open_loop",
                "episode_id": self.episode_id,
                "step_index": self.step_index,
                "source_time_by_camera_s": times,
                "source_time_spread_s": spread,
                "observation_clock_s": clock_s,
                "capture_start_time": (self.capture_start_time.isoformat()
                                       if self.capture_start_time is not None else None),
                "vehicle_records": len(all_records),
                "per_camera": per_camera,
                "latency_ms": (time.perf_counter() - started) * 1000.0,
                "physical_output_enabled": False,
                "control_effect_metrics": "unavailable_prerecorded_frames_do_not_respond_to_actions",
            },
        }

    def close(self) -> None:
        if self.closed:
            return
        for stream in self.streams.values():
            stream.close()
        for bridge in self.bridges.values():
            bridge.close()
        self.streams.clear()
        self.bridges.clear()
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
