"""Convert the latest replay runs into one node's static UI data.

    .venv/Scripts/python convert.py [--ppo-run DIR] [--lqf-run DIR] [--rr-run DIR] [--allow-partial]

Reads the newest full bridge/out/ppo_*, lqf_* and round_robin_* run folders (trace.jsonl
+ manifest.json) and writes, to public/data/nodes/<node_id>/ (bridge.yaml):

  ppo_timeline.json, lqf_timeline.json,         signal segments in clip seconds
  round_robin_timeline.json                     (arms: Arm[]), decisions, queue/vehicle series
  observed_metrics.json                         "Observed on Chennai footage", per mode
  simulation_metrics.json                       "Simulation (SUMO)", cited from the PPO repo
  run_info.json                                 model, reward label, modes, provenance, ...

Only real run output is converted. Nothing here invents decisions: without a full LQF
run, lqf_timeline.json is not written and run_info.json marks LQF unavailable.

The output depends only on the run folders, the bridge config and the pinned PPO commit
(no wall-clock time, no absolute paths), so running it twice gives byte-identical files.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from bridge_common import (ARMS, ASSUMED_LABEL, BRIDGE_DIR, CYCLE, GREEN_S, SLOT_S, YELLOW_S, ALL_RED_S,
                           load_config, node_data_dir, ppo_show)
from reward_label import ALIGNED_HIGH_DEMAND, is_aligned

LOWER = {a: a.lower() for a in ARMS}
OBSERVED_LABEL = "Observed on Chennai footage"
SIMULATION_LABEL = "Simulation (SUMO)"
PROVISIONAL_LABEL = "Provisional — old-reward model"


# ---------------------------------------------------------------------------- runs
def find_runs(out_dir: Path, mode: str) -> list[Path]:
    runs = [p for p in out_dir.glob(f"{mode}_*") if (p / "manifest.json").is_file()]
    return sorted(runs, key=lambda p: p.name)


def is_full(manifest: dict, clip_s: float) -> bool:
    clip = manifest.get("clip", {})
    return bool(clip.get("reached_eof")) or float(clip.get("processed_until_s", 0)) >= clip_s - 1.0


def latest_run(out_dir: Path, mode: str, clip_s: float, allow_partial: bool) -> Path:
    runs = find_runs(out_dir, mode)
    full = [r for r in runs if is_full(load_manifest(r), clip_s)]
    # Partial (smoke) runs are only used when asked for and no full run exists.
    pick = full or (runs if allow_partial else [])
    if not pick:
        raise SystemExit(f"no {'' if allow_partial else 'full-clip '}{mode} run in {out_dir}"
                         + ("" if allow_partial else " (use --allow-partial for a smoke run)"))
    return pick[-1]


def load_manifest(run: Path) -> dict:
    return json.loads((run / "manifest.json").read_text(encoding="utf-8"))


def load_trace(run: Path) -> list[dict]:
    with open(run / "trace.jsonl", encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


# ---------------------------------------------------------------------- segments
def _arms(names) -> list[str]:
    return [LOWER[n] for n in ARMS if n in names]


def applied_phase(dec: dict) -> str:
    """The phase that ran: PPO's after the governor, LQF's chosen phase."""
    return dec.get("governed_phase") or dec["phase"]


def signal_segments(decisions: list[dict], clip_s: float, initial_arms: list[str],
                    initial_phase: str, yellow_s: float, all_red_s: float) -> list[dict]:
    """Signal segments from PPO or LQF decisions under the bridge cadence.

    A switch at decision time d ends the running green at d, shows yellow
    [d, d+yellow), all-red [d+yellow, d+yellow+all_red) and starts the new green after.
    Choosing the running phase again extends the green (no yellow).
    """
    segs: list[dict] = []
    cur = {"t": 0.0, "arms": list(initial_arms), "phase": initial_phase, "decisionT": None,
           "source": "assumed_initial_state", "extendedAt": [], "decision": None}
    for d in decisions:
        dec = d["decision"]
        if dec.get("error") or not dec.get("switch"):
            cur["extendedAt"].append(d["t_s"])
            if cur["decision"] is None:
                cur["decision"] = dec
            continue
        cur.update(durationS=round(d["t_s"] - cur["t"], 3), yellowS=yellow_s, allRedS=all_red_s)
        segs.append(cur)
        cur = {"t": round(d["t_s"] + yellow_s + all_red_s, 3), "arms": _arms(dec["phase_green_arms"]),
               "phase": applied_phase(dec), "decisionT": d["t_s"], "source": f"{dec['controller']}_decision",
               "extendedAt": [], "decision": dec}
    cur.update(durationS=round(max(0.0, clip_s - cur["t"]), 3), yellowS=0.0, allRedS=0.0)
    segs.append(cur)
    return segs


def round_robin_segments(clip_s: float) -> list[dict]:
    """Segments of the assumed West -> East -> South cycle (25 s green + 3 s + 2 s)."""
    segs = []
    k = 0
    while k * SLOT_S < clip_s:
        arm = CYCLE[k % len(CYCLE)]
        t = k * SLOT_S
        segs.append({"t": t, "arms": [LOWER[arm]], "phase": None, "decisionT": t,
                     "source": "assumed_signals.csv", "extendedAt": [], "decision": None,
                     "durationS": min(GREEN_S, clip_s - t), "yellowS": YELLOW_S, "allRedS": ALL_RED_S})
        k += 1
    return segs


def row_at(rows: list[dict], t: float) -> dict:
    """Last trace row at or before t (rows sorted by t_s)."""
    best = rows[0]
    for r in rows:
        if r["t_s"] <= t + 1e-6:
            best = r
        else:
            break
    return best


def window_mean(rows: list[dict], t0: float, t1: float, getter) -> dict:
    sel = [r for r in rows if t0 - 1e-6 <= r["t_s"] < t1 - 1e-6] or [row_at(rows, t0)]
    return {LOWER[a]: round(sum(getter(r)[a] for r in sel) / len(sel), 2) for a in ARMS}


def to_ui_decisions(segs: list[dict], rows: list[dict]) -> list[dict]:
    """UI `Decision` objects: one per green segment, queue/vehicles at its decision time."""
    out = []
    for s in segs:
        at = s["decisionT"] if s["decisionT"] is not None else s["t"]
        r = row_at(rows, at)
        dec = s["decision"] or {}
        item = {
            "t": s["t"],
            "arms": s["arms"],
            "signal": "green",
            "durationS": s["durationS"],
            "yellowS": s["yellowS"],
            "allRedS": s["allRedS"],
            "queue": {LOWER[a]: r["queue"]["approx_vehicles"][a] for a in ARMS},
            "vehicles": {LOWER[a]: r["vehicles"]["detections"][a] for a in ARMS},
            "decisionT": s["decisionT"],
            "source": s["source"],
        }
        if s["phase"]:
            item["phase"] = s["phase"]
        if s["extendedAt"]:
            item["extendedAt"] = s["extendedAt"]
        if dec.get("controller") == "ppo":
            item["proposedPhase"] = dec["proposed_phase"]
            item["override"] = dec["override"]
            item["overrideRule"] = dec["override_rule"]
            item["requestedDurationS"] = dec["requested_duration_s"]
        elif dec.get("controller") == "lqf":
            # Why this arm won: the queues the rule compared at the decision.
            item["winnerArm"] = LOWER[dec["winner_arm"]]
            item["lqfQueues"] = {LOWER[a]: dec["queues_normalised"][a] for a in ARMS}
            item["tieRule"] = dec["tie_rule"]
        out.append(item)
    return out


def series_point(sel: list[dict], t: float) -> dict:
    """One series point: the means of the trace rows `sel` (those in [t, t + step))."""
    return {
        "t": t,
        "queue": {LOWER[a]: round(sum(r["queue"]["approx_vehicles"][a] for r in sel) / len(sel), 2)
                  for a in ARMS},
        "queueNormalised": {LOWER[a]: round(sum(r["queue"]["normalised"][a] for r in sel) / len(sel), 4)
                            for a in ARMS},
        "vehicles": {LOWER[a]: round(sum(r["vehicles"]["detections"][a] for r in sel) / len(sel), 2)
                     for a in ARMS},
    }


def series(rows: list[dict], clip_s: float, step: float = 5.0) -> list[dict]:
    out = []
    t = 0.0
    while t < clip_s - 1e-6:
        sel = [r for r in rows if t - 1e-6 <= r["t_s"] < t + step - 1e-6]
        if sel:
            out.append(series_point(sel, t))
        t += step
    return out


# ----------------------------------------------------------------------- metrics
def aspect_shares(rows: list[dict], end_s: float) -> dict:
    """Time-weighted green/yellow/red share per arm from the trace's actual aspects."""
    acc = {a: Counter() for a in ARMS}
    total = 0.0
    for i, r in enumerate(rows):
        nxt = rows[i + 1]["t_s"] if i + 1 < len(rows) else end_s
        dt = max(0.0, nxt - r["t_s"])
        total += dt
        for a in ARMS:
            acc[a][r["aspects"][a]] += dt
    return {LOWER[a]: {s: round(acc[a][s] / total, 4) if total else 0.0 for s in ("green", "yellow", "red")}
            for a in ARMS}


