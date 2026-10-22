from typing import Tuple
from src.baselines.base import Controller

class FixedTimeController(Controller):
    """
    Standard fixed-cycle controller for baseline comparison.
    Alternates phases with fixed durations.
    """
    def __init__(self, cycle_times: dict = None):
        if cycle_times is None:
            self.cycle_times = {
                0: 30.0, 1: 30.0, 2: 30.0, 3: 30.0,
            }
        else:
            self.cycle_times = cycle_times
            
        self.current_phase = 0
        self.time_in_phase = 0.0

    def step(self, delta_t: float = 1.0) -> Tuple[int, float]:
        """
        Returns (target_phase, duration_to_hold)
        """
        self.time_in_phase += delta_t
        
        target_duration = self.cycle_times[self.current_phase]
        
        if self.time_in_phase >= target_duration:
            self.current_phase = (self.current_phase + 1) % len(self.cycle_times)
            self.time_in_phase = 0.0
            
        return self.current_phase, self.cycle_times[self.current_phase]

    def get_action(self, state) -> Tuple[int, float]:
        # One call is one control decision. Yellow/all-red are inserted by the
        # environment and are not action phases in MultiDiscrete([4, 4]).
        phase = self.current_phase
        duration = self.cycle_times[phase]
        self.current_phase = (self.current_phase + 1) % len(self.cycle_times)
        return phase, duration

    def reset(self) -> None:
        self.current_phase = 0
        self.time_in_phase = 0.0
