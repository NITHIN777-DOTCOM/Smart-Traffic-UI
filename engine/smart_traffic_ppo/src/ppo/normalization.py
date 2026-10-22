"""
Module 7 -- VecNormalize-style running observation/reward normalization.

Stable-Baselines3's `VecNormalize` is the reference design this mirrors:
- Observations are normalized with a running mean/std (Welford's parallel
  algorithm, `RunningMeanStd`), clipped to +/- `clip`.
- Reward is normalized by the running std of the *discounted return*
  (NOT reward mean-centered -- subtracting a mean from reward would change
  which actions look good/bad, since PPO cares about the SIGN and relative
  scale of reward, not its absolute level). This is the same design
  Stable-Baselines3/OpenAI Baselines use.
- Both carry `state_dict()`/`load_state_dict()` so they serialize directly
  into the PPO checkpoint (see `src/ppo/checkpoint.py`) -- training can
  resume with IDENTICAL normalization statistics, and evaluation/deployment
  can load the training statistics instead of recomputing them from
  scratch (a fresh recompute would silently renormalize observations onto a
  different scale than the one the policy was actually trained on).
- `freeze()`/`unfreeze()` control whether `normalize()` updates the running
  statistics -- evaluation must call `freeze()` so eval episodes never
  perturb the statistics the trained policy relies on.
"""
from typing import Any, Dict, Tuple

import numpy as np


class RunningMeanStd:
    """Welford/Chan parallel running mean+variance over a fixed-shape vector."""

    def __init__(self, shape: Tuple[int, ...] = (), epsilon: float = 1e-4):
        self.mean = np.zeros(shape, dtype=np.float64)
        self.var = np.ones(shape, dtype=np.float64)
        self.count = float(epsilon)

    def update(self, x: np.ndarray) -> None:
        x = np.asarray(x, dtype=np.float64)
        if self.mean.shape == ():
            # Scalar statistics (e.g. RewardNormalizer's return RMS) -- `x`
            # is a flat batch of scalar samples, not a batch of vectors.
            x = x.reshape(-1)
            batch_mean = np.mean(x)
            batch_var = np.var(x)
            batch_count = x.shape[0]
        else:
            x = np.atleast_2d(x)
            batch_mean = np.mean(x, axis=0)
            batch_var = np.var(x, axis=0)
            batch_count = x.shape[0]
        self.update_from_moments(batch_mean, batch_var, batch_count)

    def update_from_moments(self, batch_mean: np.ndarray, batch_var: np.ndarray, batch_count: float) -> None:
        delta = batch_mean - self.mean
        tot_count = self.count + batch_count

        new_mean = self.mean + delta * batch_count / tot_count
        m_a = self.var * self.count
        m_b = batch_var * batch_count
        m2 = m_a + m_b + np.square(delta) * self.count * batch_count / tot_count
        new_var = m2 / tot_count

        self.mean = new_mean
        self.var = new_var
        self.count = tot_count

    def state_dict(self) -> Dict[str, Any]:
        return {
            "mean": self.mean.tolist(),
            "var": self.var.tolist(),
            "count": float(self.count),
        }

    def load_state_dict(self, d: Dict[str, Any]) -> None:
        self.mean = np.array(d["mean"], dtype=np.float64)
        self.var = np.array(d["var"], dtype=np.float64)
        self.count = float(d["count"])