def longest_red(rows: list[dict], end_s: float) -> dict:
    """Longest unbroken red per arm, from the trace's actual aspects.

    Each trace row covers [t_i, t_i+1); the last one runs to `end_s`. `censored` marks a
    spell that touches the start or the end of the clip (the real spell may be longer).
    """
    bounds = [r["t_s"] for r in rows[1:]] + [end_s]
    out = {}
    for a in ARMS:
        best = {"s": 0.0, "from": None, "to": None, "censored": False}
        start = None
        for i, r in enumerate(rows):
            if r["aspects"][a] == "red":
                if start is None:
                    start = r["t_s"]
                last = i + 1 == len(rows) or rows[i + 1]["aspects"][a] != "red"
                if last:
                    stop = bounds[i]
                    if stop - start > best["s"] + 1e-9:
                        best = {"s": round(stop - start, 1), "from": round(start, 1), "to": round(stop, 1),
                                "censored": i == 0 or start == rows[0]["t_s"] or i + 1 == len(rows)}
                    start = None
        out[LOWER[a]] = best
    return out


def perception_summary(rows: list[dict], manifest: dict) -> dict:
    out = {}
    for a in ARMS:
        det = [r["vehicles"]["detections"][a] for r in rows]
        q = [r["queue"]["approx_vehicles"][a] for r in rows]
        out[LOWER[a]] = {
            "meanInView": round(sum(det) / len(det), 2) if det else 0.0,
            "maxInView": max(det) if det else 0,
            "uniqueTracks": manifest.get("unique_tracks", {}).get(a),
            "meanQueueApprox": round(sum(q) / len(q), 2) if q else 0.0,
        }
    return out


def controller_metrics(rows: list[dict], manifest: dict, segs: list[dict], mode: str) -> dict:
    end_s = float(manifest["clip"]["processed_until_s"]) + (rows[1]["t_s"] - rows[0]["t_s"] if len(rows) > 1 else 0)
    hours = end_s / 3600.0
    decision_rows = [r for r in rows if r["decision_point"]]
    if mode in ("ppo", "lqf"):
        switches = sum(1 for r in decision_rows if r["decision"].get("switch") and not r["decision"].get("error"))
    else:
        switches = max(0, len(segs) - 1)
    m = {
        "durationS": round(end_s, 1),
        "decisions": len(decision_rows),
        "switches": switches,
        "switchesPerH": round(switches / hours, 1) if hours else 0.0,
        "share": aspect_shares(rows, end_s),
        "longestRed": longest_red(rows, end_s),
        "latencyMs": manifest.get("latency_ms"),
    }
    if mode == "ppo":
        decs = [r["decision"] for r in decision_rows]
        m.update({
            "extensions": sum(1 for d in decs if not d.get("switch")),
            "governorOverrides": sum(1 for d in decs if d.get("override")),
            "governorActionChanged": sum(1 for d in decs if d.get("action_changed")),
            "governorRules": dict(Counter(d["override_rule"] for d in decs if d.get("override_rule"))),
            "durationRequestsS": {str(int(k)): v for k, v in
                                  sorted(Counter(d["requested_duration_s"] for d in decs).items())},
            "proposedPhases": dict(Counter(d["proposed_phase"] for d in decs)),
            "governedPhases": dict(Counter(d["governed_phase"] for d in decs)),
            "decisionLog": [{"t": r["t_s"], "proposed": r["decision"]["proposed_phase"],
                             "governed": r["decision"]["governed_phase"],
                             "greenArms": _arms(r["decision"]["phase_green_arms"]),
                             "switch": r["decision"]["switch"], "override": r["decision"]["override"],
                             "rule": r["decision"]["override_rule"],
                             "requestedDurationS": r["decision"]["requested_duration_s"]}
                            for r in decision_rows],
        })
    elif mode == "lqf":
        decs = [r["decision"] for r in decision_rows]
        m.update({
            "extensions": sum(1 for d in decs if not d.get("switch")),
            "phases": dict(Counter(d["phase"] for d in decs)),
            "winnerArms": {LOWER[a]: n for a, n in sorted(Counter(d["winner_arm"] for d in decs).items())},
            "ties": sum(1 for d in decs if len(d["tied_arms"]) > 1),
            "repoLqfAgrees": sum(1 for d in decs if d["repo_lqf_phase"] == d["phase"]),
            "decisionLog": [{"t": r["t_s"], "phase": r["decision"]["phase"],
                             "greenArms": _arms(r["decision"]["phase_green_arms"]),
                             "winnerArm": LOWER[r["decision"]["winner_arm"]],
                             "queues": {LOWER[a]: r["decision"]["queues_normalised"][a] for a in ARMS},
                             "switch": r["decision"]["switch"], "tieRule": r["decision"]["tie_rule"],
                             "repoLqfPhase": r["decision"]["repo_lqf_phase"]}
                            for r in decision_rows],
        })
    else:
        m["signalTiming"] = ASSUMED_LABEL
    return m


