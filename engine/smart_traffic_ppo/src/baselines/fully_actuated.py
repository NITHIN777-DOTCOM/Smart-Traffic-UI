from src.baselines.base import Controller
from src.baselines.demand import phase_demand_scores


class FullyActuatedController(Controller):
    """Gap-out approximation at the environment's decision granularity."""

    name = "fully_actuated_gap_out"

    def __init__(self, gap_threshold: float = 0.05, switch_ratio: float = 1.15):
        self.gap_threshold = float(gap_threshold)
        self.switch_ratio = float(switch_ratio)
        self.current_phase = 0

    def reset(self):
        self.current_phase = 0

    def get_action(self, state):
        scores = phase_demand_scores(state)
        best = max(range(len(scores)), key=lambda i: (scores[i], -i))
        current = scores[self.current_phase]
        if current <= self.gap_threshold or scores[best] > current * self.switch_ratio:
            self.current_phase = best
        # Probe demand at the minimum-green cadence so an active movement is
        # held only while it remains competitive, then can gap out promptly.
        return self.current_phase, 15.0
