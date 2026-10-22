"""
Module 8 -- Edge-case safety governor (paper Sec 7 + Sec 8 feedback loop).

This governor sits BETWEEN the PPO agent's action selection and the env's
`step()` call. It never modifies the reward; it OVERRIDES the action outright
when one of four named rules fires, exactly per this module's task list:

  Rule 1 -- All lanes empty            -> deterministic round-robin, 15s/lane.
  Rule 2 -- Near-equal densities       -> tie-break: emergency count, then
                                           time_since_last_green, then a
                                           SEEDED uniform random draw.
  Rule 3 -- Any lane's wait exceeds a
            threshold                  -> that lane gets preference even if
                                           it is the lighter lane.
  Rule 4 -- No lane may receive two
            consecutive greens         -> hard constraint applied to
                                           whatever action rules 1-3 (or the
                                           PPO, if none fired) chose.

--------------------------------------------------------------------------
ACTION-SPACE / "LANE" GRANULARITY, DOCUMENTED UP FRONT
--------------------------------------------------------------------------
The env's action space is MultiDiscrete([4, 4]): action[0] selects one of
4 GREEN PHASES (`green_phase_names`, sourced from intersection.phases.json
/ PHASE_NAMES -- typically ["NS-green", "NS-left", "EW-green", "EW-left"]),
not one of 4 independent per-approach signals. NS-phases serve North+South
simultaneously; EW-phases serve East+West simultaneously. The paper's rules
are phrased per "lane"/"approach" (4 of them: North/East/South/West), which
does not map 1:1 onto the 4 actions the agent can pick.

This governor resolves that mismatch by reasoning at the APPROACH level
(matching `TrafficState.approaches`, which is what rules 1-3 need: density,
queue, wait, emergency_count, time_since_last_green are all per-approach
fields) and only translating to a concrete phase name at the very end:
  - Each approach belongs to a GROUP: North/South -> "NS", East/West -> "EW"
    (`_APPROACH_GROUP`).
  - When the governor picks an approach to prioritise, the group's non-left
    ("<GROUP>-green") phase is requested UNLESS the PPO's own action already
    targeted that same group, in which case the PPO's more specific choice
    (straight vs. left) is preserved -- the governor overrides *which group*
    gets served, not the agent's left-turn-vs-straight judgement, unless it
    has no reason to prefer either.
  - Rule 4 ("no lane may receive two consecutive greens") is therefore also
    interpreted at the GROUP level: a GROUP may not be granted two greens in
    a row. Concretely: if the final chosen phase differs from the currently
    active phase (a real switch is being requested) AND the switch target's
    group equals the CURRENTLY ACTIVE phase's group (e.g. NS-green -> NS-left
    is a switch that keeps serving NS while EW starves), the governor forces
    the OTHER group instead. Extending the SAME phase (no switch requested at
    all) is not "two greens" -- it's one continuing green -- and is never
    touched by Rule 4.

--------------------------------------------------------------------------
RULE PRECEDENCE (chosen order, and why)
--------------------------------------------------------------------------
Evaluated in this order inside `decide()`:

  1. Rule 1 (all lanes empty)      -- highest. If literally nothing needs to
     move, no other rule has any traffic to reason about; round-robin is the
     only sane deterministic behaviour and nothing below can outrank it.
  2. Rule 3 (wait-threshold override) -- next. This is the paper's explicit
     robustness/starvation-prevention rule ("that lane gets preference EVEN
     IF it is the lighter lane") -- i.e. it must be able to override density-
     based reasoning, so it must outrank Rule 2 (which is itself a
     density-based tie-break) and the raw PPO action.
  3. Rule 2 (near-equal-density tie-break) -- next. Only relevant once we
     know no approach is in a hard starvation/wait state; it decides which
     of several comparably-loaded approaches should get priority instead of
     leaving that ambiguous decision entirely to the PPO.
  4. PPO's own action, unmodified -- if none of 1-3 fired, the agent's
     choice is trusted outright (this module's explicit "PPO learns the best
     valid action" design principle, carried over from Module 7's reward).
  5. Rule 4 (no two consecutive greens) -- ALWAYS evaluated last, as a hard
     safety CONSTRAINT layered on top of whatever the previous four steps
     produced (including an untouched PPO action). Rules 1-3 already know
     about starvation/fairness, but only Rule 4 knows about the *immediately
     preceding* phase, so it is the correct final veto rather than another
     candidate in the same priority chain.

If Rule 4 vetoes a Rule-1/2/3 choice, the OVERRIDE RECORD's `rule` field
lists every rule that fired for that decision (e.g. "rule3_wait_threshold
+rule4_no_consecutive_green"), so ablation/logging can distinguish "PPO was
fine, only Rule 4 nudged the group" from "PPO was already overridden for a
substantive reason".

--------------------------------------------------------------------------
SEC 8 FEEDBACK LOOP -- CONCRETE INTERPRETATION (the paper does not specify
this precisely; documented here rather than left ambiguous)
--------------------------------------------------------------------------
`update_feedback(state, info)` must be called by the training/eval loop
immediately after `env.step(final_action)` returns (i.e. once per signal
cycle/decision, using the POST-step state and the env's `info` dict). It:

  1. Updates `_last_active_group` from `info['phase']` -- so the NEXT
     `decide()` call's Rule 4 check is always based on the phase the env
     actually holds now, not the phase the governor merely requested (which
     could have been ignored by the env's own min_green enforcement --
     `info['switch_ignored']`).
  2. Updates a bounded rolling per-approach starvation counter
     (`_starvation_streak[approach]`): incremented when that approach's
     POST-step `time_since_last_green` exceeds `starvation_watch_fraction *
     wait_threshold`-equivalent watch-zone, reset to 0 otherwise. This is
     the "re-evaluate conditions after each cycle" the paper gestures at:
     a single instantaneous reading only tells you "this lane is currently
     waiting a while"; the rolling streak tells you "this lane has been
     hovering near the danger zone for N consecutive cycles", which is used
     to ADAPT the effective per-approach wait threshold for Rule 3 (see
     `_effective_wait_threshold`): every `feedback_patience` consecutive
     watch-zone cycles without relief, that approach's effective threshold
     is tightened by `feedback_decay` (floored at `min_wait_threshold`), so
     a chronically-neglected approach becomes increasingly likely to trigger
     Rule 3 on the NEXT decision even before it would have crossed the
     original static threshold. This is genuine "online adaptation" driven
     by accumulated history, not just a single-step snapshot.
  3. Appends this decision's override record (rule fired or None) to a
     bounded `deque(maxlen=history_window)` -- the basis for
     `get_override_rate()` / `get_rule_counts()`, the first-class metrics
     task 4 requires.

Bookkeeping-only concerns (2)/(3) update every call; (1) is what actually
changes a future `decide()` outcome, exactly matching this module's
docstring claim that governor state "informs its own future decisions, not
just reacts to a single instantaneous snapshot".
"""
from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from src.state.traffic_state import ApproachState, TrafficState