def round_robin_cycle() -> dict:
    """The assumed cycle, from the same constants that wrote assumed_signals.csv."""
    return {"order": [LOWER[a] for a in CYCLE], "greenS": GREEN_S, "yellowS": YELLOW_S, "allRedS": ALL_RED_S,
            "cycleS": SLOT_S * len(CYCLE), "label": ASSUMED_LABEL, "source": "bridge/data/assumed_signals.csv"}


# -------------------------------------------------------------------- simulation
def parse_md_table(text: str, heading: str | None = None) -> list[dict]:
    if heading:
        idx = text.find(heading)
        if idx < 0:
            raise ValueError(f"heading {heading!r} not found")
        text = text[idx:]
    lines = [ln.strip() for ln in text.splitlines()]
    start = next(i for i, ln in enumerate(lines) if ln.startswith("|"))
    block = []
    for ln in lines[start:]:
        if not ln.startswith("|"):
            break
        block.append([c.strip() for c in ln.strip("|").split("|")])
    header, rows = block[0], [r for r in block[2:]]
    return [dict(zip(header, r)) for r in rows]


def _num(cell: str) -> float:
    return float(re.search(r"[-+]?\d+(\.\d+)?", cell.replace("**", "").strip()).group(0))


def _ci(cell: str) -> dict:
    """'474.7 (465.5, 484.5)' -> {mean, lo, hi}; a bare number gets lo = hi = None."""
    nums = [float(x) for x in re.findall(r"[-+]?\d+(?:\.\d+)?", cell.replace("**", ""))]
    return {"mean": nums[0], "lo": nums[1] if len(nums) > 2 else None, "hi": nums[2] if len(nums) > 2 else None}


def _old_new(cell: str) -> tuple[float | None, float | None]:
    """'474.7 → 533.5' / '— → 591.1' / '1.648 → 1.668 (n.s.)' -> (old, new)."""
    old, new = (part.strip() for part in cell.replace("**", "").split("→", 1))
    pick = lambda s: _num(s) if re.search(r"\d", s) else None  # noqa: E731
    return pick(old), pick(new)


def _overlap(a: dict, b: dict) -> bool:
    return a["lo"] <= b["hi"] and b["lo"] <= a["hi"]


def eval_protocol(compare_md: str) -> dict:
    """Seeds and episode length from a retrain_compare header, so no count is typed by hand.

    e.g. 'Real SUMO, eval seeds 40000..40009, 1000 steps, training seeds (101, 202, 303).'
    """
    m = re.search(r"eval seeds (\d+)\.\.(\d+), (\d+) steps, training seeds \(([^)]*)\)", compare_md)
    if not m:
        raise SystemExit("could not read the evaluation protocol from retrain_compare")
    lo, hi, steps = int(m.group(1)), int(m.group(2)), int(m.group(3))
    train = [int(x) for x in re.findall(r"\d+", m.group(4))]
    return {"evalSeeds": f"{lo}-{hi}", "evalSeedCount": hi - lo + 1, "steps": steps,
            "trainSeeds": train, "trainSeedCount": len(train)}


SCENARIOS = ("rush_hour", "normal", "heavy", "unequal", "emergency", "video_detrac")
APP = "smart_traffic_ppo"
F_MATRIX = f"{APP}/results/cross_scenario/MATRIX.md"
F_RETRAIN = f"{APP}/RETRAIN_RESULTS.md"
F_COMPARE = f"{APP}/results/retrain_compare/{{s}}.md"
F_ALIGNED_RAND = f"{APP}/research/results/aligned_rand.md"
F_GROUND = f"{APP}/results/ground_truth/{{s}}.md"
F_DEPLOYED = f"{APP}/configs/deployed_models.json"
REFINED_NOTE = ("The scenario results are still being refined for the paper; these numbers are the PPO repo's "
                "state at the cited commit and may change.")


def _reward_of(entry: dict) -> dict:
    high = entry.get("reward_config") == "configs/reward_high_demand.yaml"
    return {"rewardFile": entry.get("reward_config"), "highDemand": high,
            "rewardLabel": "ALIGNED (high-demand, queue_scale 2.5)" if high else "ALIGNED (queue_scale 1.5)"}


F_PAPER = "paper.tex"
WHY_FOOTNOTE = ("Simulation (SUMO) results; the recorded footage is open-loop and shows each controller's choices, "
                "not traffic outcomes.")


def line_no(text: str, *needles: str) -> int:
    """1-based number of the first line containing every needle (for file:line citations)."""
    for i, line in enumerate(text.splitlines(), 1):
        if all(n in line for n in needles):
            return i
    raise SystemExit(f"citation not found: {needles}")


