"""Live server tests: endpoint shapes, Decision messages, mode switching, clearance, loops.

No video, no YOLO, no torch. FakePipeline is the real pipeline.Pipeline (its SignalProgram
interlock, mode switching, live round robin and per-step row building) with two things
replaced: the video adapter (synthetic frames and perception) and the PPO / LQF choice
(a fixed phase sequence in their decision formats). The engine runs at 60x real time,
through the same wall-clock pacing and frame dropping as live.

Also writes src/data/api/__fixtures__/live_messages.json, the sample the frontend's
contract test (src/data/api/contract.test.ts) checks against src/data/types.ts.
"""
from __future__ import annotations

import copy
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

BRIDGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BRIDGE))
sys.dont_write_bytecode = True  # engine/ must stay byte-identical to ENGINE_SOURCE.md
import bridge_common as bc  # noqa: E402

CFG = bc.load_config()
sys.path.insert(0, str(bc.engine_app(CFG)))

from fastapi.testclient import TestClient  # noqa: E402

import pipeline  # noqa: E402
from server.app import create_app  # noqa: E402
from server.live import LiveEngine  # noqa: E402

FIXTURE = bc.UI_ROOT / "src" / "data" / "api" / "__fixtures__" / "live_messages.json"
CLIP_S = 120.0
SPEED = 60.0
ARMS = ("West", "East", "South")
CAMS = {"road_north": "North", "road_east": "East", "road_south": "South", "road_west": "West"}
PPO_SEQUENCE = ("NS-protected", "EW-protected", "EW-through", "EW-through")


class FakeStream:
    def __init__(self, owner):
        self.owner = owner
        self._eof = False
        self.capture = SimpleNamespace(grab=self._grab)

    def _grab(self):
        self.owner.frame += 1 / len(CAMS)  # one grab per camera = one source frame
        return True


class FakeAdapter:
    """Synthetic frames at 30 fps (stride 5) and a deterministic perception result."""

    def __init__(self, stride: int):
        self.stride = stride
        self.frame = 0.0
        self.streams = {c: FakeStream(self) for c in CAMS}
        self.extractor = SimpleNamespace(_last_green_time={})

    def reset(self, _episode_id):
        self.frame = 0.0

    def close(self):
        pass

    def read_frame_packets(self):
        t = round(self.frame) / 30.0
        self.frame = round(self.frame) + self.stride
        return {c: SimpleNamespace(timestamp_s=t) for c in CAMS}

    def observe(self, *, frame_packets, **_kw):
        t = next(iter(frame_packets.values())).timestamp_s
        k = int(t * 6)
        approaches = [SimpleNamespace(approach_name=a, queue_length=0.05 * ((k + i) % 7),
                                      vehicle_density=0.1, time_since_last_green=0.0)
                      for i, a in enumerate(("North", *ARMS))]
        per_cam = {c: {"detections": (k + i) % 5, "vehicle_records": (k + i) % 4,
                       "vehicle_record_ids": [f"{c}-{(k // 30) + j}" for j in range((k + i) % 3)]}
                   for i, c in enumerate(CAMS)}
        return {"eof": False, "state": SimpleNamespace(approaches=approaches), "vector": np.zeros(131),
                "diagnostics": {"per_camera": per_cam, "latency_ms": 1.0}}