_APPROACH_GROUP = {"North": "NS", "South": "NS", "East": "EW", "West": "EW"}
_GROUP_APPROACHES = {"NS": ["North", "South"], "EW": ["East", "West"]}
_ALL_APPROACHES = ["North", "East", "South", "West"]

RULE1 = "rule1_all_empty_round_robin"
RULE2 = "rule2_near_equal_tiebreak"
RULE3 = "rule3_wait_threshold"
RULE4 = "rule4_no_consecutive_green"


@dataclass
class GovernorConfig:
    """Every threshold the governor uses, mirroring how RewardFunction /
    PPO expose their knobs via configs/*.yaml (see configs/safety.yaml)."""
    empty_density_threshold: float = 0.05
    empty_queue_threshold: float = 0.05
    round_robin_duration: float = 15.0
    near_equal_epsilon: float = 0.05
    wait_threshold: float = 0.8            # normalized avg_waiting_time in [0,1]
    min_wait_threshold: float = 0.4        # floor for the adaptive threshold (feedback loop)
    starvation_watch_fraction: float = 0.5  # fraction of wait_threshold that counts as "watch zone"
    feedback_patience: int = 3             # consecutive watch-zone cycles before tightening
    feedback_decay: float = 0.9            # multiplicative tightening per patience window
    history_window: int = 200              # rolling override-history length for metrics
    seed: int = 0
    # ---- Per-rule enable switches (plan Phase 7 / Module 10 ablation) ----
    # All default True == unchanged behaviour. Flip one to False to ablate
    # exactly that paper Sec-7 rule while keeping the other three active.
    # Rule 1 is measured-dead (fires 0/110 decisions in every tested config)
    # but retained; see configs/safety.yaml.
    rule1_all_empty_round_robin: bool = True
    rule2_near_equal_tiebreak: bool = True
    rule3_wait_threshold: bool = True
    rule4_no_consecutive_green: bool = True