def why_ppo(show, commit: str, gt_rows: list[dict], better: list[str]) -> dict:
    """The "Why PPO?" panel: four short slides, every number cited as file:line @ commit.

    Values that do not exist in the PPO repo's files (e.g. fixed-time switching or fixed-time
    ground truth) are left out, never filled in. Sentences are generated from the numbers.
    """
    at = lambda rel, n: f"{rel}:{n} @ {commit[:7]}"  # noqa: E731

    # 1. Throughput, rush_hour (benchmark): PPO and LQF with CIs, fixed time without.
    f_rh = F_COMPARE.format(s="rush_hour")
    rh_text, ar_text = show(f_rh), show(F_ALIGNED_RAND)
    rh = {r["Arm"]: r for r in parse_md_table(rh_text)}
    comp = {r["Controller"]: r for r in parse_md_table(ar_text, "## Comparison")}
    ppo, lqf = _ci(rh["new"]["Throughput (95% CI)"]), _ci(rh["longest_queue_first"]["Throughput (95% CI)"])
    fixed = _num(comp["fixed_time"]["Throughput"])
    matches = _overlap(ppo, lqf)
    above = round((ppo["mean"] / fixed - 1) * 100 / 10) * 10
    thr = {
        "id": "throughput", "title": "Throughput", "unit": "vehicles per episode (rush_hour, SUMO)",
        "bars": [
            {"key": "ppo", "label": "PPO", "value": ppo["mean"], "ci": [ppo["lo"], ppo["hi"]],
             "source": at(f_rh, line_no(rh_text, "| new |"))},
            {"key": "lqf", "label": "LQF", "value": lqf["mean"], "ci": [lqf["lo"], lqf["hi"]],
             "source": at(f_rh, line_no(rh_text, "| longest_queue_first |"))},
            {"key": "fixed", "label": "Fixed time", "value": fixed, "ci": None,
             "source": at(F_ALIGNED_RAND, line_no(ar_text, "| fixed_time |"))},
        ],
        "sentence": (f"{'Matches' if matches else 'Differs from'} longest-queue-first, ~{above}% above fixed timing."),
    }

    # 2. Vehicles stopped, SUMO ground truth: PPO vs LQF per scenario (no fixed-time ground truth exists).
    groups, stranded = [], []
    for r in gt_rows:
        f = F_GROUND.format(s=r["scenario"])
        text = show(f)
        groups.append({
            "scenario": r["scenario"], "highDemand": r["highDemand"], "ppoBetter": r["ppoBetter"],
            "ppo": {"value": r["ppo"]["halted"]["mean"], "ci": [r["ppo"]["halted"]["lo"], r["ppo"]["halted"]["hi"]],
                    "source": at(f, line_no(text, "| new |"))},
            "lqf": {"value": r["lqf"]["halted"]["mean"], "ci": [r["lqf"]["halted"]["lo"], r["lqf"]["halted"]["hi"]],
                    "source": at(f, line_no(text, "| longest_queue_first |"))},
        })
        stranded.append(r["lqf"]["stranded"]["mean"])
    lo, hi = round(min(stranded)), round(max(stranded))
    paper = show(F_PAPER)
    halted = {
        "id": "stranded", "title": "Stranded vehicles", "unit": "vehicles halted, mean per second (SUMO ground truth)",
        "groups": groups,
        "sentence": (f"LQF keeps serving the longest queue and strands {lo}–{hi} vehicles per episode; "
                     f"PPO keeps fewer stopped in {len(better)} of {len(gt_rows)} scenarios."),
        "sources": [at(F_PAPER, line_no(paper, "it starves a"))],
    }

    # 3. Switching, rush_hour: the green-time table (no fixed-time switching figure exists).
    rt = show(F_RETRAIN)
    sw = {r["Policy"]: r for r in parse_md_table(rt)}
    ppo_row = sw["**mean of three**"]
    lqf_row = next(v for k, v in sw.items() if "longest_queue_first" in k)
    p_sw, l_sw = _num(ppo_row["Switch %"]), _num(lqf_row["Switch %"])
    p_g, l_g = _num(ppo_row["Green run"]), _num(lqf_row["Green run"])
    ratio = p_sw / l_sw
    often = "about half as often" if 0.4 <= ratio <= 0.6 else f"{round(ratio * 100)}% as often"
    greens = ("similar green runs" if abs(p_g - l_g) <= 2 else "longer green runs" if p_g > l_g else "shorter green runs")
    switching = {
        "id": "switching", "title": "Steadier signals", "unit": "% of decisions that switch phase (rush_hour, SUMO)",
        "bars": [
            {"key": "ppo", "label": "PPO", "value": p_sw, "greenRunS": p_g,
             "source": at(F_RETRAIN, line_no(rt, "**mean of three**"))},
            {"key": "lqf", "label": "LQF", "value": l_sw, "greenRunS": l_g,
             "source": at(F_RETRAIN, line_no(rt, "`longest_queue_first` (reference)"))},
        ],
        "sentence": (f"PPO switches {often} ({p_sw:g}% vs {l_sw:g}% of decisions), with {greens} "
                     f"({p_g:g} s vs {l_g:g} s)."),
        "sources": [at(F_PAPER, line_no(paper, "Longest-queue-first &", "92"))],
    }

    bottom = {
        "id": "bottom", "title": "Bottom line",
        "bullets": [
            f"{'Same' if matches else 'Different'} throughput as longest-queue-first, the rule an officer applies by eye "
            f"({ppo['mean']:g} vs {lqf['mean']:g}).",
            f"~{above}% more throughput than fixed timing ({ppo['mean']:g} vs {fixed:g}).",
            f"Fewer vehicles stopped than LQF in {len(better)} of {len(gt_rows)} scenarios, switching {often}.",
        ],
        "footnote": WHY_FOOTNOTE,
    }
    return {"slides": [thr, halted, switching, bottom], "commit": commit}


# Scenario reference card (Live Junction): the paper's Table 8 values, read from the files the
# table cites (results/ground_truth/*.md), with their 95% CIs.
REF_ORDER = (("rush_hour", "Rush hour"), ("normal", "Normal"), ("unequal", "Unequal"),
             ("emergency", "Emergency"), ("heavy", "Heavy"), ("video_detrac", "Video"))
REF_COLUMNS = (  # (key, source column, label, better)
    ("halted", "Halting (veh)", "Halted", "lower"),
    ("entering", "Waiting to enter", "Entering", "lower"),
    ("lossS", "Time loss, all vehicles (s)", "Loss (s)", "lower"),
    ("done", "Arrived", "Done", "higher"),
    ("stranded", "Stranded", "Stranded", "lower"),
    ("strandedLossS", "Stranded time loss (s)", "Stranded loss (s)", "lower"),
)
REF_ARMS = (("longest_queue_first", "lqf", "LQF"), ("new", "ppo", "PPO"), ("old", "ppoOld", "PPO old"))


def best_row(values: dict[str, dict], better: str) -> str | None:
    """The row whose mean is best and whose 95% CI is clear of every other row's; else None."""
    keys = list(values)
    pick = (min if better == "lower" else max)(keys, key=lambda k: values[k]["mean"])
    b = values[pick]
    for k in keys:
        if k == pick:
            continue
        o = values[k]
        clear = b["hi"] < o["lo"] if better == "lower" else b["lo"] > o["hi"]
        if not clear:
            return None
    return pick