class ObservationNormalizer:
    """Running-mean/std normalization of the raw observation vector."""

    # Lower bound on a feature's running VARIANCE when normalizing.
    #
    # 52% of this project's 115 observation features are exactly constant for
    # a given network topology (`incident_flag`, `camera_confidence_score`,
    # the `day_of_week` cyclicals, `intersection_connectivity`, ...). For such
    # a feature the running variance converges toward 0, so the divisor
    # sqrt(var + 1e-8) shrinks to ~1e-4 and the ONLY thing left in the
    # numerator -- float-representation noise of order 1e-9 -- gets amplified
    # by ~1e5 and slams into the +/-10 clip. Measured: a feature held at a
    # constant value for 5000 steps normalized to +10.0, i.e. full scale, from
    # numerical dust. The policy then sees a dead field screaming.
    #
    # Flooring the variance at 1e-6 (std 1e-3) makes that impossible: noise of
    # 1e-9 maps to 1e-6, which is nothing. It is far below the variance of any
    # genuinely informative feature in a [0, n_lanes]-bounded observation, so
    # real signals normalize exactly as before -- and a constant feature that
    # LATER becomes real (as `trajectory_pattern` just did) still produces a
    # large, correctly-signed value once its variance rises above the floor.
    #
    # This is a normalization-robustness fix, not a pruning decision: no
    # feature is added, removed or reordered, and the PPO update is untouched.
    MIN_VAR = 1e-6

    def __init__(self, shape: Tuple[int, ...], clip: float = 10.0, epsilon: float = 1e-8,
                 training: bool = True, min_var: float = MIN_VAR):
        self.rms = RunningMeanStd(shape=shape)
        self.clip = float(clip)
        self.epsilon = float(epsilon)
        self.min_var = float(min_var)
        self.training = training

    def normalize(self, obs: np.ndarray, update: bool = True) -> np.ndarray:
        obs = np.asarray(obs, dtype=np.float64)
        if update and self.training:
            self.rms.update(obs)
        var = np.maximum(self.rms.var, self.min_var)
        norm = (obs - self.rms.mean) / np.sqrt(var + self.epsilon)
        norm = np.clip(norm, -self.clip, self.clip)
        return norm.astype(np.float32)

    def untrained_inputs(self) -> np.ndarray:
        """Boolean mask of inputs that never varied while these statistics
        were collected (variance at or below the floor).

        Such an input normalised to exactly 0 on every training step, so the
        first-layer weights reading it never received a gradient and still
        hold their random initial values. At deployment a real sensor value
        there is `(x - mean) / sqrt(min_var)` -- hundreds of sigma, pinned at
        the clip, multiplied by untrained weights. Deployment callers that
        want the policy to behave as it was trained feed 0 for these inputs
        (`--untrained-inputs neutralize`), which is exactly what training fed.
        """
        return np.asarray(self.rms.var) <= self.min_var

    def freeze(self) -> None:
        self.training = False

    def unfreeze(self) -> None:
        self.training = True

    def state_dict(self) -> Dict[str, Any]:
        return {"rms": self.rms.state_dict(), "clip": self.clip,
                "epsilon": self.epsilon, "min_var": self.min_var}

    def load_state_dict(self, d: Dict[str, Any]) -> None:
        self.rms.load_state_dict(d["rms"])
        self.clip = float(d.get("clip", self.clip))
        self.epsilon = float(d.get("epsilon", self.epsilon))
        # Older checkpoints predate the floor; fall back to the class default
        # rather than 0, so restoring one cannot reintroduce the spike.
        self.min_var = float(d.get("min_var", self.MIN_VAR))


class RewardNormalizer:
    """Running-std normalization of reward via the running discounted return,
    per VecNormalize's own documented design (see module docstring)."""

    def __init__(self, gamma: float = 0.99, clip: float = 10.0, epsilon: float = 1e-8, training: bool = True):
        self.ret_rms = RunningMeanStd(shape=())
        self.gamma = float(gamma)
        self.clip = float(clip)
        self.epsilon = float(epsilon)
        self.training = training
        self._running_return = 0.0

    def normalize(self, reward: float, done: bool = False, update: bool = True) -> float:
        self._running_return = self._running_return * self.gamma + float(reward)
        if update and self.training:
            self.ret_rms.update(np.array([self._running_return]))
        norm = float(reward) / float(np.sqrt(self.ret_rms.var + self.epsilon))
        norm = float(np.clip(norm, -self.clip, self.clip))
        if done:
            self._running_return = 0.0
        return norm

    def freeze(self) -> None:
        self.training = False

    def unfreeze(self) -> None:
        self.training = True

    def state_dict(self) -> Dict[str, Any]:
        return {
            "ret_rms": self.ret_rms.state_dict(),
            "gamma": self.gamma,
            "clip": self.clip,
            "epsilon": self.epsilon,
            "running_return": self._running_return,
        }

    def load_state_dict(self, d: Dict[str, Any]) -> None:
        self.ret_rms.load_state_dict(d["ret_rms"])
        self.gamma = float(d.get("gamma", self.gamma))
        self.clip = float(d.get("clip", self.clip))
        self.epsilon = float(d.get("epsilon", self.epsilon))
        self._running_return = float(d.get("running_return", 0.0))
