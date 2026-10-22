from src.state.traffic_state import TrafficState
from typing import Tuple
from src.baselines.base import Controller
from src.baselines.demand import phase_demand_scores

class AdaptiveSimpleController(Controller):
    """
    Simple Webster's formula-based adaptive controller.
    """
    def __init__(self, cycle_length: float = 90.0, lost_time: float = 10.0):
        self.cycle_length = cycle_length
        self.lost_time = lost_time
        
        self.current_phase = 0
        self.time_in_phase = 0.0
        self.current_target_duration = 30.0 # Default start

    def get_action(self, state: TrafficState, delta_t: float = 1.0) -> Tuple[int, float]:
        # One invocation represents one completed control decision; the
        # environment itself advances by the returned duration. Cycle through
        # the four green actions and allocate their green time by demand.
        # Phase demand is aggregated across the two compatible approaches and
        # their through/protected movement split.  Indexing an arbitrary lane
        # by phase would make a duration depend on lane-list ordering rather
        # than the movement the phase actually serves.
        demands = phase_demand_scores(state)
        phase = self.current_phase
        self.current_phase = (self.current_phase + 1) % 4
        if not demands or sum(demands) == 0:
            self.current_target_duration = 30.0
            return phase, self.current_target_duration
            
        total_demand = sum(demands)
        
        phase_demand = demands[phase]
        
        effective_green = self.cycle_length - self.lost_time
        target_duration = max(10.0, effective_green * (phase_demand / total_demand))
        
        self.current_target_duration = target_duration
        return phase, self.current_target_duration

    def reset(self) -> None:
        self.current_phase = 0
        self.time_in_phase = 0.0
        self.current_target_duration = 30.0
