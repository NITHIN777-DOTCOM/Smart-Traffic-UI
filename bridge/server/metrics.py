"""Live metrics from the running loop's trace rows, with bridge/convert.py's definitions.

The live loop switches controller while it runs, so each mode's rows come in stretches
(chunks). Every chunk is measured with convert.py's own functions (controller_metrics,
aspect_shares, longest_red, perception_summary) exactly as an offline run would be, and
the chunks are then added up: counts summed, time shares weighted by chunk duration,
longest red = the longest of any chunk.

Two Metrics fields have no definition in convert.py and none on open-loop footage (the
recorded traffic does not respond to the signal): avgWaitS and throughputPerH are null.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime

import convert
from bridge_common import ARMS, ASSUMED_LABEL

LOWER = convert.LOWER
SIGNALS = ("green", "yellow", "red")
LIVE_LABEL = "Live on Chennai footage"
LIVE_NOTE = ("Live replay of the recorded footage through the model, running now: the signal decisions do not "
             "change the video, so these numbers describe what each controller decided on the same traffic, "
             "not which one moves traffic better. This clip loop only; each mode counts the time it was "
             "running. Perception is uncalibrated (pixel-based speeds; rough queue counts).")


def chunks(rows: list[dict], mode: str) -> list[list[dict]]:
    """Contiguous runs of rows recorded while `mode` was in force."""
    out, cur = [], []
    for r in rows:
        if r["mode"] == mode:
            cur.append(r)
        elif cur:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def _chunk_metrics(chunk: list[dict], mode: str, latency: dict | None) -> dict:
    manifest = {"clip": {"processed_until_s": chunk[-1]["t_s"]}, "latency_ms": latency}
    decs = [r["decision"] for r in chunk if r["decision_point"]]
    switches = sum(1 for d in decs if d.get("switch") and not d.get("error"))
    # convert.controller_metrics counts round-robin switches from its segments (one per green).
    segs = [None] * (switches + 1)
    return convert.controller_metrics(chunk, manifest, segs, mode)


def _empty_red() -> dict:
    return {"s": 0.0, "from": None, "to": None, "censored": False}


def controller_block(rows: list[dict], mode: str, latency: dict | None) -> dict:
    """ObservedController (ObservedLqf for lqf) over every chunk of `mode` in `rows`."""
    parts = [_chunk_metrics(c, mode, latency) for c in chunks(rows, mode) if len(c) > 0]
    total = sum(p["durationS"] for p in parts)
    hours = total / 3600.0
    share = {LOWER[a]: {s: round(sum(p["share"][LOWER[a]][s] * p["durationS"] for p in parts) / total, 4)
                        if total else 0.0 for s in SIGNALS} for a in ARMS}
    longest = {LOWER[a]: max((p["longestRed"][LOWER[a]] for p in parts), key=lambda r: r["s"], default=_empty_red())
               for a in ARMS}
    switches = sum(p["switches"] for p in parts)
    out = {
        "run": "live",
        "durationS": round(total, 1),
        "decisions": sum(p["decisions"] for p in parts),
        "switches": switches,
        "switchesPerH": round(switches / hours, 1) if hours else 0.0,
        "share": share,
        "longestRed": longest,
        "latencyMs": latency,
    }
    if mode in ("ppo", "lqf"):
        out["extensions"] = sum(p["extensions"] for p in parts)
        out["decisionLog"] = [d for p in parts for d in p["decisionLog"]]
    if mode == "ppo":
        out.update({
            "governorOverrides": sum(p["governorOverrides"] for p in parts),
            "governorActionChanged": sum(p["governorActionChanged"] for p in parts),
            "governorRules": dict(sum((Counter(p["governorRules"]) for p in parts), Counter())),
            "durationRequestsS": dict(sorted(sum((Counter(p["durationRequestsS"]) for p in parts), Counter()).items(),
                                             key=lambda kv: float(kv[0]))),
            "proposedPhases": dict(sum((Counter(p["proposedPhases"]) for p in parts), Counter())),
            "governedPhases": dict(sum((Counter(p["governedPhases"]) for p in parts), Counter())),
        })
    elif mode == "lqf":
        out.update({
            "phases": dict(sum((Counter(p["phases"]) for p in parts), Counter())),
            "winnerArms": dict(sorted(sum((Counter(p["winnerArms"]) for p in parts), Counter()).items())),
            "ties": sum(p["ties"] for p in parts),
            "repoLqfAgrees": sum(p["repoLqfAgrees"] for p in parts),
        })
    else:
        out["signalTiming"] = ASSUMED_LABEL
    return out


def unique_tracks(rows: list[dict]) -> dict:
    ids = {a: set() for a in ARMS}
    for r in rows:
        for a in ARMS:
            ids[a].update(r["track_ids"][a])
    return {a: len(ids[a]) for a in ARMS}


def observed(rows: list[dict], cfg: dict, latency: dict | None, provisional: bool, reward_label: str | None) -> dict:
    """ObservedMetrics for this clip loop (every mode's block exists, empty until it runs)."""
    clip_s = float(cfg["video"]["duration_s"])
    return {
        "label": LIVE_LABEL,
        "note": LIVE_NOTE,
        "generatedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
        "clipS": clip_s,
        "calibration": "uncalibrated",
        "openLoop": True,
        "perception": convert.perception_summary(rows, {"unique_tracks": unique_tracks(rows)}) if rows else
        {LOWER[a]: {"meanInView": 0.0, "maxInView": 0, "uniqueTracks": 0, "meanQueueApprox": 0.0} for a in ARMS},
        "ppo": {**controller_block(rows, "ppo", latency), "provisional": provisional, "rewardLabel": reward_label},
        "roundRobin": {**controller_block(rows, "round_robin", latency), "cycle": convert.round_robin_cycle()},
        "lqf": {**controller_block(rows, "lqf", latency), "intervalS": float(cfg["lqf_interval_s"]),
                "caveat": convert.LQF_CAVEAT},
    }


# ------------------------------------------------------------------ Metrics (types.ts)
def summary(rows: list[dict], mode: str, latency: dict | None) -> dict:
    """ControllerSummary for the time `mode` was in force."""
    block = controller_block(rows, mode, latency)
    mine = [r for r in rows if r["mode"] == mode]
    total_q = [sum(r["queue"]["approx_vehicles"][a] for a in ARMS) for r in mine]
    tracks = unique_tracks(mine) if mine else {a: 0 for a in ARMS}
    return {
        "avgWaitS": None,
        "avgQueue": round(sum(total_q) / len(total_q), 2) if total_q else 0.0,
        "throughputPerH": None,
        "switchesPerH": block["switchesPerH"],
        "vehiclesDetected": sum(tracks.values()),
        "perArm": {LOWER[a]: {"throughputPerH": None, "avgWaitS": None, "share": block["share"][LOWER[a]]}
                   for a in ARMS},
    }


def queue_series(rows: list[dict], time_key: str, step: float = 5.0) -> list[dict]:
    """Total approx. queue per 5 s, under whichever of PPO / round robin was running (else null)."""
    bins: dict[float, dict] = {}
    for r in rows:
        t = float(int(r[time_key] // step) * step)
        b = bins.setdefault(t, {"ppo": [], "round_robin": []})
        if r["mode"] in b:
            b[r["mode"]].append(sum(r["queue"]["approx_vehicles"][a] for a in ARMS))
    mean = lambda xs: round(sum(xs) / len(xs), 2) if xs else None  # noqa: E731
    return [{"t": t, "ppo": mean(b["ppo"]), "roundRobin": mean(b["round_robin"])} for t, b in sorted(bins.items())]


def metrics(rows: list[dict], range_: str, horizon_s: float, decisions: dict, latency: dict | None) -> dict:
    time_key = "t_s" if range_ == "clip" else "session_s"
    if range_ == "session":
        # Across clip loops t_s restarts at 0; measure on the session clock instead.
        rows = [dict(r, t_s=r["session_s"]) for r in rows]
    return {
        "range": range_,
        "horizonS": round(horizon_s, 1),
        "ppo": summary(rows, "ppo", latency),
        "roundRobin": summary(rows, "round_robin", latency),
        "queueSeries": queue_series(rows, time_key),
        "decisions": decisions,
    }
