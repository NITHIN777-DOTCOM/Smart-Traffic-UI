from src.baselines.base import Controller
from src.baselines.demand import demand_duration, phase_demand_scores


class LongestQueueFirstController(Controller):
    """Serve the compatible movement group with the largest queued demand."""

    name = "longest_queue_first"

    def get_action(self, state):
        scores = phase_demand_scores(state)
        phase = max(range(len(scores)), key=lambda i: (scores[i], -i))
        return phase, demand_duration(scores[phase])