def scenario_reference(show, commit: str, default: str) -> dict:
    out = []
    for scenario, label in REF_ORDER:
        f = F_GROUND.format(s=scenario)
        text = show(f)
        table = {r["Arm"]: r for r in parse_md_table(text)}
        rows = []
        for arm, key, name in REF_ARMS:
            if arm not in table or (key == "ppoOld" and scenario != "rush_hour"):
                continue  # "PPO old" only for rush hour, as in the paper
            r = table[arm]
            rows.append({"key": key, "label": name,
                         "values": {c: _ci(r[col]) for c, col, _, _ in REF_COLUMNS},
                         "source": f"{f}:{line_no(text, f'| {arm} |')} @ {commit[:7]}"})
        best = {c: best_row({r["key"]: r["values"][c] for r in rows}, better)
                for c, _, _, better in REF_COLUMNS}
        out.append({"scenario": scenario, "label": label, "rows": rows, "best": best})
    return {
        "default": default,
        "columns": [{"key": c, "label": lbl, "better": b} for c, _, lbl, b in REF_COLUMNS],
        "scenarios": out,
        "rule": "Bold: the best mean in a column when its 95% CI is clear of every other row's.",
        "source": f"{F_GROUND.format(s='<scenario>')} @ {commit[:7]} (paper Table 8 cites these files)",
    }


