import numpy as np

from src.baselines.base import Controller


class RandomController(Controller):
    """Seeded random phase/duration baseline used as a lower-bound check."""

    name = "random"

    def __init__(self, seed: int = 0):
        self.seed = int(seed)
        self._rng = np.random.default_rng(self.seed)

    def reset(self):
        self._rng = np.random.default_rng(self.seed)

    def get_action(self, state):
        return int(self._rng.integers(0, 4)), (15.0, 30.0, 45.0, 60.0)[int(self._rng.integers(0, 4))]