class FakePipeline(pipeline.Pipeline):
    def __init__(self, cfg, mode="ppo"):
        self.cfg, self.app, self.run_dir = cfg, None, None
        self.mode = mode
        self.controllers = pipeline.MODES
        self.rr_source = "cycle"
        self.live = True
        self.replay = {"adjacency": [[0, 0, 0, 0], [0, 0, 1, 1], [0, 1, 0, 1], [0, 1, 1, 0]],
                       "drive_side": "left", "roads": [{"id": c, "approach": a} for c, a in CAMS.items()],
                       "signal": {"min_green_s": 0, "max_green_s": 100000, "yellow_s": 3, "all_red_s": 2}}
        self.replay_path = self.calib = None
        self._init(None, None)
        self.ckpt_info = None
        self.k = 0

    def _load_ppo(self, scenario, checkpoint):
        pass

    def open(self):
        self.adapter = FakeAdapter(int(self.cfg["perception_stride"]))
        return self.adapter

    def _decide(self, result, state, aspects, clock, switching):
        if self.mode == "round_robin":
            return super()._decide(result, state, aspects, clock, switching)
        current = self._current()
        name = PPO_SEQUENCE[self.k % len(PPO_SEQUENCE)]
        self.k += 1
        phase = pipeline.PHASE_NAMES.index(name)
        error = self._apply(phase, self.service_mask, clock, switching)
        common = {"current_phase": current, "phase_green_arms": self.phase_arms[name],
                  "switch": switching or name != current, "error": error}
        if self.mode == "ppo":
            return {"controller": "ppo", "proposed_action": [phase, 1], "proposed_phase": name,
                    "governed_action": [phase, 1], "governed_phase": name, "override": False,
                    "action_changed": False, "override_rule": None, "requested_duration_index": 1,
                    "requested_duration_s": 30.0, "proposed_duration_s": 30.0, "duration_used_for_timing": False,
                    **common}
        arm = self.phase_arms[name][0]
        queues = {a: 0.1 * (a == arm) for a in ARMS}
        return {"controller": "lqf", "phase": name, "winner_arm": arm, "queues_normalised": queues,
                "queues_approx_vehicles": {a: v * 20 for a, v in queues.items()}, "tied_arms": [arm],
                "tie_rule": "longest", "repo_lqf_phase": name, "repo_lqf_scores": {}, **common}


def make_cfg():
    cfg = copy.deepcopy(CFG)
    cfg["video"]["duration_s"] = CLIP_S
    return cfg


@pytest.fixture()
def live(tmp_path):
    cfg = make_cfg()
    engine = LiveEngine(lambda: FakePipeline(cfg), cfg, out_dir=tmp_path / "live", speed=SPEED,
                        model_info={"rewardLabel": "ALIGNED", "provisional": False})
    app = create_app(engine, dist=None)
    with TestClient(app) as client:
        assert engine.ready.wait(10)
        yield client, engine


