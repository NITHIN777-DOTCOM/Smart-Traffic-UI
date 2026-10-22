"""Live signal segments -> UI `Decision` objects (src/data/types.ts), one clip loop at a time.

The rules are convert.signal_segments(), applied row by row instead of after the run: a
switch at decision time d ends the running green at d, shows yellow [d, d+yellow) and
all-red [d+yellow, d+yellow+all_red), and the new green starts after; choosing the
running phase again (or a decision that failed) extends the green.

The open (running) segment is sent with yellowS = allRedS = 0 and durationS reaching the
next scheduled decision, so the UI keeps it green and counts down to that decision; it is
sent again, final, when the next switch closes it. A segment's `t` identifies it within a loop.
"""
from __future__ import annotations

import convert


def _shift(seg: dict, by: float) -> dict:
    out = dict(seg, t=round(seg["t"] - by, 3), extendedAt=[round(x - by, 3) for x in seg["extendedAt"]])
    if out["decisionT"] is not None:
        out["decisionT"] = round(out["decisionT"] - by, 3)
    return out


class LiveTimeline:
    def __init__(self, yellow_s: float, all_red_s: float):
        self.yellow_s, self.all_red_s = float(yellow_s), float(all_red_s)
        self.closed: list[dict] = []
        self.cur: dict | None = None
        self.next_decision_t = 0.0

    def start(self, arms: list[str], phase: str | None, row: dict) -> None:
        """The segment in force at the first row (the assumed initial green)."""
        self.closed = []
        self.cur = {"t": 0.0, "arms": convert._arms(arms), "phase": phase, "decisionT": None,
                    "source": "assumed_initial_state", "extendedAt": [], "decision": None, "row": row}

    def restart(self, clip_s: float) -> None:
        """New clip loop: keep the segments still in force, shifted to the new loop's clock."""
        keep = self.closed[-1:]
        self.closed = [_shift(s, clip_s) for s in keep]
        self.cur = _shift(self.cur, clip_s)
        self.next_decision_t = max(0.0, self.next_decision_t - clip_s)

    def on_row(self, row: dict, next_decision_t: float) -> list[dict]:
        """Feed one trace row; returns the UI decisions that changed (oldest first)."""
        self.next_decision_t = next_decision_t
        if not row["decision_point"]:
            return []
        dec = row["decision"]
        t = row["t_s"]
        cur = self.cur
        if dec.get("error") or not dec.get("switch"):
            cur["extendedAt"].append(t)
            if cur["decision"] is None:
                cur["decision"] = dec
            return [self.ui(cur, open_=True)]
        cur.update(durationS=round(t - cur["t"], 3), yellowS=self.yellow_s, allRedS=self.all_red_s)
        self.closed.append(cur)
        self.closed = self.closed[-200:]
        self.cur = {"t": round(t + self.yellow_s + self.all_red_s, 3), "arms": convert._arms(dec["phase_green_arms"]),
                    "phase": convert.applied_phase(dec), "decisionT": t, "source": f"{dec['controller']}_decision",
                    "extendedAt": [], "decision": dec, "row": row}
        return [self.ui(cur), self.ui(self.cur, open_=True)]

    def ui(self, seg: dict, open_: bool = False) -> dict:
        if open_:
            seg = dict(seg, durationS=round(max(0.0, self.next_decision_t - seg["t"]), 3), yellowS=0.0, allRedS=0.0)
        return convert.to_ui_decisions([seg], [seg["row"]])[0]

    def all_ui(self) -> list[dict]:
        """Every segment of this loop, oldest first (the open one last)."""
        return [self.ui(s) for s in self.closed] + ([self.ui(self.cur, open_=True)] if self.cur else [])

    def segments(self) -> list[dict]:
        """Internal segments (with their decisions), for the metrics."""
        return [*self.closed, *([self.cur] if self.cur else [])]
