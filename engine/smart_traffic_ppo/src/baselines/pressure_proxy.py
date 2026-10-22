from src.baselines.base import Controller
from src.baselines.demand import demand_duration, pressure_scores


class ApproachPressureController(Controller):
    """Single-junction incoming-pressure proxy.

    True MaxPressure subtracts measured downstream queues per movement. Those
    measurements are absent from ``TrafficState``; this controller deliberately
    does not claim to be true network-level MaxPressure.
    """

    name = "approach_pressure_proxy"
    is_proxy = True

    def get_action(self, state):
        scores = pressure_scores(state)
        phase = max(range(len(scores)), key=lambda i: (scores[i], -i))
        # Reserve a full green bucket for demand expected during the next
        # decision horizon. The caller maps it to a legal environment bucket.
        return phase, demand_duration(scores[phase], minimum=30.0)
