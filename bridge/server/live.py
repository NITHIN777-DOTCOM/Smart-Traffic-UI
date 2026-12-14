"""The live loop: plays the three clips in real time through the pipeline, forever.

A background thread owns the Pipeline (perception, controllers, SignalProgram). Clip time
follows the wall clock: when a step runs late the next frames are dropped so perception
catches up (on this laptop ~3 of the 6 observations a second survive); when it runs early
the thread waits. Decisions stay on the clip-time cadence (every 30 s). At the end of the
clip it rewinds and keeps going; the signal never stops on its own.

pause() holds the thread between two steps: clip time, perception, decisions and the
signal's timers all stop where they are (the signal keeps its current aspects). resume()
carries on from the same frame; the paused wall time is not counted, so no frames drop.

Everything the web side reads is snapshotted under one lock; pushes to WebSocket clients
go through `subscribe()` queues, filled from this thread with call_soon_threadsafe.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

import numpy as np

import convert
from bridge_common import ARMS
from server import metrics as live_metrics
from server.timeline import LiveTimeline

MODES = ("ppo", "lqf", "round_robin")
SERIES_STEP_S = 5.0
# Keep at most this many rows in memory for the session metrics (~10 h at 3 Hz).
SESSION_ROWS_MAX = 120_000
MAX_CONSECUTIVE_ERRORS = 20


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def compact(row: dict, loop: int, session_s: float) -> dict:
    """What the metrics and timeline need from a trace row (the full row goes to trace.jsonl)."""
    return {
        "t_s": row["t_s"], "session_s": round(session_s, 3), "loop": loop, "mode": row["mode"],
        "aspects": row["aspects"], "signal_mode": row["signal_mode"],
        "queue": {"normalised": row["queue"]["normalised"], "approx_vehicles": row["queue"]["approx_vehicles"]},
        "vehicles": {"detections": row["vehicles"]["detections"]},
        "decision_point": row["decision_point"], "decision": row["decision"], "track_ids": row["track_ids"],
        "latency_ms": row["latency_ms"],
    }


class LiveEngine:
    """Runs `make_pipeline()` in a thread. `speed` > 1 plays the clip faster than real time (tests)."""

    def __init__(self, make_pipeline, cfg: dict, *, out_dir: Path | None = None, start_mode: str = "ppo",
                 speed: float = 1.0, model_info: dict | None = None):
        self.make_pipeline = make_pipeline
        self.cfg = cfg
        self.out_dir = out_dir
        self.speed = float(speed)
        self.model_info = model_info or {}
        self.clip_s = float(cfg["video"]["duration_s"])
        self.fps = float(cfg["video"]["fps"])
        self.stride = int(cfg.get("perception_stride", 5))
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.ready = threading.Event()
        self.thread: threading.Thread | None = None
        self.subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = set()

        self.state = "starting"          # starting | running | error | stopped
        self.error: str | None = None
        self.started_at = now_iso()
        self.mode = start_mode
        self.available = {m: False for m in MODES}
        self.history = [{"at": self.started_at, "to": start_mode, "source": "live server started"}]
        self.loop_index = 0
        self.clip_t = 0.0
        self.session_s = 0.0
        self.rows: list[dict] = []        # compact rows, whole session (bounded)
        self.loop_start = 0               # index in self.rows where the current loop starts
        self.timeline = LiveTimeline(float(cfg["yellow_s"]), float(cfg["all_red_s"]))
        self.series = {m: [] for m in MODES}
        self._bin: dict | None = None
        self.decisions_total = 0
        self.decision_wall: list[float] = []
        self.errors: list[dict] = []
        self.steps = 0
        self.dropped_frames = 0
        self.latencies: list[float] = []
        # Mode switch handshake: the web side sets `switch_to`, waits on `switch_done`.
        self.switch_to: str | None = None
        self.switch_from: str | None = None
        self.switch_phase = None         # None | "requested" | "clearing"
        self.switch_done = threading.Event()
        # Pause handshake: the web side sets `pause_requested`; the thread acknowledges.
        self.pause_requested = False
        self.paused = False
        self._pause_ack = threading.Event()
        self._resume = threading.Event()
        # Reset handshake: the web side sets `reset_requested`, waits on `_reset_done`.
        self.reset_requested = False
        self._reset_done = threading.Event()

    # ---- thread ------------------------------------------------------------------------------
    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, name="live-loop", daemon=True)
        self.thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        self.stop_event.set()
        self._resume.set()
        if self.thread:
            self.thread.join(timeout)

    def _run(self) -> None:
        trace = None
        pipe = None
        try:
            if self.out_dir is not None:
                self.out_dir.mkdir(parents=True, exist_ok=True)
                trace = (self.out_dir / "trace.jsonl").open("w", encoding="utf-8", newline="\n")
            while True:
                pipe = self.make_pipeline()
                if getattr(pipe, "ckpt_info", None):
                    import reward_label
                    label = pipe.ckpt_info["label"]
                    self.model_info = {"rewardLabel": label, "provisional": not reward_label.is_aligned(label),
                                       "modelFile": Path(pipe.ckpt_info["path"]).name}
                with self.lock:
                    self.available = {m: m in pipe.controllers for m in MODES}
                    if self.mode not in pipe.controllers:
                        self.mode = pipe.controllers[0]
                pipe.set_mode(self.mode)
                pipe.pending_mode = None
                pipe.mode = self.mode
                pipe.open()
                pipe.start_episode(f"live-loop-{self.loop_index}")
                if self._loop(pipe, trace) != "reset":
                    break
                # Reset from the UI: a fresh pipeline (model, tracker, governor, clips at 0:00).
                try:
                    pipe.close()
                except Exception:
                    pass
                pipe = None
                self._clear_session()
        except Exception as exc:  # the server stays up and reports it
            with self.lock:
                self.state = "error"
                self.error = f"{type(exc).__name__}: {exc}"
                self.errors.append({"at": now_iso(), "error": self.error, "trace": traceback.format_exc()[-2000:]})
            self._emit({"type": "status", "state": "error", "error": self.error})
            self.ready.set()
        finally:
            if trace:
                trace.close()
            try:
                if pipe is not None:
                    pipe.close()
            except Exception:
                pass
            if self.state != "error":
                self.state = "stopped"

    def _loop(self, pipe, trace) -> None:
        frame_dt = 1.0 / self.fps
        step_dt = self.stride * frame_dt
        wall0 = time.monotonic()
        first = True
        consecutive_errors = 0
        while not self.stop_event.is_set():
            if self.reset_requested:
                return "reset"
            t0 = time.perf_counter()
            loop_wall = (time.monotonic() - wall0) * self.speed   # where the clip should be now
            if pipe.prev_clock is not None:
                lag = loop_wall - (pipe.prev_clock + step_dt)
                if lag > step_dt:                           # more than a step behind: drop frames
                    n = int(lag / frame_dt)
                    pipe.skip_frames(n)
                    self.dropped_frames += n
            packets = pipe.adapter.read_frame_packets()
            eof = any(p is None for p in packets.values())
            clock = None if eof else float(np.mean([p.timestamp_s for p in packets.values()]))
            if eof or clock >= self.clip_s - 1e-9:
                self._restart(pipe)
                wall0 += self.clip_s / self.speed
                continue
            ahead = clock - (time.monotonic() - wall0) * self.speed
            if ahead > 0 and self.stop_event.wait(ahead / self.speed):
                break
            if self.pause_requested:
                wall0 += self._hold()        # the paused time does not count as clip time
                if self.stop_event.is_set():
                    break
                if self.reset_requested:
                    return "reset"
            self._apply_switch_request(pipe)
            try:
                row = pipe.step(packets, t0)
                consecutive_errors = 0
            except Exception as exc:  # one bad frame must not stop the junction
                consecutive_errors += 1
                with self.lock:
                    self.errors.append({"at": now_iso(), "clipT": clock, "error": f"{type(exc).__name__}: {exc}"})
                    self.errors = self.errors[-200:]
                if consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                    raise
                continue
            if row is None:
                self._restart(pipe)
                continue
            if trace:
                trace.write(json.dumps({**row, "loop": self.loop_index, "wall": round(time.time(), 3)}) + "\n")
                if self.steps % 30 == 0:
                    trace.flush()
            self._on_row(pipe, row, first)
            first = False

    def _hold(self) -> float:
        """Paused: wait here (before the next step) until resume() or stop(); returns the seconds held."""
        held_from = time.monotonic()
        with self.lock:
            self.paused = True
            clip_t = self.clip_t
        self._emit({"type": "paused", "paused": True, "clipT": clip_t})
        self._pause_ack.set()
        while self.pause_requested and not self.reset_requested and not self.stop_event.is_set():
            self._resume.wait(0.5)
        self._resume.clear()
        with self.lock:
            self.paused = False
        self._emit({"type": "paused", "paused": False, "clipT": clip_t})
        self._pause_ack.set()
        return time.monotonic() - held_from

    def _restart(self, pipe) -> None:
        with self.lock:
            self.loop_index += 1
            self.loop_start = len(self.rows)
            self.series = {m: [] for m in MODES}
            self._bin = None
            self.timeline.restart(self.clip_s)
        pipe.restart_clip(f"live-loop-{self.loop_index}", self.clip_s)
        self._emit({"type": "loop", "loop": self.loop_index, "clipS": self.clip_s})
        for d in self.timeline.all_ui():
            self._emit(d)

    def _apply_switch_request(self, pipe) -> None:
        with self.lock:
            target = self.switch_to
            if target is None or self.switch_phase is not None:
                return
            self.switch_phase = "requested"
        pipe.set_mode(target)

    # ---- one row -----------------------------------------------------------------------------
    def _on_row(self, pipe, row: dict, first: bool) -> None:
        msgs = []
        with self.lock:
            self.steps += 1
            self.latencies.append(row["latency_ms"])
            self.latencies = self.latencies[-600:]
            prev_t = self.clip_t
            self.clip_t = row["t_s"]
            if not first:
                self.session_s += max(0.0, self.clip_t - prev_t) if self.clip_t >= prev_t else self.clip_t
            c = compact(row, self.loop_index, self.session_s)
            self.rows.append(c)
            if len(self.rows) > SESSION_ROWS_MAX:
                cut = len(self.rows) - SESSION_ROWS_MAX
                self.rows = self.rows[cut:]
                self.loop_start = max(0, self.loop_start - cut)
            if first:
                greens = [a for a in ARMS if row["aspects_observed"][a] == "green"]
                phase = next((p for p, arms in pipe.topology["phase_green_arms"].items()
                              if sorted(arms) == sorted(greens)), None)
                self.timeline.start(greens, phase, c)
            changed = self.timeline.on_row(c, pipe.next_decision_t)
            msgs += changed
            if row["decision_point"]:
                self.decisions_total += 1
                self.decision_wall.append(time.time())
                self.decision_wall = self.decision_wall[-100:]
                if row["decision"].get("error"):
                    self.errors.append({"at": now_iso(), "clipT": row["t_s"], "error": row["decision"]["error"]})
            msgs += self._series(c)
            # Mode switch: the decision row starts the clearance; the next green ends it.
            if self.switch_phase == "requested" and row["decision_point"] and row["mode"] == self.switch_to:
                self.switch_phase = "clearing"
            elif self.switch_phase == "clearing" and row["signal_mode"] == "green":
                frm, to = self.mode, self.switch_to
                self.mode = to
                self.history.insert(0, {"at": now_iso(), "from": frm, "to": to, "source": "switched from the UI"})
                self.switch_to, self.switch_phase = None, None
                self.switch_done.set()
                msgs.append({"type": "mode", "mode": to})
            msgs.append({"type": "clock", "clipT": self.clip_t, "loop": self.loop_index, "mode": self.mode,
                         "signal": row["signal_mode"]})
            if self.state == "starting":
                self.state = "running"
                msgs.append({"type": "status", "state": "running"})
                self._reset_done.set()
        self.ready.set()
        for m in msgs:
            self._emit(m)

    def _series(self, c: dict) -> list[dict]:
        """Close the 5 s series bin when the clock leaves it (convert.series_point, per mode)."""
        t_bin = float(int(c["t_s"] // SERIES_STEP_S) * SERIES_STEP_S)
        out = []
        b = self._bin
        if b is not None and (b["t"] != t_bin):
            for mode, sel in b["rows"].items():
                if sel:
                    point = convert.series_point(sel, b["t"])
                    self.series[mode].append(point)
                    out.append({"type": "series", "mode": mode, "point": point})
            b = None
        if b is None:
            b = self._bin = {"t": t_bin, "rows": {m: [] for m in MODES}}
        b["rows"][c["mode"]].append(c)
        return out

    # ---- web side ------------------------------------------------------------------------------
    def subscribe(self) -> tuple[asyncio.Queue, list[dict]]:
        """A queue for pushes, and what a new client needs first (hello + this loop's decisions)."""
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue(maxsize=2000)
        with self.lock:
            self.subscribers.add((loop, q))
            first = [{"type": "hello", **self._live_locked()}, *self.timeline.all_ui()]
            first += [{"type": "series", "mode": m, "point": p} for m in MODES for p in self.series[m]]
        return q, first

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self.lock:
            self.subscribers = {(lp, qq) for lp, qq in self.subscribers if qq is not q}

    def _emit(self, msg: dict) -> None:
        for loop, q in list(self.subscribers):
            try:
                loop.call_soon_threadsafe(_put, q, msg)
            except RuntimeError:  # that client's event loop is gone
                self.subscribers.discard((loop, q))

    def request_mode(self, mode: str, timeout: float = 30.0) -> str:
        """Blocking: switch mode, return once the clearance is done and the new green runs."""
        if mode not in MODES or not self.available.get(mode):
            raise ValueError(f"mode {mode!r} is not available")
        with self.lock:
            if mode == self.mode and self.switch_to is None:
                return mode
            if self.pause_requested:
                raise RuntimeError("the live loop is paused: resume it before switching mode")
            if self.switch_to is not None and self.switch_to != mode:
                raise RuntimeError(f"a switch to {self.switch_to} is in progress")
            self.switch_to = mode
            self.switch_done.clear()
        # A pause during the clearance freezes it too: only running time counts against the timeout.
        left = timeout
        while not self.switch_done.wait(0.25):
            if not self.paused:
                left -= 0.25
            if left <= 0:
                raise TimeoutError(f"mode switch to {mode} did not finish within {timeout:.0f} s")
        return mode

    def pause(self, timeout: float = 15.0) -> dict:
        """Blocking: hold the live loop; returns once it has stopped (clip time frozen)."""
        with self.lock:
            if self.state != "running":
                raise RuntimeError(f"the live loop is {self.state}, not running")
            if self.pause_requested:
                return self._live_locked()
            self.pause_requested = True
            self._pause_ack.clear()
        if not self._pause_ack.wait(timeout):
            raise TimeoutError(f"the live loop did not pause within {timeout:.0f} s")
        return self.live()

    def resume(self, timeout: float = 5.0) -> dict:
        """Release a pause; returns once the loop is running again."""
        with self.lock:
            if not self.pause_requested:
                return self._live_locked()
            self.pause_requested = False
            self._pause_ack.clear()
        self._resume.set()
        if not self._pause_ack.wait(timeout):
            raise TimeoutError(f"the live loop did not resume within {timeout:.0f} s")
        return self.live()

    def reset(self, timeout: float = 120.0) -> dict:
        """Blocking: restart the model and the clips from 0:00 (same mode); returns once it runs again."""
        with self.lock:
            if self.state not in ("starting", "running"):
                raise RuntimeError(f"the live loop is {self.state}")
            if self.switch_to is not None:
                raise RuntimeError("a mode switch is in progress: try again in a few seconds")
            self._reset_done.clear()
            self.reset_requested = True
        self._resume.set()                    # a paused loop wakes up and resets
        if not self._reset_done.wait(timeout):
            raise TimeoutError(f"the live loop did not restart within {timeout:.0f} s")
        return self.live()

    def _clear_session(self) -> None:
        with self.lock:
            self.loop_index += 1
            self.clip_t = 0.0
            self.session_s = 0.0
            self.rows = []
            self.loop_start = 0
            self.timeline = LiveTimeline(float(self.cfg["yellow_s"]), float(self.cfg["all_red_s"]))
            self.series = {m: [] for m in MODES}
            self._bin = None
            self.decisions_total = 0
            self.decision_wall = []
            self.steps = 0
            self.dropped_frames = 0
            self.latencies = []
            self.pause_requested = False
            self.paused = False
            self.state = "starting"
            self.started_at = now_iso()
            self.history.insert(0, {"at": self.started_at, "to": self.mode, "source": "restarted from the UI"})
            self.reset_requested = False
        self._resume.clear()
        self._emit({"type": "reset", "clipS": self.clip_s})

    def _live_locked(self) -> dict:
        recent = [t for t in self.decision_wall if t >= time.time() - 120]
        return {"state": self.state, "error": self.error, "mode": self.mode, "loop": self.loop_index,
                "clipT": self.clip_t, "clipS": self.clip_s, "sessionS": round(self.session_s, 1),
                "startedAt": self.started_at, "steps": self.steps, "decisions": self.decisions_total,
                "decisionsLast2Min": len(recent), "droppedFrames": self.dropped_frames,
                "switching": self.switch_to, "paused": self.paused, "errors": len(self.errors),
                "latencyMs": self._latency_locked(), "perceptionHz": self._hz_locked()}

    def _latency_locked(self) -> dict | None:
        lat = np.asarray(self.latencies, dtype=float)
        if not lat.size:
            return None
        return {"mean": round(float(lat.mean()), 1), "p50": round(float(np.percentile(lat, 50)), 1),
                "p95": round(float(np.percentile(lat, 95)), 1), "max": round(float(lat.max()), 1)}

    def _hz_locked(self) -> float | None:
        loop_rows = self.rows[self.loop_start:]
        if len(loop_rows) < 2 or loop_rows[-1]["t_s"] <= loop_rows[0]["t_s"]:
            return None
        return round((len(loop_rows) - 1) / (loop_rows[-1]["t_s"] - loop_rows[0]["t_s"]), 2)

    def live(self) -> dict:
        with self.lock:
            return self._live_locked()

    def loop_rows(self) -> list[dict]:
        with self.lock:
            return list(self.rows[self.loop_start:])

    def session_rows(self) -> list[dict]:
        with self.lock:
            return list(self.rows)

    def ui_decisions(self) -> list[dict]:
        with self.lock:
            return self.timeline.all_ui()

    def series_snapshot(self) -> dict:
        with self.lock:
            return {m: list(v) for m, v in self.series.items()}

    def latency(self) -> dict | None:
        with self.lock:
            return self._latency_locked()

    def observed(self) -> dict:
        info = self.model_info
        return live_metrics.observed(self.loop_rows(), self.cfg, self.latency(),
                                     bool(info.get("provisional", False)), info.get("rewardLabel"))

    def metrics(self, range_: str) -> dict:
        rows = self.loop_rows() if range_ == "clip" else self.session_rows()
        decisions = {"ppo": [], "roundRobin": []}
        for d in self.ui_decisions():
            src = d.get("source", "")
            if src.startswith("ppo"):
                decisions["ppo"].append(d)
            elif src.startswith("round_robin"):
                decisions["roundRobin"].append(d)
        horizon = (rows[-1]["t_s"] if range_ == "clip" else rows[-1]["session_s"]) if rows else 0.0
        return live_metrics.metrics(rows, range_, horizon, decisions, self.latency())


def _put(q: asyncio.Queue, msg: dict) -> None:
    try:
        q.put_nowait(msg)
    except asyncio.QueueFull:  # a stalled client: drop its oldest message
        q.get_nowait()
        q.put_nowait(msg)