@dataclass
class OverrideRecord:
    step: int
    overridden: bool
    rules: List[str] = field(default_factory=list)
    chosen_approach: Optional[str] = None
    ppo_group: Optional[str] = None
    final_group: Optional[str] = None
    action_changed: bool = False


class EdgeCaseGovernor:
    """Deterministic safety layer overriding the PPO's chosen action.

    Usage (see `governor_context_from_env()` below for building `env_context`):

        governor = EdgeCaseGovernor(GovernorConfig(seed=42))
        ...
        current_state = env.get_state()
        env_context = governor_context_from_env(env)
        final_action, override_info = governor.decide(ppo_action, current_state, env_context)
        obs, reward, terminated, truncated, info = env.step(final_action)
        governor.update_feedback(env.get_state(), info)
    """

    def __init__(self, config: Optional[GovernorConfig] = None):
        self.cfg = config or GovernorConfig()
        self._rng = np.random.default_rng(self.cfg.seed)
        self._round_robin_idx = 0
        self._last_active_group: Optional[str] = None
        self._starvation_streak: Dict[str, int] = {a: 0 for a in _ALL_APPROACHES}
        self._effective_wait_threshold: Dict[str, float] = {
            a: self.cfg.wait_threshold for a in _ALL_APPROACHES
        }
        self._history: deque = deque(maxlen=self.cfg.history_window)
        self._rule_counts: Dict[str, int] = {RULE1: 0, RULE2: 0, RULE3: 0, RULE4: 0}
        self._decisions_made = 0
        self._step_counter = 0
        self._action_changes = 0

    # ------------------------------------------------------------------ #
    # Tie-break helper (Rule 2's ordering, also reused by Rule 3/4 when
    # more than one candidate approach qualifies)
    # ------------------------------------------------------------------ #
    def _tiebreak(self, candidates: Sequence[ApproachState]) -> ApproachState:
        """Emergency-vehicle count (desc), then time_since_last_green
        (desc, i.e. more-starved wins), then a SEEDED uniform random draw --
        exactly the paper's documented 3-level tie-break chain."""
        if len(candidates) == 1:
            return candidates[0]

        max_emergency = max(a.emergency_count for a in candidates)
        tied = [a for a in candidates if a.emergency_count == max_emergency]
        if len(tied) == 1:
            return tied[0]

        max_starved = max(a.time_since_last_green for a in tied)
        tied2 = [a for a in tied if a.time_since_last_green == max_starved]
        if len(tied2) == 1:
            return tied2[0]

        # Deterministic-given-seed random draw, sorted by name first so the
        # RNG draw is reproducible regardless of dict/list ordering upstream.
        tied2_sorted = sorted(tied2, key=lambda a: a.approach_name)
        idx = int(self._rng.integers(0, len(tied2_sorted)))
        return tied2_sorted[idx]

    # ------------------------------------------------------------------ #
    # GOVERNOR DIAGNOSIS PASS 2 -- "the PPO already satisfies this rule"
    # ------------------------------------------------------------------ #
    def _ppo_already_satisfies(self, candidates: Sequence[ApproachState],
                               ppo_group: str) -> bool:
        """True when the PPO's own proposed GROUP already contains a qualifying
        approach for the rule under consideration, so overriding it would
        change the executed action without changing what the rule asked for.

        WHY THIS EXISTS (measured, not stylistic). Rules 2 and 3 both pick a
        single winner via `_tiebreak()` across ALL qualifying approaches and
        then force that winner's group. When two or more approaches qualify in
        DIFFERENT groups -- the common case under v2, where the two approaches
        of a group move together and therefore qualify together -- the
        tie-break can land on the group the PPO did not pick even though the
        PPO's group also contains a fully qualifying approach. The rule's own
        stated requirement ("a starved lane must get preference" / "break the
        density tie") is already met by the PPO's choice in that situation, so
        the override buys nothing and costs a mislabeled PPO transition.

        Measured on a fixed 110-decision trajectory (normal, seed 42): this
        single condition is worth more override reduction than any threshold
        change -- see GOVERNOR_DIAGNOSIS_AND_FIX.md.

        EMERGENCY PRIORITY IS PRESERVED: deferral is refused whenever a
        qualifying approach OUTSIDE the PPO's group carries strictly more
        emergency vehicles than the best qualifying approach inside it, which
        is exactly the case `_tiebreak()`'s first level exists to protect.
        """
        inside = [a for a in candidates if _APPROACH_GROUP[a.approach_name] == ppo_group]
        if not inside:
            return False
        best_inside = max(a.emergency_count for a in inside)
        best_overall = max(a.emergency_count for a in candidates)
        return best_inside >= best_overall

    def _round_robin_next(self) -> str:
        approach = _ALL_APPROACHES[self._round_robin_idx % len(_ALL_APPROACHES)]
        self._round_robin_idx += 1
        return approach

    def _duration_to_bucket(self, seconds: float, duration_map: Dict[int, float]) -> int:
        """Nearest duration bucket to a target number of seconds -- used
        when a rule requests a specific duration (e.g. Rule 1's 15s)
        rather than deferring to the PPO's own duration choice."""
        items = sorted(duration_map.items(), key=lambda kv: abs(kv[1] - seconds))
        return items[0][0]

    @staticmethod
    def _main_phase_name(group: str, green_phase_names: Sequence[str]) -> str:
        """Return the through/main phase, accepting legacy sidecars too."""
        for suffix in ("through", "green"):
            candidate = f"{group}-{suffix}"
            if candidate in green_phase_names:
                return candidate
        raise ValueError(f"No main phase for {group} in {green_phase_names}")

    # ------------------------------------------------------------------ #
    # Main decision entry point
    # ------------------------------------------------------------------ #
    def decide(self, ppo_action, state: TrafficState, env_context: dict) -> Tuple[np.ndarray, dict]:
        self._step_counter += 1
        green_phase_names: List[str] = env_context["green_phase_names"]
        duration_map: Dict[int, float] = env_context["duration_map"]
        current_green_name: Optional[str] = env_context["current_green_name"]

        ppo_phase_idx = int(ppo_action[0]) % len(green_phase_names)
        ppo_duration_idx = int(ppo_action[1]) % len(duration_map)
        ppo_phase_name = green_phase_names[ppo_phase_idx]
        ppo_group = "NS" if ppo_phase_name.startswith("NS") else "EW"

        approaches: Dict[str, ApproachState] = {a.approach_name: a for a in state.approaches}
        rules_fired: List[str] = []

        chosen_group: Optional[str] = None
        chosen_approach: Optional[ApproachState] = None
        chosen_duration_idx: Optional[int] = None

        # ---- Rule 1: all lanes empty -> deterministic round-robin -------
        if approaches:
            all_empty = all(
                a.vehicle_density <= self.cfg.empty_density_threshold
                and a.queue_length <= self.cfg.empty_queue_threshold
                for a in approaches.values()
            )
        else:
            all_empty = False

        if all_empty and self.cfg.rule1_all_empty_round_robin:
            approach_name = self._round_robin_next()
            chosen_approach = approaches.get(approach_name)
            chosen_group = _APPROACH_GROUP[approach_name]
            chosen_duration_idx = self._duration_to_bucket(self.cfg.round_robin_duration, duration_map)
            rules_fired.append(RULE1)
        else:
            # ---- Rule 3: any approach's wait exceeds its (adaptive)
            # threshold -> that approach gets preference regardless of load.
            over_threshold = [
                a for a in approaches.values()
                if a.avg_waiting_time >= self._effective_wait_threshold.get(a.approach_name, self.cfg.wait_threshold)
            ]
            if (self.cfg.rule3_wait_threshold and over_threshold
                    and not self._ppo_already_satisfies(over_threshold, ppo_group)):
                chosen_approach = self._tiebreak(over_threshold)
                chosen_group = _APPROACH_GROUP[chosen_approach.approach_name]
                rules_fired.append(RULE3)
            elif self.cfg.rule2_near_equal_tiebreak and not over_threshold and len(approaches) >= 2:
                # ---- Rule 2: near-equal densities -> tie-break ----------
                ranked = sorted(approaches.values(), key=lambda a: a.vehicle_density, reverse=True)
                top = ranked[0]
                tied = [a for a in ranked if abs(a.vehicle_density - top.vehicle_density) <= self.cfg.near_equal_epsilon]
                if len(tied) >= 2 and not self._ppo_already_satisfies(tied, ppo_group):
                    chosen_approach = self._tiebreak(tied)
                    chosen_group = _APPROACH_GROUP[chosen_approach.approach_name]
                    rules_fired.append(RULE2)

        overridden_by_1_2_3 = chosen_group is not None
        if not overridden_by_1_2_3:
            # No trigger -- trust the PPO's own action outright.
            final_phase_name = ppo_phase_name
            final_group = ppo_group
            final_duration_idx = ppo_duration_idx
        else:
            # Prefer the PPO's own sub-phase (straight vs. left) if it
            # already agrees on the group; otherwise default to the
            # straight-through green for the chosen group.
            final_group = chosen_group
            final_phase_name = (ppo_phase_name if ppo_group == chosen_group
                                else self._main_phase_name(chosen_group, green_phase_names))
            final_duration_idx = ppo_duration_idx if chosen_duration_idx is None else chosen_duration_idx

        # ---- Rule 4: no lane (group) may receive two consecutive greens -
        # A "switch" is being requested iff the final phase name differs
        # from the currently active one. Only a real switch can violate
        # "two consecutive greens"; extending the same phase cannot.
        is_switch = final_phase_name != current_green_name
        # Replay/actuation transitions can have no active green. Never invent
        # a group during all-red/yellow just to apply the switch-duration cap.
        current_group = ("NS" if current_green_name.startswith("NS") else "EW"
                         ) if current_green_name is not None else None
        if self.cfg.rule4_no_consecutive_green and is_switch and final_group == current_group:
            alt_group = "EW" if final_group == "NS" else "NS"
            alt_candidates = [approaches[a] for a in _GROUP_APPROACHES[alt_group] if a in approaches]
            if alt_candidates:
                chosen_approach = self._tiebreak(alt_candidates)
            final_group = alt_group
            final_phase_name = self._main_phase_name(alt_group, green_phase_names)
            rules_fired.append(RULE4)

        final_phase_idx = green_phase_names.index(final_phase_name)
        final_action = np.array([final_phase_idx, final_duration_idx], dtype=np.int64)

        overridden = len(rules_fired) > 0
        # `overridden` means A RULE FIRED. That is NOT the same as "the PPO's
        # action was actually replaced": rules 2/3 preserve the PPO's own
        # phase whenever they agree on the group, so a fired rule can leave
        # the executed action byte-identical. Only `action_changed` decisions
        # create the (state, a_ppo, reward-from-a_governor) mismatch in PPO's
        # Memory, so it -- not the override rate -- is the number that
        # quantifies the credit-assignment problem. Both are now reported.
        action_changed = (int(final_phase_idx) != ppo_phase_idx
                          or int(final_duration_idx) != ppo_duration_idx)
        if action_changed:
            self._action_changes += 1
        if overridden:
            for r in rules_fired:
                self._rule_counts[r] = self._rule_counts.get(r, 0) + 1

        # Paper Sec 5.5/Module 4 hook: mark the approach the governor is
        # actively prioritising for an emergency vehicle, so downstream
        # consumers (logging, CMNN features, visualisation) can see it was
        # an emergency override, not just a generic one. Mutates the
        # ApproachState objects in `state` in place (they are the live
        # dataclass instances the caller already holds a reference to).
        for a in state.approaches:
            a.emergency_override_status = 0.0
        if overridden and chosen_approach is not None and chosen_approach.emergency_count > 0:
            if chosen_approach.approach_name in approaches:
                approaches[chosen_approach.approach_name].emergency_override_status = 1.0

        record = OverrideRecord(
            step=self._step_counter, overridden=overridden, rules=list(rules_fired),
            chosen_approach=chosen_approach.approach_name if chosen_approach is not None else None,
            ppo_group=ppo_group, final_group=final_group,
            action_changed=action_changed,
        )
        self._history.append(record)
        self._decisions_made += 1

        override_info = {
            "overridden": overridden,
            "action_changed": action_changed,
            "rule": "+".join(rules_fired) if rules_fired else None,
            "rules": list(rules_fired),
            "chosen_approach": record.chosen_approach,
            "ppo_group": ppo_group,
            "final_group": final_group,
            "ppo_action": (ppo_phase_idx, ppo_duration_idx),
            "final_action": (int(final_phase_idx), int(final_duration_idx)),
        }
        return final_action, override_info

    # ------------------------------------------------------------------ #
    # Sec 8 feedback loop -- call once per decision, after env.step()
    # ------------------------------------------------------------------ #
    def update_feedback(self, post_state: TrafficState, info: dict) -> None:
        # (1) Track the group actually currently active, from the env's own
        # report -- correct even if the env ignored our requested switch
        # (info['switch_ignored']).
        phase_name = info.get("phase")
        if phase_name:
            self._last_active_group = "NS" if str(phase_name).startswith("NS") else "EW"

        # (2)/(3) Rolling per-approach starvation streak -> adaptive Rule-3
        # threshold tightening.
        watch_level = self.cfg.starvation_watch_fraction * self.cfg.wait_threshold
        for a in post_state.approaches:
            name = a.approach_name
            if a.time_since_last_green >= watch_level:
                self._starvation_streak[name] = self._starvation_streak.get(name, 0) + 1
            else:
                self._starvation_streak[name] = 0
                self._effective_wait_threshold[name] = self.cfg.wait_threshold

            streak = self._starvation_streak[name]
            if streak > 0 and streak % self.cfg.feedback_patience == 0:
                current = self._effective_wait_threshold.get(name, self.cfg.wait_threshold)
                tightened = max(self.cfg.min_wait_threshold, current * self.cfg.feedback_decay)
                self._effective_wait_threshold[name] = tightened

    # ------------------------------------------------------------------ #
    # First-class metrics (task 4)
    # ------------------------------------------------------------------ #
    def get_override_rate(self) -> float:
        if not self._history:
            return 0.0
        return sum(1 for r in self._history if r.overridden) / len(self._history)

    def get_action_change_rate(self) -> float:
        """Fraction of the rolling history where the EXECUTED action actually
        differed from the PPO's proposal. This -- not `get_override_rate()` --
        is the fraction of PPO transitions whose stored reward/next-state came
        from an action other than the one stored in Memory."""
        if not self._history:
            return 0.0
        return sum(1 for r in self._history if r.action_changed) / len(self._history)

    def get_rule_counts(self) -> Dict[str, int]:
        return dict(self._rule_counts)

    def get_rule_rates(self) -> Dict[str, float]:
        n = max(1, self._decisions_made)
        return {rule: count / n for rule, count in self._rule_counts.items()}

    def reset_episode(self) -> None:
        """Call at episode boundaries -- clears the "last active group"
        continuity (a fresh episode starts a fresh phase cycle) but
        deliberately PRESERVES the rolling override history / rule counts
        / seeded RNG stream, since the override-rate metric (task 4) is
        meant to be reported across an evaluation run, not reset every
        episode. Callers that want a fully independent governor per
        episode should construct a new EdgeCaseGovernor instead."""
        self._last_active_group = None
        self._round_robin_idx = 0


def governor_context_from_env(env) -> dict:
    """Build the `env_context` dict `EdgeCaseGovernor.decide()` needs from
    either SumoIntersectionEnv or SumoFreeIntersectionEnv -- both expose the
    identical attribute names (green_phase_names, duration_map,
    current_green_name), so this one helper works for both."""
    return {
        "green_phase_names": env.green_phase_names,
        "duration_map": env.duration_map,
        "current_green_name": env.current_green_name,
    }