def simulation_metrics(cfg: dict, ppo_commit: str, replay_governor: str | None = None) -> dict:
    """The "Simulation (SUMO)" section, read with `git show` at the pinned PPO commit.

    Every number carries its source file; the commit is recorded once per file list.
    Nothing is re-simulated, and the wording is generated from the numbers.
    """
    commit = cfg["ppo_commit"]
    show = lambda rel: ppo_show(cfg, rel, commit)  # noqa: E731
    cite = lambda rel: f"{rel} @ {commit[:7]}"  # noqa: E731
    deployed = json.loads(show(F_DEPLOYED))
    protocol = eval_protocol(show(F_COMPARE.format(s="rush_hour")))
    retrain_text = show(F_RETRAIN)
    gov_off = "--governor disabled" in retrain_text
    dep_scn = deployed["default_scenario"]
    rewards = {s: _reward_of(deployed["scenarios"][s]) for s in SCENARIOS}

    # --- rush_hour benchmark: aligned policy vs the classical controllers ---------------
    rh = {r["Arm"]: r for r in parse_md_table(show(F_COMPARE.format(s="rush_hour")))}
    comp = {r["Controller"]: r for r in parse_md_table(show(F_ALIGNED_RAND), "## Comparison")}
    ci_tbl = {r["Metric"]: r for r in parse_md_table(show(F_ALIGNED_RAND))}
    ppo_thr = _ci(rh["new"]["Throughput (95% CI)"])
    lqf_thr = _ci(rh["longest_queue_first"]["Throughput (95% CI)"])
    assert abs(ppo_thr["mean"] - _ci(ci_tbl["throughput"]["aligned+rand MLP @3000 (95% CI)"])["mean"]) < 0.1
    matches = _overlap(ppo_thr, lqf_thr)
    baseline_rows = []
    for name, key in (("PPO, aligned reward (rush_hour model, 3 seeds)", "PPO MLP @3000 (aligned+rand)"),
                      ("PPO, old reward (research run, 3 seeds)", "PPO MLP @3000 (old reward)"),
                      ("Longest queue first", "longest_queue_first"),
                      ("Fixed time", "fixed_time")):
        r = comp[key]
        row = {"controller": name, "queue": _num(r["Queue"]), "wait": _num(r["Wait"]),
               "throughput": _num(r["Throughput"]), "emergencyWait": _num(r["Emerg. wait"]),
               "throughputCi": None, "source": cite(F_ALIGNED_RAND)}
        if key.startswith("PPO MLP @3000 (aligned"):
            row["throughputCi"] = [ppo_thr["lo"], ppo_thr["hi"]]
            row["source"] = f"{cite(F_ALIGNED_RAND)}; CI: {cite(F_COMPARE.format(s='rush_hour'))}"
        elif key == "longest_queue_first":
            row["throughputCi"] = [lqf_thr["lo"], lqf_thr["hi"]]
            row["source"] = f"{cite(F_ALIGNED_RAND)}; CI: {cite(F_COMPARE.format(s='rush_hour'))}"
        baseline_rows.append(row)
    lqf_q, ppo_q = _num(comp["longest_queue_first"]["Queue"]), _num(comp["PPO MLP @3000 (aligned+rand)"]["Queue"])
    rush_claim = (f"rush_hour throughput: PPO {ppo_thr['mean']:.1f} (95% CI {ppo_thr['lo']:.1f}–{ppo_thr['hi']:.1f}) "
                  f"{'matches' if matches else 'differs from'} longest queue first {lqf_thr['mean']:.1f} "
                  f"(95% CI {lqf_thr['lo']:.1f}–{lqf_thr['hi']:.1f})"
                  + ("; the intervals overlap, so this is a tie." if matches else "; the intervals do not overlap."))
    queue_claim = (f"On the benchmark's per-decision queue, longest queue first has the shorter queue "
                   f"({lqf_q:.3f} vs PPO {ppo_q:.3f}, rush_hour).")

    # --- old vs aligned, every scenario (mean of 3 seeds) ------------------------------
    decisions = {r["Scenario"]: r for r in parse_md_table(show(F_RETRAIN), "## Decisions")}
    retrain_rows = []
    for s in SCENARIOS:
        d = decisions[s]
        f = F_COMPARE.format(s=s)
        text = show(f)
        arms = {r["Arm"]: r for r in parse_md_table(text)}
        paired = {}
        if "## New minus old, paired" in text:
            for r in parse_md_table(text, "## New minus old, paired"):
                lo, hi = (float(x) for x in re.findall(r"[-+]?\d+(?:\.\d+)?", r["95% CI"]))
                paired[r["Metric"]] = {"change": _num(r["Change"]), "ci": [lo, hi], "verdict": r[""] or None}
        thr_old, thr_new = _old_new(d["Throughput old → new"])
        q_old, q_new = _old_new(d["Queue old → new"]) if "→" in d["Queue old → new"] else (None, None)
        w_old, w_new = _old_new(d["Wait old → new"]) if "→" in d["Wait old → new"] else (None, None)
        new_ci = _ci(arms["new"]["Throughput (95% CI)"])
        old_ci = _ci(arms["old"]["Throughput (95% CI)"]) if "old" in arms else None
        retrain_rows.append({
            "scenario": s, **rewards[s],
            "decision": d["Decision"].replace("**", ""),
            "throughputOld": thr_old, "throughputNew": thr_new,
            "throughputOldCi": [old_ci["lo"], old_ci["hi"]] if old_ci else None,
            "throughputNewCi": [new_ci["lo"], new_ci["hi"]],
            "queueOld": q_old if q_old is not None else (_num(arms["old"]["Queue"]) if "old" in arms else None),
            "queueNew": q_new if q_new is not None else _num(arms["new"]["Queue"]),
            "waitOld": w_old if w_old is not None else (_num(arms["old"]["Wait"]) if "old" in arms else None),
            "waitNew": w_new if w_new is not None else _num(arms["new"]["Wait"]),
            "paired": {k: paired[k] for k in ("throughput", "avg_queue", "avg_wait") if k in paired},
            "source": f"{cite(F_RETRAIN)} (## Decisions); CIs: {cite(f)}",
        })

    # --- deployed model across scenarios (MATRIX.md, means only) -----------------------
    matrix = show(F_MATRIX)
    thr = {r["trained on \\ played on"]: r for r in parse_md_table(matrix, "## Throughput")}
    qt = {r["trained on \\ played on"]: r for r in parse_md_table(matrix, "## Queue, time-averaged")}
    cross_rows = []
    for s in SCENARIOS:
        p_t, l_t = _num(thr[dep_scn][s]), _num(thr["longest_queue_first"][s])
        p_q, l_q = _num(qt[dep_scn][s]), _num(qt["longest_queue_first"][s])
        if s == "rush_hour" and dep_scn == "rush_hour":
            # The one cell with CIs (retrain_compare/rush_hour.md, same 30 episodes): overlapping -> a tie.
            assert abs(p_t - ppo_thr["mean"]) < 0.1 and abs(l_t - lqf_thr["mean"]) < 0.1
            thr_result = "matches (95% CIs overlap)" if matches else ("higher" if p_t > l_t else "lower")
        else:
            thr_result = f"{'higher' if p_t > l_t else 'lower'} mean (no CI)"
        cross_rows.append({"playedOn": s, "ppoThroughput": p_t, "lqfThroughput": l_t,
                           "ppoQueueT": p_q, "lqfQueueT": l_q, "throughputResult": thr_result,
                           "shorterQueueT": p_q < l_q, "source": cite(F_MATRIX)})
    shorter_q = [r["playedOn"] for r in cross_rows if r["shorterQueueT"]]
    others = [r for r in cross_rows if r["playedOn"] != dep_scn]
    higher_t = [r["playedOn"] for r in others if r["throughputResult"].startswith("higher")]
    own = next(r for r in cross_rows if r["playedOn"] == dep_scn)["throughputResult"]

    # --- SUMO ground truth (each scenario's own aligned model vs LQF) -------------------
    gt_rows = []
    for s in SCENARIOS:
        f = F_GROUND.format(s=s)
        arms = {r["Arm"]: r for r in parse_md_table(show(f))}

        def arm(name):
            r = arms[name]
            return {"halted": _ci(r["Halting (veh)"]), "waitingToEnter": _ci(r["Waiting to enter"]),
                    "timeLossS": _ci(r["Time loss, all vehicles (s)"]), "arrived": _ci(r["Arrived"]),
                    "stranded": _ci(r["Stranded"])}

        ppo, lqf = arm("new"), arm("longest_queue_first")
        clear_lower = lambda a, b: a["hi"] < b["lo"]  # noqa: E731
        halted = clear_lower(ppo["halted"], lqf["halted"])
        loss = clear_lower(ppo["timeLossS"], lqf["timeLossS"])
        # Halted + waiting to enter: defined in RETRAIN_RESULTS.md after the numbers were seen (descriptive).
        combined = (ppo["halted"]["mean"] + ppo["waitingToEnter"]["mean"]
                    < lqf["halted"]["mean"] + lqf["waitingToEnter"]["mean"])
        gt_rows.append({"scenario": s, **rewards[s], "ppo": ppo, "lqf": lqf,
                        "old": arm("old") if "old" in arms else None,
                        "fewerHalted": halted, "lessTimeLost": loss, "fewerHaltedPlusWaiting": combined,
                        "ppoBetter": halted and loss and combined, "source": cite(f)})
    better = [r["scenario"] for r in gt_rows if r["ppoBetter"]]
    mixed = [r["scenario"] for r in gt_rows if r["fewerHalted"] and r["lessTimeLost"] and not r["ppoBetter"]]
    gt_claim = (f"On SUMO ground truth, PPO has fewer halted vehicles and less time lost than longest queue first "
                f"in {len(better)} of {len(gt_rows)} scenarios ({', '.join(better)}).")
    if mixed:
        gt_claim += (f" In {', '.join(mixed)} it also has fewer halted and less time lost, but more vehicles waiting "
                     f"to enter the network, so halted + waiting is higher than LQF's and it is counted as mixed.")

    sources = [F_MATRIX, F_RETRAIN, F_ALIGNED_RAND, F_DEPLOYED,
               *[F_COMPARE.format(s=s) for s in SCENARIOS], *[F_GROUND.format(s=s) for s in SCENARIOS]]
    return {
        "label": SIMULATION_LABEL,
        "note": "Copied from the PPO repo's result files; SUMO was not re-run by the bridge. Real SUMO, eval seeds "
                f"{protocol['evalSeeds']}, {protocol['steps']} steps per episode, {protocol['trainSeedCount']} training "
                f"seeds x {protocol['evalSeedCount']} episodes. Queue and wait are the "
                "benchmark's normalised values (lower is better); throughput is vehicles discharged per episode "
                "(higher is better). heavy and video_detrac models use the high-demand reward "
                "(configs/reward_high_demand.yaml, queue_scale 2.5); the others use configs/reward.yaml.",
        "refinedNote": REFINED_NOTE,
        "governorNote": ({"text": "Governor off in the SUMO benchmark; "
                                  f"{'on' if replay_governor == 'enabled' else 'off'} in the replay.",
                          "source": cite(F_RETRAIN)} if gov_off else None),
        "protocol": {**protocol, "source": cite(F_COMPARE.format(s="rush_hour"))},
        "ppoRepoCommit": commit,
        "deployedScenario": dep_scn,
        "claims": [
            {"text": rush_claim, "source": cite(F_COMPARE.format(s="rush_hour"))},
            {"text": queue_claim, "source": cite(F_ALIGNED_RAND)},
            {"text": gt_claim, "source": ", ".join(cite(F_GROUND.format(s=s)) for s in SCENARIOS)},
            {"text": f"Across scenarios, the deployed {dep_scn} model has a shorter time-averaged queue than longest "
                     f"queue first in {len(shorter_q)} of {len(cross_rows)} scenarios, and a higher mean throughput "
                     f"in {len(higher_t)} of the {len(others)} other scenarios ({', '.join(higher_t)}); MATRIX.md "
                     f"gives means only (no confidence intervals). On {dep_scn} itself its throughput: {own}.",
             "source": cite(F_MATRIX)},
        ],
        "rushHour": {"title": "rush_hour benchmark (MetricsTracker, per decision)", "rows": baseline_rows,
                     "throughputMatchesLqf": matches},
        "retrain": {"title": "Old vs aligned-reward model, mean of 3 seeds", "rows": retrain_rows},
        "crossScenario": {"title": f"Deployed model ({dep_scn}) vs longest queue first, every scenario",
                          "model": deployed["scenarios"][dep_scn]["checkpoint"], "rows": cross_rows,
                          "note": f"Means of {protocol['trainSeedCount'] * protocol['evalSeedCount']} episodes per "
                                  f"cell ({protocol['trainSeedCount']} training seeds x {protocol['evalSeedCount']} eval "
                                  "seeds); no CIs in the "
                                  "source. Queue is time-averaged (sampled every simulated second)."},
        "groundTruth": {"title": "SUMO ground truth (each scenario's own aligned model vs LQF)", "rows": gt_rows,
                        "ppoBetterIn": better, "mixedIn": mixed,
                        "rule": "PPO counts as better when its halted vehicles and its time loss are both lower with "
                                "95% CIs clear of LQF's, and halted + waiting-to-enter is lower (the last measure was "
                                "defined after the numbers were seen; descriptive)."},
        "whyPpo": why_ppo(show, commit, gt_rows, better),
        "scenarioReference": scenario_reference(show, commit, dep_scn),
        "sources": [f"{s} @ {commit[:7]}" for s in sources],
    }


