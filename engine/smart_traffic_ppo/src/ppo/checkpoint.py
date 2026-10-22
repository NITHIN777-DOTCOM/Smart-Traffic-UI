"""
Module 7 -- checkpoint save/load.

A single `torch.save()`'d dict contains EVERYTHING required to continue
training exactly where it left off (task 6):
  - model parameters (policy + policy_old)
  - optimizer state
  - "scheduler" state (this project's LR/entropy schedule is a simple
    explicit `progress` fraction, not a torch.optim.lr_scheduler object --
    `last_progress` IS the scheduler's entire state)
  - PPO configuration (agent.get_config() -- enough to reconstruct an
    identically-shaped PPO() before loading the state dict into it)
  - normalization statistics (observation + reward running mean/std)
  - LSTM configuration (use_lstm/lstm_hidden_dim/lstm_seq_len are already
    part of ppo_config; the LSTM's own weights are already part of the
    policy state dict -- no separate "LSTM state" is needed beyond that)
  - training progress (episode number, global timestep)
"""
import os
from typing import Any, Dict, Optional

import torch

from src.ppo.agent import PPO
from src.ppo.normalization import ObservationNormalizer, RewardNormalizer


def save_checkpoint(path: str, agent: PPO, episode: int, global_step: int,
                     reward_config: Optional[dict] = None,
                     obs_normalizer: Optional[ObservationNormalizer] = None,
                     reward_normalizer: Optional[RewardNormalizer] = None,
                     extra: Optional[Dict[str, Any]] = None) -> None:
    ckpt = {
        "format_version": "module7_v1",
        "agent_state": agent.state_dict(),
        "ppo_config": agent.get_config(),
        "reward_config": reward_config or {},
        "episode": episode,
        "global_step": global_step,
        "obs_normalizer_state": obs_normalizer.state_dict() if obs_normalizer is not None else None,
        "reward_normalizer_state": reward_normalizer.state_dict() if reward_normalizer is not None else None,
    }
    if extra:
        ckpt.update(extra)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    torch.save(ckpt, path)


def load_checkpoint(path: str, device: str = "cpu") -> Dict[str, Any]:
    return torch.load(path, map_location=device, weights_only=False)


def build_agent_from_checkpoint(ckpt: Dict[str, Any], device: Optional[str] = None) -> PPO:
    """Reconstruct a PPO agent with the exact architecture recorded in the
    checkpoint, then load its weights/optimizer state -- used by both
    --resume (train.py) and evaluate.py, so both consume the identical
    reconstruction path."""
    config = dict(ckpt["ppo_config"])
    if device is not None:
        config["device"] = device
    agent = PPO.from_config(config)
    agent.load_state_dict(ckpt["agent_state"])
    return agent


def restore_normalizers(ckpt: Dict[str, Any], state_dim: int, gamma: float):
    """Rebuild ObservationNormalizer/RewardNormalizer from a checkpoint's
    saved statistics, or return fresh (untrained) ones if the checkpoint
    predates normalization / was saved with it disabled. Callers doing
    evaluation MUST call `.freeze()` on the results (see train.py/evaluate.py)."""
    obs_norm = ObservationNormalizer(shape=(state_dim,))
    if ckpt.get("obs_normalizer_state") is not None:
        obs_norm.load_state_dict(ckpt["obs_normalizer_state"])

    reward_norm = RewardNormalizer(gamma=gamma)
    if ckpt.get("reward_normalizer_state") is not None:
        reward_norm.load_state_dict(ckpt["reward_normalizer_state"])

    return obs_norm, reward_norm
