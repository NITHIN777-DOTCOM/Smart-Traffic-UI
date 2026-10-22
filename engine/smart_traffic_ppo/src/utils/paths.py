"""
Central path resolution for the project.

Rationale: several modules previously hard-coded absolute or relative paths
("sumo.exe" / "sumo-gui.exe" assuming Windows + PATH; "E:/datasets/..." YOLO
weight paths; relative "configs/ppo.yaml" assuming a specific CWD). Those all
break the moment the code runs from a different working directory or on a
different OS (notably the project's own Raspberry Pi deployment target).

This module gives every other module ONE place to ask "where is X":
- get_project_root() resolves the repository root regardless of CWD.
- get_sumo_binary() resolves the correct SUMO executable for the current OS
  via sumolib.checkBinary(), instead of a hard-coded "sumo.exe".
- The *_dir() helpers resolve the standard project directories
  (configs/, models/, logs/, results/, sumo_files/) relative to the root,
  creating them on first use.
"""
import json
import os

# Repository root = two levels up from this file (src/utils/paths.py -> src/ -> root).
_DEFAULT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

# ---------------------------------------------------------------------------
# Environment overrides.
#
# Every directory below can be redirected with an environment variable, so a
# caller can relocate the project's inputs and outputs WITHOUT editing code or
# passing a path argument through every module. `run_pipeline.py` sets these
# from its own --*-dir flags; nothing else has to know about it.
#
# This is the single point of control on purpose: every module in the project
# already asks this file "where is X", so overriding here reaches all of them
# (train.py, evaluate.py, the CMNN trainer, the camera bridge, the SUMO
# generators, the diagnostics and the plotting) with no other change.
#
#   STS_PROJECT_ROOT   moves the whole project tree (all defaults below)
#   STS_CONFIGS_DIR    ppo.yaml / reward.yaml / scenarios/*.yaml           IN
#   STS_DATA_DIR       CMNN training CSVs                                  IN
#   STS_WEIGHTS_DIR    YOLO .pt perception weights                         IN
#   STS_MODELS_DIR     PPO/CMNN checkpoints, ONNX exports              IN/OUT
#   STS_LOGS_DIR       training CSVs, TensorBoard, perception logs        OUT
#   STS_RESULTS_DIR    figures and comparison tables                      OUT
#   STS_SUMO_FILES_DIR generated SUMO networks/routes                 IN/OUT
#
# A relative value is resolved against the current working directory, so both
# `--models-dir /mnt/big/models` and `--models-dir ./out/models` behave the
# way a shell user expects.
# ---------------------------------------------------------------------------
_ENV_ROOT = "STS_PROJECT_ROOT"
_ENV_DIRS = {
    "configs": "STS_CONFIGS_DIR",
    "data": "STS_DATA_DIR",
    "roads": "STS_ROADS_DIR",
    "weights": "STS_WEIGHTS_DIR",
    "models": "STS_MODELS_DIR",
    "logs": "STS_LOGS_DIR",
    "results": "STS_RESULTS_DIR",
    "sumo_files": "STS_SUMO_FILES_DIR",
}


def get_project_root() -> str:
    """Return the absolute path to the project root, regardless of CWD.

    Honours $STS_PROJECT_ROOT so the code can be pointed at a relocated
    working tree (e.g. a dataset volume on a training machine).
    """
    return os.path.abspath(os.environ.get(_ENV_ROOT) or _DEFAULT_ROOT)


def _project_dir(name: str, create: bool = True) -> str:
    """Resolve one project directory, honouring its environment override.

    `create` is False for pure INPUT directories: silently conjuring an empty
    directory for a mistyped --data-dir turns "you pointed me at the wrong
    place" into a confusing "file not found" much later.
    """
    override = os.environ.get(_ENV_DIRS.get(name, ""))
    path = os.path.abspath(override) if override else os.path.join(get_project_root(), name)
    if create:
        os.makedirs(path, exist_ok=True)
    return path


def get_configs_dir() -> str:
    return _project_dir("configs", create=False)


def get_data_dir() -> str:
    """Directory holding the CMNN training CSVs.

    Defaults to the project root (where the CSVs have always lived) rather
    than a `data/` subdirectory, so existing checkouts keep working untouched.
    """
    override = os.environ.get(_ENV_DIRS["data"])
    return os.path.abspath(override) if override else get_project_root()


def get_roads_dir() -> str:
    """Four-road demo inputs/derived CSVs (override with ``STS_ROADS_DIR``)."""
    return _project_dir("roads")


def get_weights_dir() -> str:
    """Directory holding the YOLO perception weights (.pt).

    Defaults to the project root, where `vehicle_detection.pt` and
    `lane_weight.pt` are checked in.
    """
    override = os.environ.get(_ENV_DIRS["weights"])
    return os.path.abspath(override) if override else get_project_root()


def get_models_dir() -> str:
    return _project_dir("models")


DEPLOYED_MANIFEST = "deployed_models.json"


def get_deployed_model(scenario=None, kind: str = "checkpoint") -> str:
    """Absolute path of the model chosen for deployment.

    configs/deployed_models.json is the single record of which trained model
    ships, per scenario, plus which scenario is the default. Every entry point
    that needs "the model" (the demo runner, the replay, the live view, the
    signal bridge, the asset check) defaults to it, so promoting a new model is
    an edit to that file and nothing else. File names in it are relative to the
    models directory, so STS_MODELS_DIR is honoured.

    kind: "checkpoint" (.pth, for torch) or "onnx" (normalisation folded, for
    the edge runner).
    """
    with open(os.path.join(get_configs_dir(), DEPLOYED_MANIFEST), encoding="utf-8") as stream:
        manifest = json.load(stream)
    entry = manifest["scenarios"][scenario or manifest["default_scenario"]]
    return os.path.join(get_models_dir(), entry[kind])


def get_logs_dir() -> str:
    return _project_dir("logs")


def get_results_dir() -> str:
    return _project_dir("results")


def get_sumo_files_dir() -> str:
    return _project_dir("sumo_files")


def get_sumo_binary(gui: bool = False) -> str:
    """
    Resolve the correct SUMO executable for the current platform.

    Replaces the previous hard-coded "sumo-gui.exe" / "sumo.exe", which only
    worked on Windows with SUMO on PATH under those exact names. sumolib's
    checkBinary() looks at the SUMO_HOME environment variable first, then
    falls back to searching PATH for the platform-appropriate binary name
    ("sumo" / "sumo-gui" on Linux and macOS, "sumo.exe" / "sumo-gui.exe" on
    Windows) -- so the same call works unmodified on a development laptop,
    a CI runner, and a Raspberry Pi.

    Raises a clear ImportError if sumolib itself is not installed, since that
    means no SUMO Python tooling is available at all.
    """
    try:
        import sumolib
    except ImportError as e:
        raise ImportError(
            "sumolib is required to resolve the SUMO binary path but is not "
            "installed. Install SUMO and the `sumolib` Python package."
        ) from e

    binary_name = "sumo-gui" if gui else "sumo"
    return sumolib.checkBinary(binary_name)
