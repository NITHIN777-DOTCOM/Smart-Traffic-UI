"""Classify a checkpoint's stored reward_config.

ALIGNED                = the PPO repo's configs/reward.yaml (made the default on 2026-10-11).
ALIGNED (high-demand)  = configs/reward_high_demand.yaml: the same weights with
                         queue_scale 2.5 instead of 1.5 (heavy and video_detrac models).
OLD                    = anything else, including a checkpoint with no reward_config.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

ALIGNED_REWARD = {
    "queue_weight": 4.0,
    "throughput_weight": 20.0,
    "emergency_weight": 1.0,
    "emergency_delay_weight": 0.5,
    "gridlock_weight": 0.0,
    "max_wait_penalty": 1.0,
    "queue_scale": 1.5,
}
HIGH_DEMAND_REWARD = dict(ALIGNED_REWARD, queue_scale=2.5)

ALIGNED = "ALIGNED"
ALIGNED_HIGH_DEMAND = "ALIGNED (high-demand)"
OLD = "OLD"

# Checked in order; the first variant with no mismatches wins.
VARIANTS = (
    (ALIGNED, ALIGNED_REWARD, "configs/reward.yaml"),
    (ALIGNED_HIGH_DEMAND, HIGH_DEMAND_REWARD, "configs/reward_high_demand.yaml"),
)


def is_aligned(label: str) -> bool:
    """True for both aligned variants; only OLD outputs are provisional."""
    return label in (ALIGNED, ALIGNED_HIGH_DEMAND)


def sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _mismatches(rc: dict, want: dict) -> dict:
    out = {}
    for key, value in want.items():
        got = rc.get(key)
        try:
            ok = got is not None and abs(float(got) - value) < 1e-9
        except (TypeError, ValueError):
            ok = False
        if not ok:
            out[key] = {"checkpoint": got, "aligned": value}
    return out


def classify(reward_config: dict | None) -> dict:
    rc = dict(reward_config or {})
    label, reward_file, mismatches = OLD, None, _mismatches(rc, ALIGNED_REWARD)
    for name, want, path in VARIANTS:
        if not _mismatches(rc, want):
            label, reward_file, mismatches = name, path, {}
            break
    return {
        "label": label,
        "reward_file": reward_file,
        # Against configs/reward.yaml when OLD, so the warning names what differs.
        "mismatches": mismatches,
        "stored_reward_config_present": bool(rc),
        "checked_keys": dict(ALIGNED_REWARD),
        "stored": {k: rc.get(k) for k in ALIGNED_REWARD},
    }


def label_checkpoint(path: str | Path) -> dict:
    """Load a checkpoint (PPO code must already be importable) and classify it."""
    import torch

    ckpt = torch.load(str(path), map_location="cpu", weights_only=False)
    info = classify(ckpt.get("reward_config") if isinstance(ckpt, dict) else None)
    info["path"] = str(Path(path).resolve())
    info["sha256"] = sha256(path)
    info["format_version"] = ckpt.get("format_version") if isinstance(ckpt, dict) else None
    info["episode"] = ckpt.get("episode") if isinstance(ckpt, dict) else None
    info["global_step"] = ckpt.get("global_step") if isinstance(ckpt, dict) else None
    return info