def wait_for(cond, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


# ------------------------------------------------------------------- types.ts checks
NUM = (int, float)


def is_num(x):
    return isinstance(x, NUM) and not isinstance(x, bool)


def check_arm_record(rec, check=is_num):
    assert set(rec) == {"west", "east", "south"}, rec
    assert all(check(v) for v in rec.values()), rec


def check_decision(d):
    """src/data/types.ts Decision: required fields and types, no unknown fields."""
    allowed = {"t", "arms", "signal", "durationS", "yellowS", "allRedS", "queue", "vehicles", "decisionT",
               "extendedAt", "phase", "proposedPhase", "override", "overrideRule", "requestedDurationS",
               "winnerArm", "lqfQueues", "tieRule", "source"}
    assert "type" not in d
    assert set(d) <= allowed, set(d) - allowed
    assert is_num(d["t"]) and is_num(d["durationS"])
    assert d["signal"] in ("green", "yellow", "red")
    assert d["arms"] and all(a in ("west", "east", "south") for a in d["arms"])
    check_arm_record(d["queue"])
    check_arm_record(d["vehicles"])
    for k in ("yellowS", "allRedS", "requestedDurationS"):
        assert k not in d or is_num(d[k])
    assert d.get("decisionT") is None or is_num(d["decisionT"])
    assert all(is_num(x) for x in d.get("extendedAt", []))
    for k in ("phase", "proposedPhase", "tieRule", "source"):
        assert k not in d or isinstance(d[k], str)
    assert "override" not in d or isinstance(d["override"], bool)
    assert d.get("overrideRule") is None or isinstance(d["overrideRule"], str)
    assert "winnerArm" not in d or d["winnerArm"] in ("west", "east", "south")
    if "lqfQueues" in d:
        check_arm_record(d["lqfQueues"])


def check_status(s):
    assert isinstance(s["piOnline"], bool) and isinstance(s["esp32"], bool) and is_num(s["cameras"])
    assert set(s["failsafe"]) == {"active", "applicable", "reason"}
    assert set(s) <= {"piOnline", "ip", "esp32", "cameras", "camerasLabel", "lastSwitch", "placeholder", "failsafe"}
    if "lastSwitch" in s:
        assert set(s["lastSwitch"]) == {"at", "from", "to"}


def check_summary(c):
    assert set(c) == {"avgWaitS", "avgQueue", "throughputPerH", "switchesPerH", "vehiclesDetected", "perArm"}
    assert c["avgWaitS"] is None and c["throughputPerH"] is None  # no definition on open-loop footage
    assert is_num(c["avgQueue"]) and is_num(c["switchesPerH"]) and is_num(c["vehiclesDetected"])
    for arm in c["perArm"].values():
        assert set(arm) == {"throughputPerH", "avgWaitS", "share"}
        assert set(arm["share"]) == {"green", "yellow", "red"}
        total = sum(arm["share"].values())
        assert total == 0 or abs(total - 1) < 0.01


def check_metrics(m, range_):
    assert set(m) == {"range", "horizonS", "ppo", "roundRobin", "queueSeries", "decisions"}
    assert m["range"] == range_ and is_num(m["horizonS"])
    check_summary(m["ppo"])
    check_summary(m["roundRobin"])
    for p in m["queueSeries"]:
        assert set(p) == {"t", "ppo", "roundRobin"}
        assert all(v is None or is_num(v) for v in (p["ppo"], p["roundRobin"]))
    for d in m["decisions"]["ppo"] + m["decisions"]["roundRobin"]:
        check_decision(d)


def check_observed_controller(c):
    for k in ("run", "durationS", "decisions", "switches", "switchesPerH", "share", "longestRed", "latencyMs"):
        assert k in c, k
    for arm in ("west", "east", "south"):
        assert set(c["share"][arm]) == {"green", "yellow", "red"}
        assert set(c["longestRed"][arm]) == {"s", "from", "to", "censored"}


# --------------------------------------------------------------------------- tests
def test_endpoint_shapes(live):
    client, engine = live
    assert wait_for(lambda: engine.live()["decisions"] >= 3)
    assert client.get("/api/mode").json() == {"mode": "ppo"}
    assert client.get("/api/modes").json() == {"ppo": True, "lqf": True, "round_robin": True}
    check_status(client.get("/api/status").json())
    hist = client.get("/api/mode/history").json()
    assert hist[0]["to"] == "ppo" and "from" not in hist[0] and hist[0]["source"]
    for r in ("clip", "session"):
        check_metrics(client.get(f"/api/metrics?range={r}").json(), r)
    assert client.get("/api/metrics?range=week").status_code == 422
    live_state = client.get("/api/live").json()
    assert live_state["state"] == "running" and live_state["clipS"] == CLIP_S
    ev = client.get("/api/live/evidence").json()
    obs = ev["observed"]
    for k in ("ppo", "roundRobin", "lqf"):
        check_observed_controller(obs[k])
    assert obs["ppo"]["decisions"] >= 3 and obs["roundRobin"]["decisions"] == 0
    assert obs["lqf"]["caveat"] and obs["roundRobin"]["cycle"]["cycleS"] == 90
    assert set(obs["perception"]) == {"west", "east", "south"}
    assert set(ev["series"]) == {"ppo", "lqf", "round_robin"}
    for p in ev["series"]["ppo"]:
        assert set(p) == {"t", "queue", "queueNormalised", "vehicles"}
    assert client.post("/api/mode", json={"mode": "fixed"}).status_code == 400

    info = client.get("/api/info").json()
    assert info["runInfo"]["decisionIntervalS"] == 30 and info["runInfo"]["clipS"] == CLIP_S
    assert info["cycle"]["cycleS"] == 90 and info["cycle"]["greenS"] == 25
    assert info["runInfo"]["modes"] == {"ppo": True, "lqf": True, "round_robin": True}
    sysinfo = client.get("/api/system").json()
    assert set(sysinfo) == {"device", "cpu", "tempC", "mem", "torch", "live", "latencies", "log"}
    assert sysinfo["device"]["arch"] and sysinfo["device"]["cores"] >= 1
    assert sysinfo["live"]["state"] == "running" and sysinfo["live"]["decisions"] >= 3
    assert len(sysinfo["latencies"]) <= 40
    kinds = {line["kind"] for line in sysinfo["log"]}
    assert "decision" in kinds and "perception" in kinds
    assert all(isinstance(line["t"], (int, float)) and line["text"] for line in sysinfo["log"])


def test_ws_messages_match_types_and_cadence(live):
    client, engine = live
    decisions, others = [], []
    with client.websocket_connect("/ws/decisions") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello" and hello["clipS"] == CLIP_S
        while len({d.get("decisionT") for d in decisions if d.get("decisionT") is not None}) < 3:
            msg = ws.receive_json()
            (others if "type" in msg else decisions).append(msg)
    for d in decisions:
        check_decision(d)
    kinds = {m["type"] for m in others}
    assert "clock" in kinds and "series" in kinds
    # Decisions on the 30 s clip-time cadence.
    rows = [r for r in engine.loop_rows() if r["decision_point"]]
    times = [r["t_s"] for r in rows]
    assert times[0] == 0.0
    assert all(abs((b - a) - 30.0) < 0.5 for a, b in zip(times, times[1:])), times
    # A closed segment: green, then 3 s yellow + 2 s all-red, the next green 5 s after the decision.
    segs = engine.ui_decisions()
    closed = [s for s in segs if s["yellowS"] == 3]
    assert closed
    for a, b in zip(segs, segs[1:]):
        if a["yellowS"] == 3:
            assert abs(a["t"] + a["durationS"] + 5 - b["t"]) < 1e-3
            assert b["decisionT"] == pytest.approx(a["t"] + a["durationS"], abs=1e-3)
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    sample = {"note": "written by bridge/tests/test_server.py; checked by src/data/api/contract.test.ts",
              "hello": hello, "decisions": decisions[:12], "others": others[:6],
              "status": client.get("/api/status").json(), "metrics": client.get("/api/metrics?range=clip").json(),
              "modes": client.get("/api/modes").json(), "history": client.get("/api/mode/history").json(),
              "evidence": client.get("/api/live/evidence").json()}
    for v in sample["history"]:
        v["at"] = "2026-10-22T12:00:00+05:30"
    sample["status"].pop("lastSwitch", None)
    sample["hello"].update(startedAt="2026-10-22T12:00:00+05:30")
    sample["evidence"]["observed"]["generatedAt"] = "2026-10-22T12:00:00+05:30"
    FIXTURE.write_text(json.dumps(sample, indent=1) + "\n", encoding="utf-8", newline="\n")


def test_mode_switch_clears_and_round_robin_cycles(live):
    client, engine = live
    assert wait_for(lambda: engine.live()["clipT"] > 10)
    with client.websocket_connect("/ws/decisions") as ws:
        ws.receive_json()
        r = client.post("/api/mode", json={"mode": "round_robin"})
        assert r.status_code == 200 and r.json() == {"mode": "round_robin"}
        got_mode = False
        for _ in range(5000):
            msg = ws.receive_json()
            if msg.get("type") == "mode":
                got_mode = msg["mode"] == "round_robin"
                break
        assert got_mode
    assert client.get("/api/mode").json() == {"mode": "round_robin"}
    hist = client.get("/api/mode/history").json()
    assert hist[0]["from"] == "ppo" and hist[0]["to"] == "round_robin"
    assert client.get("/api/status").json()["lastSwitch"]["to"] == "round_robin"
    # The switch decision ran yellow 3 s then all-red 2 s, then exactly one arm green.
    assert wait_for(lambda: any(r["decision_point"] and r["mode"] == "round_robin" and r["t_s"] > 0
                                for r in engine.loop_rows()[-5:]) or engine.live()["decisions"] > 12)
    rows = engine.loop_rows()
    i = next(k for k, r in enumerate(rows) if r["mode"] == "round_robin" and r["decision_point"])
    t_switch = rows[i]["t_s"]
    after = [r for r in rows[i:] if r["t_s"] < t_switch + 6.0]
    for r in after:
        dt = r["t_s"] - t_switch
        greens = [a for a, s in r["aspects"].items() if s == "green"]
        yellows = [a for a, s in r["aspects"].items() if s == "yellow"]
        if dt < 3.0 - 1e-6:
            assert r["signal_mode"] == "yellow" and not greens and yellows, r
        elif dt < 5.0 - 1e-6:
            assert r["signal_mode"] == "all_red" and not greens and not yellows, r
        else:
            assert r["signal_mode"] == "green" and len(greens) == 1, r
    # Round robin from then on: one arm at a time, West -> East -> South order, 30 s apart.
    assert wait_for(lambda: sum(1 for r in engine.loop_rows() if r["decision_point"] and r["mode"] == "round_robin")
                    >= 4 or engine.live()["loop"] > 0, timeout=30)
    rr = [r for r in engine.session_rows() if r["decision_point"] and r["mode"] == "round_robin"]
    arms = [r["decision"]["phase_green_arms"][0] for r in rr]
    order = ("West", "East", "South")
    assert all(order[(order.index(a) + 1) % 3] == b for a, b in zip(arms, arms[1:])), arms
    # And back to PPO, also through a clearance.
    assert client.post("/api/mode", json={"mode": "ppo"}).json() == {"mode": "ppo"}
    assert client.get("/api/mode/history").json()[0] == {**client.get("/api/mode/history").json()[0],
                                                          "from": "round_robin", "to": "ppo"}


def test_clip_loops_and_keeps_running(live):
    client, engine = live
    assert wait_for(lambda: engine.live()["loop"] >= 1, timeout=30)
    assert wait_for(lambda: engine.live()["clipT"] > 31, timeout=30)
    rows = engine.loop_rows()
    assert rows[0]["loop"] == engine.live()["loop"] and rows[0]["t_s"] < 1
    # The cadence carries across the restart: the first decision of the new loop is on time.
    decs = [r["t_s"] for r in rows if r["decision_point"]]
    assert decs and decs[0] <= 30.5
    segs = engine.ui_decisions()
    for d in segs:
        check_decision(d)
    assert segs[0]["t"] <= 0  # the segment carried over from the previous loop
    assert engine.live()["errors"] == 0
    assert (engine.out_dir / "trace.jsonl").stat().st_size > 0


def test_pause_freezes_the_loop_and_resume_continues(live):
    client, engine = live
    assert wait_for(lambda: engine.live()["clipT"] > 20)
    with client.websocket_connect("/ws/decisions") as ws:
        assert ws.receive_json()["type"] == "hello"
        r = client.post("/api/pause")
        assert r.status_code == 200 and r.json()["paused"] is True
        for _ in range(5000):
            msg = ws.receive_json()
            if msg.get("type") == "paused":
                assert msg["paused"] is True
                break
        else:
            pytest.fail("no paused message")
    frozen = engine.live()
    rows_before = len(engine.session_rows())
    time.sleep(1.0)  # 60 s of clip time at this speed
    after = engine.live()
    assert after["clipT"] == frozen["clipT"] and after["steps"] == frozen["steps"]
    assert len(engine.session_rows()) == rows_before
    assert client.get("/api/live").json()["paused"] is True
    assert client.post("/api/pause").json()["paused"] is True  # idempotent
    assert client.post("/api/mode", json={"mode": "lqf"}).status_code == 409

    r = client.post("/api/resume")
    assert r.status_code == 200 and r.json()["paused"] is False
    assert wait_for(lambda: len(engine.session_rows()) > rows_before + 5)
    nxt = engine.session_rows()[rows_before]
    # The loop carries on from the same frame: the next row is one perception step later
    # (a catch-up after the paused wall time would have dropped ~60 s of frames here).
    assert 0 < nxt["t_s"] - frozen["clipT"] < 0.5, (frozen["clipT"], nxt["t_s"])
    # The 30 s decision cadence runs straight through the pause.
    assert wait_for(lambda: engine.live()["clipT"] > frozen["clipT"] + 35)
    times = [r["t_s"] for r in engine.loop_rows() if r["decision_point"]]
    assert all(abs((b - a) - 30.0) < 0.5 for a, b in zip(times, times[1:])), times
    assert client.post("/api/resume").json()["paused"] is False  # idempotent


def test_reset_restarts_the_model_from_zero(live):
    client, engine = live
    assert wait_for(lambda: engine.live()["clipT"] > 40 and engine.live()["decisions"] >= 2)
    loop_before = engine.live()["loop"]
    with client.websocket_connect("/ws/decisions") as ws:
        assert ws.receive_json()["type"] == "hello"
        r = client.post("/api/reset")
        assert r.status_code == 200 and r.json()["state"] == "running"
        for _ in range(5000):
            if ws.receive_json().get("type") == "reset":
                break
        else:
            pytest.fail("no reset message")
    after = engine.live()
    assert after["loop"] > loop_before and after["clipT"] < 30
    assert after["mode"] == "ppo" and after["errors"] == 0
    assert engine.history[0]["source"] == "restarted from the UI"
    assert all(r["session_s"] < 30 for r in engine.session_rows())
    assert wait_for(lambda: engine.live()["decisions"] >= 1)


def test_reset_while_paused(live):
    client, engine = live
    assert wait_for(lambda: engine.live()["clipT"] > 10)
    assert client.post("/api/pause").json()["paused"] is True
    r = client.post("/api/reset")
    assert r.status_code == 200
    live_state = r.json()
    assert live_state["paused"] is False and live_state["clipT"] < 30
