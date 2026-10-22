"""Check that a replay run reproduces a reference run (and the UI data) over a clip span.

    .venv/Scripts/python scripts/compare_traces.py out/<new run> out/<reference run> [--until 120]

Compares trace.jsonl row by row for t_s < --until, ignoring the timing fields
(latency_ms, perception_latency_ms), then checks the new run's decisions against the
mode's public/data timeline (convert.py output). Exit 1 on any difference.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bridge_common import load_config, node_data_dir  # noqa: E402

TIMING_FIELDS = ("latency_ms", "perception_latency_ms")
TIMELINE = {"ppo": "ppo_timeline.json", "lqf": "lqf_timeline.json", "round_robin": "round_robin_timeline.json"}


def rows(run: Path, until: float) -> list[dict]:
    out = []
    with (run / "trace.jsonl").open(encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if r["t_s"] >= until - 1e-9:
                break
            for k in TIMING_FIELDS:
                r.pop(k, None)
            out.append(r)
    return out


def diff(a, b, path="") -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            out += diff(a.get(k, "<missing>"), b.get(k, "<missing>"), f"{path}.{k}")
        return out
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in diff(x, y, f"{path}[{i}]")]
    return [] if a == b else [f"{path}: {a!r} != {b!r}"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("new", type=Path)
    ap.add_argument("reference", type=Path)
    ap.add_argument("--until", type=float, default=120.0)
    args = ap.parse_args(argv)
    new, ref = rows(args.new, args.until), rows(args.reference, args.until)
    problems = []
    if len(new) != len(ref):
        problems.append(f"row count {len(new)} != {len(ref)}")
    for a, b in zip(new, ref):
        d = diff(a, b)
        if d:
            problems.append(f"step {a['step']} t={a['t_s']}: " + "; ".join(d[:5]))
    print(f"[compare] trace: {len(new)} rows < {args.until} s, {len(problems)} differing")

    mode = json.loads((args.new / "manifest.json").read_text(encoding="utf-8"))["mode"]
    timeline = json.loads((node_data_dir(load_config()) / TIMELINE[mode]).read_text(encoding="utf-8"))["timeline"]
    decisions = [r for r in new if r["decision_point"]]
    checked = 0
    for r in decisions:
        dec = r["decision"]
        if mode == "round_robin":
            continue
        phase = dec.get("governed_phase") or dec["phase"]
        # The segment in force just after this decision's clearance (or the extended one).
        at = r["t_s"] + (5.0 if dec["switch"] else 0.0)
        seg = max((s for s in timeline if s["t"] <= at + 1e-6), key=lambda s: s["t"])
        arms = sorted(a.lower() for a in dec["phase_green_arms"])
        ok = sorted(seg["arms"]) == arms and (seg.get("phase") in (None, phase))
        if dec["switch"]:
            ok = ok and seg.get("decisionT") is not None and abs(seg["decisionT"] - r["t_s"]) < 1e-6
        else:
            ok = ok and (r["t_s"] in seg.get("extendedAt", []) or seg.get("decisionT") is None)
        checked += 1
        status = "ok" if ok else "MISMATCH"
        print(f"[compare] decision t={r['t_s']:6.1f} {phase:13s} arms={arms} switch={dec['switch']} -> "
              f"public/data segment t={seg['t']} arms={seg['arms']} {status}")
        if not ok:
            problems.append(f"decision at {r['t_s']} does not match {TIMELINE[mode]}")
    for p in problems[:20]:
        print("  " + p)
    print(f"[compare] {'MATCH' if not problems else 'DIFFERENT'}: {checked} decisions checked against "
          f"public/data/{TIMELINE[mode]}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
