"""Pick the PPO model from the PPO repo's deployment manifest (read-only).

The PPO repo records which trained model ships, per scenario, in
smart_traffic_ppo/configs/deployed_models.json. The bridge reads that file directly
(never through STS_CONFIGS_DIR, which stays pointed at the PPO repo's own configs) and
uses its `default_scenario` entry unless --scenario names another one. No file name is
hard-coded here.

Kept free of PPO-repo imports, like bridge_common.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from bridge_common import ppo_app

MANIFEST_REL = Path("configs") / "deployed_models.json"


def manifest_path(cfg: dict) -> Path:
    return ppo_app(cfg) / MANIFEST_REL


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_manifest(cfg: dict) -> tuple[dict, str]:
    """(manifest, sha256 of its exact bytes)."""
    path = manifest_path(cfg)
    if not path.is_file():
        raise SystemExit(f"deployment manifest not found: {path} (PPO repo older than 9e93789?)")
    raw = path.read_bytes()
    return json.loads(raw.decode("utf-8")), _sha256_bytes(raw)


def select(cfg: dict, scenario: str | None = None) -> dict:
    """The chosen manifest entry, resolved to an absolute checkpoint path.

    Returns {scenario, scenario_source, checkpoint_path, entry, manifest_sha256,
    manifest_rel, manifest_updated, default_scenario, runner_contract}.
    """
    manifest, digest = load_manifest(cfg)
    default = manifest["default_scenario"]
    chosen = scenario or default
    scenarios = manifest["scenarios"]
    if chosen not in scenarios:
        raise SystemExit(f"scenario {chosen!r} not in the deployment manifest "
                         f"(have: {', '.join(sorted(scenarios))})")
    entry = scenarios[chosen]
    # File names in the manifest are relative to the models directory (engine/ by default).
    ckpt = (ppo_app(cfg) / "models" / entry["checkpoint"]).resolve()
    if not ckpt.is_file():
        raise SystemExit(f"manifest checkpoint missing: {ckpt} (run scripts/sync_engine.py)")
    return {
        "scenario": chosen,
        "scenario_source": "--scenario" if scenario else "manifest default_scenario",
        "checkpoint_path": ckpt,
        "entry": entry,
        "manifest_sha256": digest,
        "manifest_rel": (Path(cfg.get("ppo_app_subdir", "smart_traffic_ppo")) / MANIFEST_REL).as_posix(),
        "manifest_updated": manifest.get("updated"),
        "default_scenario": default,
        "runner_contract": manifest.get("runner_contract", {}),
    }
