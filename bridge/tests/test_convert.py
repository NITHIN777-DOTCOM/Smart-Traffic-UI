"""Converter / timing tests on synthetic traces (no torch, no PPO code, no video)."""
from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_common as bc  # noqa: E402
import convert  # noqa: E402
import reward_label  # noqa: E402

DT = 1 / 6


def _row(t, aspects, decision=None, det=(3, 2, 1), q=(0.1, 0.05, 0.0)):
    arms = bc.ARMS
    return {
        "t_s": round(t, 4),
        "aspects": dict(aspects),
        "green_arms": [a for a in arms if aspects[a] == "green"],
        "vehicles": {"detections": dict(zip(arms, det)), "tracked_records": dict(zip(arms, det)),
                     "unique_tracks_so_far": dict(zip(arms, det))},
        "queue": {"normalised": dict(zip(arms, q)), "approx_vehicles": {a: v * 20 for a, v in zip(arms, q)}},
        "decision_point": decision is not None,
        "decision": decision,
    }


def _ppo_dec(t, proposed, governed, current, switch, arms, dur=30.0, override=False, rule=None):
    return {"controller": "ppo", "current_phase": current, "proposed_action": [0, 1],
            "proposed_phase": proposed, "governed_action": [0, 1], "governed_phase": governed,
            "phase_green_arms": arms, "switch": switch, "override": override,
            "action_changed": override, "override_rule": rule, "requested_duration_index": 1,
            "requested_duration_s": dur, "proposed_duration_s": dur,
            "duration_used_for_timing": False, "error": None}


PLAN = [  # (t, governed phase, green arms, switch)
    (0.0, "EW-protected", ["West"], False),
    (30.0, "EW-through", ["East", "West"], True),
    (60.0, "EW-through", ["East", "West"], False),
    (90.0, "NS-through", ["South"], True),
]


def ppo_trace(clip_s=120.0):
    """Trace following the bridge cadence for PLAN."""
    def aspects_at(t):
        a = {"West": "green", "East": "red", "South": "red"}
        if 30 <= t < 33:
            a = {"West": "yellow", "East": "red", "South": "red"}
        elif 33 <= t < 35:
            a = {"West": "red", "East": "red", "South": "red"}
        elif 35 <= t < 90:
            a = {"West": "green", "East": "green", "South": "red"}
        elif 90 <= t < 93:
            a = {"West": "yellow", "East": "yellow", "South": "red"}
        elif 93 <= t < 95:
            a = {"West": "red", "East": "red", "South": "red"}
        elif t >= 95:
            a = {"West": "red", "East": "red", "South": "green"}
        return a
    rows, current = [], "EW-protected"
    n = int(round(clip_s / DT))
    plan = {p[0]: p for p in PLAN}
    for i in range(n):
        t = i * DT
        dec = None
        key = round(t, 6)
        if key in plan:
            _, phase, arms, switch = plan[key]
            dec = _ppo_dec(t, phase, phase, current, switch, arms,
                           override=(key == 60.0), rule=("rule2_near_equal_tiebreak" if key == 60.0 else None))
            current = phase
        rows.append(_row(t, aspects_at(t), dec))
    return rows


