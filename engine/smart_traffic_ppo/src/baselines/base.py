"""Common, deterministic controller contract for evaluation baselines."""
from abc import ABC, abstractmethod
from typing import Tuple

from src.state.traffic_state import TrafficState


class Controller(ABC):
    """A non-learning signal controller returning ``(phase, seconds)``."""

    name = "controller"

    def reset(self) -> None:
        """Reset episode-local state. Stateless controllers need no override."""

    @abstractmethod
    def get_action(self, state: TrafficState) -> Tuple[int, float]:
        raise NotImplementedError
