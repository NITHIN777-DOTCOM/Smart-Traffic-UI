"""Do two replay runs make the same decisions? (For performance settings: frames differ, decisions must not.)

    .venv/Scripts/python scripts/compare_decisions.py out/<candidate run> out/<default run> [--until 120]

Compares, decision by decision for t < --until: clip time (within half an observation
interval), the phase the model proposed, the phase applied after the governor, whether it
switched, and the governor rule. Exit 1 on any difference.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def decisions(run: Path, until: float) -> list[dict]:
    out = []
    with (run / "trace.jsonl").open(encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if r["t_s"] >= until - 1e-9:
                break
            if r["decision_point"]:
                d = r["decision"]
                out.append({"t": r["t_s"], "proposed": d.get("proposed_phase"),
                            "applied": d.get("governed_phase") or d.get("phase"),
                            "switch": d.get("switch"), "rule": d.get("override_rule")})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("candidate", type=Path)
    ap.add_argument("reference", type=Path)
    ap.add_argument("--until", type=float, default=120.0)
    args = ap.parse_args(argv)
    a, b = decisions(args.candidate, args.until), decisions(args.reference, args.until)
    same = len(a) == len(b)
    for x, y in zip(a, b):
        ok = abs(x["t"] - y["t"]) < 0.5 and all(x[k] == y[k] for k in ("proposed", "applied", "switch", "rule"))
        same &= ok
        print(f"  t={x['t']:6.2f} {x['proposed']}->{x['applied']} switch={x['switch']} rule={x['rule']}   "
              f"default t={y['t']:6.2f} {y['proposed']}->{y['applied']} switch={y['switch']} rule={y['rule']}   "
              f"{'same' if ok else 'DIFFERENT'}")
    if len(a) != len(b):
        print(f"  {len(a)} decisions vs {len(b)}")
    print(f"[decisions] {'SAME' if same else 'DIFFERENT'}: {args.candidate.name} vs {args.reference.name} (< {args.until:g} s)")
    return 0 if same else 1


if __name__ == "__main__":
    raise SystemExit(main())