def write_run(tmp: Path, name: str, rows, manifest):
    d = tmp / name
    d.mkdir(parents=True)
    with open(d / "trace.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    (d / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return d


def manifest(mode, until, label="OLD"):
    return {
        "mode": mode, "created_at": "2026-01-01T00:00:00+05:30",
        "clip": {"processed_until_s": until, "reached_eof": False},
        "checkpoint": {"path": "C:/x/ppo_normal_mlp_best.pth", "sha256": "ab" * 32, "reward_label": label},
        "ppo_repo": {"commit": "deadbeef"}, "calibration_status": "uncalibrated",
        "cadence": {"decision_interval_s": 30.0},
        "controller": {"governor": "enabled", "legal_mask": "enabled", "untrained_inputs": "neutralize"},
        "initial_signal": {"green_at_t0": ["West"]},
        "topology": {"phase_green_arms": {"NS-through": ["South"], "NS-protected": ["South"],
                                          "EW-through": ["East", "West"], "EW-protected": ["West"]}},
        "unique_tracks": {"West": 10, "East": 7, "South": 4},
        "latency_ms": {"mean": 100.0},
        "config": {"replay": {
            "adjacency": [[0, 0, 0, 0], [0, 0, 1, 1], [0, 1, 0, 1], [0, 1, 1, 0]],
            "roads": [{"approach": a} for a in ("North", "East", "South", "West")]}},
        "overrides": [{"field": "manifest runner_contract.decision_cadence", "stored": "phase-end",
                       "used": "fixed 30 s"}],
    }


# ----------------------------------------------------------------------------- tests
def test_assumed_cycle_one_arm_at_a_time():
    for t in [x * 0.5 for x in range(0, 1200)]:
        a = bc.assumed_aspects(t)
        assert sum(v != "red" for v in a.values()) <= 1
    assert bc.assumed_aspects(0)["West"] == "green"
    assert bc.assumed_aspects(26)["West"] == "yellow"
    assert all(v == "red" for v in bc.assumed_aspects(29).values())
    assert bc.assumed_aspects(30)["East"] == "green"
    assert bc.assumed_aspects(60)["South"] == "green"
    assert bc.assumed_aspects(90)["West"] == "green"


def test_csv_rows_and_lookup(tmp_path):
    sys.path.insert(0, str(Path(bc.BRIDGE_DIR / "scripts")))
    import prepare_media
    p = tmp_path / "a.csv"
    n = prepare_media.write_csv(p, 600)
    assert n == 121
    with open(p, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert rows[0] == {"t_s": "0", "west": "green", "east": "red", "south": "red", "note": "assumed"}
    assert {r["note"] for r in rows} == {"assumed"}
    parsed = bc.read_assumed_csv(p)
    for t in [0, 12.5, 25.1, 27.9, 28.0, 29.9, 30, 61, 88, 89.5, 90, 599]:
        assert bc.csv_aspects(parsed, t) == bc.assumed_aspects(t), t


def test_last_green_seed():
    assert bc.assumed_last_green_end("East", 0.0) == -35.0   # East green -60..-35
    assert bc.assumed_last_green_end("South", 0.0) == -5.0   # South green -30..-5
    assert bc.assumed_last_green_end("West", 10.0) == 10.0   # currently green


def test_ppo_segments_follow_cadence():
    rows = ppo_trace()
    decs = [r for r in rows if r["decision_point"]]
    segs = convert.signal_segments(decs, 120.0, ["west"], "EW-protected", 3.0, 2.0)
    got = [(s["t"], s["arms"], s["durationS"], s["yellowS"], s["allRedS"]) for s in segs]
    assert got == [
        (0.0, ["west"], 30.0, 3.0, 2.0),
        (35.0, ["west", "east"], 55.0, 3.0, 2.0),
        (95.0, ["south"], 25.0, 0.0, 0.0),
    ]
    assert segs[0]["extendedAt"] == [0.0]
    assert segs[1]["extendedAt"] == [60.0]


def test_segments_agree_with_trace_aspects():
    rows = ppo_trace()
    decs = [r for r in rows if r["decision_point"]]
    segs = convert.signal_segments(decs, 120.0, ["west"], "EW-protected", 3.0, 2.0)
    for r in rows:
        t = r["t_s"]
        seg = [s for s in segs if s["t"] <= t + 1e-6][-1]
        e = t - seg["t"]
        for arm in bc.ARMS:
            want = "red"
            if arm.lower() in seg["arms"]:
                want = "green" if e < seg["durationS"] else "yellow" if e < seg["durationS"] + 3 else "red"
            assert r["aspects"][arm] == want, (t, arm)


def test_round_robin_segments():
    segs = convert.round_robin_segments(600.0)
    assert len(segs) == 20
    assert [s["arms"][0] for s in segs[:4]] == ["west", "east", "south", "west"]
    assert segs[1]["t"] == 30 and segs[1]["durationS"] == 25


def test_shares_sum_to_one():
    rows = ppo_trace()
    shares = convert.aspect_shares(rows, 120.0)
    for arm, s in shares.items():
        assert abs(sum(s.values()) - 1.0) < 1e-3, arm
    assert shares["south"]["green"] == pytest.approx(25 / 120, abs=0.01)


def test_parse_md_table():
    md = "x\n## Comparison\n\n| Controller | Queue |\n|---|---:|\n| a | 1.5 |\n| b | **2.0** |\n\nend"
    rows = convert.parse_md_table(md, "## Comparison")
    assert rows == [{"Controller": "a", "Queue": "1.5"}, {"Controller": "b", "Queue": "**2.0**"}]
    assert convert._num("**2.0**") == 2.0
    assert convert._num("314.4 (310.1, 318.2)") == 314.4


def test_reward_label():
    assert reward_label.classify(dict(reward_label.ALIGNED_REWARD))["label"] == "ALIGNED"
    old = dict(reward_label.ALIGNED_REWARD, emergency_weight=20.0)
    info = reward_label.classify(old)
    assert info["label"] == "OLD" and "emergency_weight" in info["mismatches"]
    assert reward_label.classify(None)["label"] == "OLD"
    high = reward_label.classify(dict(reward_label.ALIGNED_REWARD, queue_scale=2.5))
    assert high["label"] == "ALIGNED (high-demand)" and high["reward_file"] == "configs/reward_high_demand.yaml"
    assert reward_label.is_aligned(high["label"]) and not reward_label.is_aligned("OLD")
    # Any other queue_scale is neither variant.
    assert reward_label.classify(dict(reward_label.ALIGNED_REWARD, queue_scale=3.0))["label"] == "OLD"


def test_build_end_to_end(tmp_path, monkeypatch):
    rows = ppo_trace()
    rr_rows = [_row(i * DT, bc.assumed_aspects(i * DT),
                    {"controller": "assumed_round_robin", "green_arms": []} if (i * DT) % 30 < 1e-6 else None)
               for i in range(int(round(120 / DT)))]
    p = write_run(tmp_path, "ppo_20260101_000000", rows, manifest("ppo", 120 - DT))
    r = write_run(tmp_path, "round_robin_20260101_000000", rr_rows, manifest("round_robin", 120 - DT))
    monkeypatch.setattr(convert, "simulation_metrics", lambda *a, **k: {"label": "Simulation (SUMO)", "rows": []})
    cfg = {"video": {"duration_s": 120}, "yellow_s": 3, "all_red_s": 2, "node_id": "J1"}
    files = convert.build(cfg, p, r)
    tl = files["ppo_timeline.json"]["timeline"]
    assert [d["arms"] for d in tl] == [["west"], ["west", "east"], ["south"]]
    assert tl[1]["override"] is False and tl[1]["phase"] == "EW-through"
    obs = files["observed_metrics.json"]
    assert obs["label"] == "Observed on Chennai footage"
    assert obs["ppo"]["decisions"] == 4 and obs["ppo"]["switches"] == 2
    assert obs["ppo"]["governorOverrides"] == 1
    assert obs["ppo"]["governorRules"] == {"rule2_near_equal_tiebreak": 1}
    assert obs["ppo"]["durationRequestsS"] == {"30": 4}
    assert obs["roundRobin"]["switches"] == 3
    assert obs["roundRobin"]["signalTiming"].startswith("Assumed signal timing")
    info = files["run_info.json"]
    assert info["rewardLabel"] == "OLD" and info["provisional"] is True
    assert info["provisionalLabel"] == "Provisional — old-reward model"
    assert info["calibration"] == "uncalibrated"
    rr = files["round_robin_timeline.json"]
    assert rr["signalTiming"].startswith("Assumed signal timing")
    assert [d["arms"][0] for d in rr["timeline"]] == ["west", "east", "south", "west"]
    assert info["modelFile"] == "ppo_normal_mlp_best.pth" and "modelPath" not in info
    assert info["generatedAt"] == "2026-01-01T00:00:00+05:30"
    # aligned checkpoints (both variants) -> not provisional
    for i, label in enumerate(("ALIGNED", "ALIGNED (high-demand)")):
        p2 = write_run(tmp_path, f"ppo_2026010{i + 2}_000000", rows, manifest("ppo", 120 - DT, label=label))
        assert convert.build(cfg, p2, r)["run_info.json"]["provisional"] is False
    # Same inputs -> identical output (no wall clock anywhere).
    assert json.dumps(convert.build(cfg, p, r)) == json.dumps(convert.build(cfg, p, r))


def test_model_display():
    dep = {"checkpoint_from_manifest": True}
    assert (convert.model_display("ppo_rush_hour_mlp_aligned_rand_101_final.pth", "ALIGNED", dep)
            == "ppo_rush_hour_mlp_aligned_rand_101_final (aligned reward, deployment manifest)")
    assert convert.model_display("x.pth", "ALIGNED (high-demand)", dep) == "x (aligned reward, high-demand, deployment manifest)"
    assert convert.model_display("x.pth", "OLD", None) == "x (old reward, hand-picked checkpoint)"


def test_no_local_paths_guard():
    convert.assert_no_local_paths({"a.json": {"modelFile": "x.pth", "src": "smart_traffic_ppo/x.md"}})
    for bad in ("C:\\Users\\Juju\\x.pth", "C:/x/y", "/home/u/x"):
        with pytest.raises(SystemExit):
            convert.assert_no_local_paths({"a.json": {"p": bad}})


def test_ci_helpers():
    assert convert._ci("474.7 (465.5, 484.5)") == {"mean": 474.7, "lo": 465.5, "hi": 484.5}
    assert convert._ci("0.08 (0.08, 0.08)")["hi"] == 0.08
    assert convert._old_new("474.7 → 533.5") == (474.7, 533.5)
    assert convert._old_new("— → 591.1") == (None, 591.1)
    assert convert._old_new("1.648 → 1.668 (n.s.)") == (1.648, 1.668)
    assert convert._overlap({"lo": 528.2, "hi": 538.6}, {"lo": 526.9, "hi": 534.2})
    assert not convert._overlap({"lo": 1, "hi": 2}, {"lo": 3, "hi": 4})


def test_simulation_wording_against_ppo_repo():
    """Real PPO files at the pinned commit: rush_hour throughput is a tie, never 'beats'/'highest'."""
    cfg = bc.load_config()
    try:
        sim = convert.simulation_metrics(cfg, None)
    except Exception as exc:  # PPO repo or pinned commit not available on this machine
        pytest.skip(f"PPO repo not readable: {exc}")
    text = json.dumps(sim).lower()
    assert "beats" not in text and "highest" not in text
    assert sim["rushHour"]["throughputMatchesLqf"] is True
    assert "matches" in sim["claims"][0]["text"]
    assert len(sim["groundTruth"]["ppoBetterIn"]) == 4
    high = {r["scenario"] for r in sim["retrain"]["rows"] if r["highDemand"]}
    assert high == {"heavy", "video_detrac"}
    assert all(cfg["ppo_commit"][:7] in r["source"] for sec in ("retrain", "crossScenario", "groundTruth")
               for r in sim[sec]["rows"])
    assert all(cfg["ppo_commit"][:7] in r["source"] for r in sim["rushHour"]["rows"])
    assert sim["refinedNote"]
    why = {sl["id"]: sl for sl in sim["whyPpo"]["slides"]}
    assert list(why) == ["throughput", "stranded", "switching", "bottom"]
    assert why["throughput"]["sentence"].startswith("Matches longest-queue-first")
    assert [b["key"] for b in why["throughput"]["bars"]] == ["ppo", "lqf", "fixed"]
    assert why["throughput"]["bars"][2]["ci"] is None                      # no CI in the source: none drawn
    assert [b["key"] for b in why["switching"]["bars"]] == ["ppo", "lqf"]  # no fixed-time switching exists
    assert "4 of 6" in why["stranded"]["sentence"]
    cited = [b["source"] for k in ("throughput", "switching") for b in why[k]["bars"]]
    cited += [g[side]["source"] for g in why["stranded"]["groups"] for side in ("ppo", "lqf")]
    assert all(re.search(r":\d+ @ " + cfg["ppo_commit"][:7], c) for c in cited)
    assert len(why["bottom"]["bullets"]) <= 3 and why["bottom"]["footnote"]
    ref = sim["scenarioReference"]
    assert ref["default"] == "rush_hour"
    assert [s["label"] for s in ref["scenarios"]] == ["Rush hour", "Normal", "Unequal", "Emergency", "Heavy", "Video"]
    rows = {s["scenario"]: [r["key"] for r in s["rows"]] for s in ref["scenarios"]}
    assert rows["rush_hour"] == ["lqf", "ppo", "ppoOld"] and rows["normal"] == ["lqf", "ppo"]
    rh = ref["scenarios"][0]
    assert rh["best"]["halted"] == "ppo" and rh["best"]["entering"] == "lqf" and rh["best"]["done"] is None
    assert all(re.search(r":\d+ @ ", r["source"]) for s in ref["scenarios"] for r in s["rows"])


def test_latest_run_requires_full_clip(tmp_path):
    write_run(tmp_path, "ppo_20260101_000000", [], manifest("ppo", 59.8))
    with pytest.raises(SystemExit):
        convert.latest_run(tmp_path, "ppo", 600, allow_partial=False)
    assert convert.latest_run(tmp_path, "ppo", 600, allow_partial=True).name == "ppo_20260101_000000"
    write_run(tmp_path, "ppo_20260101_010000", [], manifest("ppo", 599.9))
    assert convert.latest_run(tmp_path, "ppo", 600, allow_partial=False).name == "ppo_20260101_010000"


# ----------------------------------------------------------------------------- LQF rule
import lqf  # noqa: E402

PHASES = ("NS-through", "NS-protected", "EW-through", "EW-protected")
PHASE_ARMS = {"NS-through": ["South"], "NS-protected": ["South"], "EW-through": ["East", "West"],
              "EW-protected": ["West"]}
LEGAL = {p: True for p in PHASES}


def _lqf(q, current):
    return lqf.choose(dict(zip(bc.ARMS, q)), current, PHASE_ARMS, LEGAL, PHASES, bc.ARMS)


def test_lqf_longest_arm_wins_and_maps_to_phase():
    assert _lqf((0.2, 0.5, 0.1), "EW-protected")["phase"] == "EW-through"   # East only via EW-through
    assert _lqf((0.1, 0.0, 0.4), "EW-through")["phase"] == "NS-through"     # South -> lower index
    assert _lqf((0.4, 0.0, 0.1), "NS-through")["phase"] == "EW-through"     # West + East served together


def test_lqf_extends_when_longest_arm_already_green():
    r = _lqf((0.1, 0.3, 0.0), "EW-through")
    assert r["extend"] and r["phase"] == "EW-through" and r["winner"] == "East"
    r = _lqf((0.3, 0.0, 0.1), "EW-protected")                                # West green alone stays
    assert r["extend"] and r["phase"] == "EW-protected"


def test_lqf_tie_breaks_are_deterministic():
    assert _lqf((0.0, 0.0, 0.0), "NS-through")["extend"]                     # all empty: keep green
    assert _lqf((0.3, 0.1, 0.3), "NS-through")["winner"] == "South"          # tied arm on green kept
    r = _lqf((0.3, 0.1, 0.3), None)
    assert r["winner"] == "West" and r["tie_rule"].startswith("tie: fixed order")
    assert _lqf((0.30001, 0.1, 0.3), None)["tied"] == ["West", "South"]      # rounded to 4 dp


def _lqf_dec(t, phase, current, switch, arms, winner, q):
    return {"controller": "lqf", "current_phase": current, "phase": phase, "phase_green_arms": arms,
            "switch": switch, "winner_arm": winner, "queues_normalised": dict(zip(bc.ARMS, q)),
            "tied_arms": [winner], "tie_rule": "single longest", "repo_lqf_phase": phase, "error": None}


def test_build_with_lqf_run(tmp_path, monkeypatch):
    monkeypatch.setattr(convert, "simulation_metrics", lambda *a, **k: {"label": "Simulation (SUMO)", "rows": []})
    cfg = {"video": {"duration_s": 120}, "yellow_s": 3, "all_red_s": 2, "node_id": "J1"}
    ppo = write_run(tmp_path, "ppo_20260101_000000", ppo_trace(), manifest("ppo", 120 - DT, label="ALIGNED"))
    rr_rows = [_row(i * DT, bc.assumed_aspects(i * DT), None) for i in range(int(round(120 / DT)))]
    rr = write_run(tmp_path, "round_robin_20260101_000000", rr_rows, manifest("round_robin", 120 - DT))
    plan = {0.0: ("EW-through", ["East", "West"], "East", True, (0.0, 0.35, 0.05)),
            30.0: ("EW-through", ["East", "West"], "East", False, (0.05, 0.2, 0.1)),
            60.0: ("NS-through", ["South"], "South", True, (0.0, 0.05, 0.15)),
            90.0: ("NS-through", ["South"], "South", False, (0.0, 0.0, 0.2))}
    rows = []
    for row in ppo_trace():            # same aspects as the PPO fixture are fine for the converter
        key = round(row["t_s"], 6)
        if key in plan:
            ph, arms, win, sw, q = plan[key]
            row = dict(row, decision=_lqf_dec(key, ph, None, sw, arms, win, q), decision_point=True)
        else:
            row = dict(row, decision=None, decision_point=False)
        rows.append(row)
    m = manifest("lqf", 120 - DT)
    m["created_at"] = "2026-01-02T00:00:00+05:30"
    m["controller"] = {"type": "longest_queue_first", "rule": "bridge/lqf.py"}
    lq = write_run(tmp_path, "lqf_20260102_000000", rows, m)
    files = convert.build(cfg, ppo, rr, lq)
    tl = files["lqf_timeline.json"]
    assert tl["caveat"] == convert.LQF_CAVEAT and tl["intervalS"] == 30.0
    assert [d["arms"] for d in tl["timeline"]] == [["west"], ["west", "east"], ["south"]]
    assert tl["timeline"][1]["winnerArm"] == "east" and tl["timeline"][1]["lqfQueues"]["east"] == 0.35
    obs = files["observed_metrics.json"]["lqf"]
    assert obs["switches"] == 2 and obs["extensions"] == 2 and obs["winnerArms"] == {"east": 2, "south": 2}
    assert set(obs["longestRed"]) == {"west", "east", "south"}
    info = files["run_info.json"]
    assert info["modes"] == {"ppo": True, "lqf": True, "round_robin": True}
    assert info["generatedAt"] == "2026-01-02T00:00:00+05:30"          # newest run, not the wall clock
    assert info["cameras"]["label"] == "3 cameras + 1 empty input (T-junction)"
    assert info["cadenceNote"] == "Manifest: phase-end decisions; this replay uses a fixed 30 s interval."
    assert files["round_robin_timeline.json"]["cycle"]["cycleS"] == 90.0
    # Without an LQF run the mode is marked unavailable, nothing is invented.
    no_lqf = convert.build(cfg, ppo, rr, None)
    assert "lqf_timeline.json" not in no_lqf and no_lqf["run_info.json"]["modes"]["lqf"] is False
    assert no_lqf["observed_metrics.json"]["lqf"] is None


def test_longest_red_spells():
    rows = [{"t_s": t, "aspects": {"West": w, "East": "green", "South": "red"}}
            for t, w in [(0, "green"), (1, "red"), (2, "red"), (3, "yellow"), (4, "red")]]
    lr = convert.longest_red(rows, 5.0)
    assert lr["west"] == {"s": 2, "from": 1, "to": 3, "censored": False}
    assert lr["east"]["s"] == 0.0
    assert lr["south"] == {"s": 5.0, "from": 0, "to": 5.0, "censored": True}
