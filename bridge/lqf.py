"""Longest Queue First for the T-junction: the rule a traffic officer applies by eye.

At each check the arm with the longest queue gets green. No PPO, no governor.

Why not the PPO repo's src/baselines/longest_queue.py: that controller scores the four
NS/EW *movement groups*, splitting each approach's queue by `trajectory_pattern` (a
camera-estimated turn share, uncalibrated on our footage) and has no legality mask; it
picks the group with the largest summed demand, not the arm with the longest queue.
The bridge implements the arm rule below and logs that controller's pick next to it as a
diagnostic (`repo_lqf_phase`), so the two can be compared.

Rule, deterministic:
1. Longest queue = the largest `queue_length` (StateExtractor, normalised) among the arms;
   values are compared after rounding to 4 decimals, so float noise cannot pick a winner.
2. Ties: an arm that is green now wins (extending beats switching; with every queue at 0
   the current green simply continues). Otherwise the fixed order West, East, South.
3. If the winning arm is already green, the current phase is extended (no yellow).
4. Otherwise the new phase is the legal phase that serves the winning arm and the most
   total queue across all the arms it serves; a tie goes to the lower phase index
   (NS-through, NS-protected, EW-through, EW-protected). On this junction that means
   West -> EW-through (West + East together), East -> EW-through, South -> NS-through.
"""
from __future__ import annotations

ROUND = 4


def choose(queues: dict[str, float], current_phase: str | None, phase_arms: dict[str, list[str]],
           legal: dict[str, bool], phase_order: tuple[str, ...], arm_order: tuple[str, ...]) -> dict:
    """Pick the next phase. `queues` is keyed by arm name ('West', ...)."""
    q = {a: round(float(queues[a]), ROUND) for a in arm_order}
    longest = max(q.values())
    tied = [a for a in arm_order if q[a] == longest]
    green_now = set(phase_arms.get(current_phase, [])) if current_phase else set()
    on_green = [a for a in tied if a in green_now]
    winner = on_green[0] if on_green else tied[0]
    tie_rule = ("single longest" if len(tied) == 1 else
                "tie: currently green arm kept" if on_green else "tie: fixed order West, East, South")
    if winner in green_now:
        return {"phase": current_phase, "winner": winner, "extend": True, "queues": q, "tied": tied,
                "tie_rule": tie_rule}
    serving = [p for p in phase_order if legal.get(p) and winner in phase_arms[p]]
    if not serving:
        raise ValueError(f"no legal phase serves {winner}")
    best = max(serving, key=lambda p: (sum(q[a] for a in phase_arms[p] if a in q), -phase_order.index(p)))
    return {"phase": best, "winner": winner, "extend": False, "queues": q, "tied": tied, "tie_rule": tie_rule}