# -------------------------------------------------------------------------- main
LQF_CAVEAT = "LQF can starve quieter arms (paper §5.3)"


def camera_inputs(manifest: dict) -> dict:
    """Real cameras vs empty model inputs, from the replay config the run used."""
    replay = manifest["config"]["replay"]
    order = ("North", "East", "South", "West")       # adjacency row order (phase_topology)
    empty = [order[i] for i, row in enumerate(replay["adjacency"]) if not any(row)]
    real = [r["approach"] for r in replay["roads"] if r["approach"] not in empty]
    label = f"{len(real)} cameras + {len(empty)} empty input" + ("s" if len(empty) != 1 else "")
    if empty and len(real) == 3:
        label += " (T-junction)"
    return {"inputs": len(replay["roads"]), "cameras": [LOWER.get(a, a.lower()) for a in real],
            "emptyInputs": [a.lower() for a in empty], "label": label}


def cadence_note(overrides: list[dict]) -> str | None:
    """'Manifest: phase-end decisions; this replay uses a fixed 30 s interval.'"""
    o = next((o for o in overrides if o["field"] == "manifest runner_contract.decision_cadence"), None)
    if not o or o["stored"] == o["used"]:
        return None
    return f"Manifest: {o['stored']} decisions; this replay uses a {o['used']} interval."


def build(cfg: dict, ppo_run: Path, rr_run: Path, lqf_run: Path | None = None) -> dict:
    clip_s = float(cfg["video"]["duration_s"])
    yellow, all_red = float(cfg["yellow_s"]), float(cfg["all_red_s"])
    runs = {"ppo": ppo_run, "round_robin": rr_run, **({"lqf": lqf_run} if lqf_run else {})}
    man = {m: load_manifest(r) for m, r in runs.items()}
    rows = {m: load_trace(r) for m, r in runs.items()}
    end = {m: min(clip_s, float(man[m]["clip"]["processed_until_s"]) + 1 / 6) for m in runs}
    pm = man["ppo"]

    init_arms = _arms(pm["initial_signal"]["green_at_t0"])
    # The phase that serves exactly the initially green arm(s) (West -> EW-protected).
    init_phase = next((p for p, arms in pm["topology"]["phase_green_arms"].items()
                       if _arms(arms) == init_arms), None)
    segs = {"round_robin": round_robin_segments(end["round_robin"])}
    for m in ("ppo", "lqf"):
        if m in runs:
            decs = [r for r in rows[m] if r["decision_point"]]
            segs[m] = signal_segments(decs, end[m], init_arms, init_phase, yellow, all_red)

    ck = pm["checkpoint"]
    provisional = not is_aligned(ck["reward_label"])
    # The newest run's own timestamp, not the wall clock: reruns stay byte-identical.
    generated = max(m["created_at"] for m in man.values())
    common = {"generatedAt": generated, "clipS": clip_s, "calibration": pm["calibration_status"],
              "openLoop": True}

    def timeline(m, extra):
        return {**common, "mode": m, "run": runs[m].name, **extra, "processedS": round(end[m], 2),
                "timeline": to_ui_decisions(segs[m], rows[m]), "series": series(rows[m], end[m])}

    files = {
        "ppo_timeline.json": timeline("ppo", {"provisional": provisional, "rewardLabel": ck["reward_label"]}),
        "round_robin_timeline.json": timeline("round_robin", {"signalTiming": ASSUMED_LABEL,
                                                              "cycle": round_robin_cycle()}),
    }
    if "lqf" in runs:
        files["lqf_timeline.json"] = timeline("lqf", {"intervalS": man["lqf"]["cadence"]["decision_interval_s"],
                                                      "rule": man["lqf"]["controller"]["rule"],
                                                      "caveat": LQF_CAVEAT})

    observed = {
        **common, "label": OBSERVED_LABEL,
        "note": "Open-loop replay of recorded footage: the signal decisions do not change the video, so "
                "these numbers describe what each controller decided on the same traffic, not which one "
                "moves traffic better. Perception is uncalibrated (pixel-based speeds; rough queue counts).",
        "perception": perception_summary(rows["ppo"], pm),
        "ppo": {**controller_metrics(rows["ppo"], pm, segs["ppo"], "ppo"), "run": ppo_run.name,
                "provisional": provisional, "rewardLabel": ck["reward_label"]},
        "roundRobin": {**controller_metrics(rows["round_robin"], man["round_robin"], segs["round_robin"],
                                            "round_robin"), "run": rr_run.name, "cycle": round_robin_cycle()},
        "lqf": ({**controller_metrics(rows["lqf"], man["lqf"], segs["lqf"], "lqf"), "run": lqf_run.name,
                 "intervalS": man["lqf"]["cadence"]["decision_interval_s"], "caveat": LQF_CAVEAT}
                if "lqf" in runs else None),
    }
    sim = simulation_metrics(cfg, pm["ppo_repo"]["commit"], replay_governor=pm["controller"]["governor"])
    model_file = ck.get("file") or Path(ck["path"]).name
    dep = pm.get("deployed_model")
    repro = pm.get("reproducibility", {})
    overrides = [{"field": o["field"], "stored": o["stored"], "used": o["used"]}
                 for o in pm.get("overrides", []) if o["stored"] != o["used"]]
    run_info = {
        "generatedAt": generated,
        "node": cfg.get("node_id"),
        "modes": {"ppo": True, "lqf": "lqf" in runs, "round_robin": True},
        "modelFile": model_file,
        "modelDisplay": model_display(model_file, ck["reward_label"], dep),
        "modelSha256": ck["sha256"],
        "rewardLabel": ck["reward_label"],
        "rewardFile": ck.get("reward_file"),
        "provisional": provisional,
        "provisionalLabel": PROVISIONAL_LABEL if provisional else None,
        "deployment": ({"manifest": dep["manifest"], "manifestSha256": dep["manifest_sha256"],
                        "manifestUpdated": dep["manifest_updated"], "scenario": dep["scenario"],
                        "scenarioSource": dep["scenario_source"], "defaultScenario": dep["default_scenario"],
                        "checkpointFromManifest": dep["checkpoint_from_manifest"]} if dep else None),
        "ppoCommit": pm["ppo_repo"]["commit"],
        "bridgeCommit": repro.get("bridge_git", {}).get("commit"),
        "bridgeDirtyAtRun": repro.get("bridge_git", {}).get("bridge_dirty"),
        "lqfBridgeCommit": (man["lqf"].get("reproducibility", {}).get("bridge_git", {}).get("commit")
                            if "lqf" in runs else None),
        "converterSha256": converter_sha256(),
        "configSha256": repro.get("config_sha256"),
        "seeds": {"seed": repro.get("seed"), "seeded": repro.get("seeded"), "torchThreads": repro.get("torch_threads"),
                  "policyAction": repro.get("policy_action")},
        "overrides": overrides,
        "cadenceNote": cadence_note(overrides),
        "cameras": camera_inputs(pm),
        "calibration": pm["calibration_status"],
        "signalTimingLabel": ASSUMED_LABEL,
        "decisionIntervalS": pm["cadence"]["decision_interval_s"],
        "lqfIntervalS": man["lqf"]["cadence"]["decision_interval_s"] if "lqf" in runs else None,
        "clipS": clip_s,
        "runs": {"ppo": ppo_run.name, "roundRobin": rr_run.name, "lqf": lqf_run.name if lqf_run else None},
        "processedS": {"ppo": round(end["ppo"], 2), "roundRobin": round(end["round_robin"], 2),
                       "lqf": round(end["lqf"], 2) if "lqf" in runs else None},
        "governor": pm["controller"]["governor"],
        "legalMask": pm["controller"]["legal_mask"],
        "untrainedInputs": pm["controller"]["untrained_inputs"],
        "packageVersions": {"python": pm.get("python"), **pm.get("versions", {})},
        "deviceStatus": "placeholder (no device connected)",
        "failsafe": "n/a (recorded replay, no device)",
    }
    files.update({"observed_metrics.json": observed, "simulation_metrics.json": sim, "run_info.json": run_info})
    assert_no_local_paths(files)
    return files


def converter_sha256() -> str:
    """SHA-256 of this file with LF line endings (same on a core.autocrlf=true checkout)."""
    import hashlib
    return hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def model_display(model_file: str, label: str, dep: dict | None) -> str:
    """'ppo_rush_hour_mlp_aligned_rand_101_final (aligned reward, deployment manifest)'."""
    reward = ("aligned reward, high-demand" if label == ALIGNED_HIGH_DEMAND
              else "aligned reward" if is_aligned(label) else "old reward")
    source = "deployment manifest" if dep and dep.get("checkpoint_from_manifest") else "hand-picked checkpoint"
    return f"{Path(model_file).stem} ({reward}, {source})"


_LOCAL_PATH = re.compile(r"[A-Za-z]:[\\/]|/Users/|/home/")


def assert_no_local_paths(files: dict) -> None:
    """The published JSON must not leak this machine's paths."""
    for name, data in files.items():
        hit = _LOCAL_PATH.search(json.dumps(data, ensure_ascii=False))
        if hit:
            raise SystemExit(f"{name} contains a local path near {hit.group(0)!r}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ppo-run", type=Path)
    ap.add_argument("--rr-run", type=Path)
    ap.add_argument("--lqf-run", type=Path)
    ap.add_argument("--allow-partial", action="store_true", help="accept runs shorter than the clip")
    ap.add_argument("--out", type=Path, default=None, help="default: <ui>/public/data/nodes/<node_id>")
    args = ap.parse_args(argv)
    cfg = load_config()
    clip_s = float(cfg["video"]["duration_s"])
    out_runs = BRIDGE_DIR / "out"
    ppo_run = args.ppo_run or latest_run(out_runs, "ppo", clip_s, args.allow_partial)
    rr_run = args.rr_run or latest_run(out_runs, "round_robin", clip_s, args.allow_partial)
    lqf_run = args.lqf_run
    if lqf_run is None:
        try:
            lqf_run = latest_run(out_runs, "lqf", clip_s, args.allow_partial)
        except SystemExit as exc:
            # Never invented: without a real LQF run the UI shows the mode as unavailable.
            print(f"[convert] WARNING: {exc}; LQF is marked unavailable")
    files = build(cfg, ppo_run, rr_run, lqf_run)
    out = args.out or node_data_dir(cfg)
    out.mkdir(parents=True, exist_ok=True)
    stale = out / "lqf_timeline.json"
    if "lqf_timeline.json" not in files and stale.exists():
        stale.unlink()
    for name, data in files.items():
        (out / name).write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"[convert] wrote {out / name}")
    info = files["run_info.json"]
    print(f"[convert] node={info['node']} model={info['modelFile']} reward={info['rewardLabel']} "
          f"provisional={info['provisional']} runs={info['runs']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
