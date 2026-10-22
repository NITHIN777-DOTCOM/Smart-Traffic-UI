"""
Generate an explicit, verified 4-way-intersection SUMO network.

Replaces the old `netgenerate --grid --grid.number 1` approach, which produces
a degenerate single-node network with no usable edge topology. This module
instead hand-writes `.nod.xml` / `.edg.xml` / `.con.xml` node/edge/connection
files describing a real 4-way intersection (3 lanes per approach, with a
dedicated left-turn lane) and compiles them with `netconvert`.

Because the exact link (signal-group) index that netconvert assigns to each
connection is only known *after* compilation, network generation is a
two-pass process:

  Pass 1: compile the network with the center node marked `type="traffic_light"`
          so netconvert auto-generates *some* default TLS program. This fixes
          the connection topology and lets us discover, via `sumolib`, which
          link index corresponds to which (approach, movement) pair.
  Pass 2: build our own explicit 8-phase `.tll.xml` program using that
          link-index mapping, then re-run netconvert with `--tllogic-files`
          pointing at it, so the final `.net.xml` embeds our program directly
          (no runtime override needed).

The 8 phases (in order) are:
    NS-through, NS-yellow, NS-protected, NS-protected-yellow,
    EW-through, EW-yellow, EW-protected, EW-protected-yellow
A JSON sidecar `<name>.phases.json` records phase name -> phase index so no
downstream module ever has to guess indices (see PHASE_NAMES below).
"""
import json
import os
import shutil
import subprocess

try:
    import sumolib
except ImportError:  # pragma: no cover - exercised only on machines without SUMO
    sumolib = None

# --- Network geometry --------------------------------------------------------
# Compass approach nodes around a single "center" traffic-light node.
APPROACH_DISTANCE_M = 250.0
LANE_SPEED_MPS = 13.89  # ~50 km/h
NODE_COORDS = {
    "N": (0.0, APPROACH_DISTANCE_M),
    "S": (0.0, -APPROACH_DISTANCE_M),
    "E": (APPROACH_DISTANCE_M, 0.0),
    "W": (-APPROACH_DISTANCE_M, 0.0),
    "center": (0.0, 0.0),
}

# Incoming edge id -> {"through": exit_edge, "right": exit_edge, "left": exit_edge}.
# This is compass geometry, which is independent of whether traffic keeps left
# or right.  Drive side changes lane assignment and the protected turn only.
TURN_MAP = {
    "N2C": {"through": "C2S", "right": "C2W", "left": "C2E"},
    "E2C": {"through": "C2W", "right": "C2N", "left": "C2S"},
    "S2C": {"through": "C2N", "right": "C2E", "left": "C2W"},
    "W2C": {"through": "C2E", "right": "C2S", "left": "C2N"},
}
MOVEMENTS = dict(TURN_MAP)


def compass_movements() -> dict:
    """Return a defensive copy of the drive-side-independent compass geometry."""
    return {edge: dict(moves) for edge, moves in TURN_MAP.items()}
APPROACH_EDGES = list(MOVEMENTS.keys())  # incoming (into the intersection) edges
EXIT_EDGES = ["C2N", "C2S", "C2E", "C2W"]
NS_APPROACHES = {"N2C", "S2C"}
EW_APPROACHES = {"E2C", "W2C"}

NUM_LANES = 3
TLS_ID = "center"

PHASE_NAMES = [
    "NS-through",
    "NS-yellow",
    "NS-protected",
    "NS-protected-yellow",
    "EW-through",
    "EW-yellow",
    "EW-protected",
    "EW-protected-yellow",
]

# Read-only compatibility aliases for old experiment scripts.  Generated SUMO
# sidecars and all new logs use the unambiguous names above.
PHASE_ALIASES = {
    "NS-green": "NS-through", "NS-left": "NS-protected",
    "EW-green": "EW-through", "EW-left": "EW-protected",
}

# (approach_group, movement_allowed, light_char) rules per phase, evaluated in order.
# movement_allowed is one of {"through_right", "left"}.
def phase_rules_for_drive_side(drive_side: str) -> dict:
    """Map unambiguous phases to their protected/main turn bundles."""
    protected = "right" if drive_side == "left" else "left"
    main = "left" if protected == "right" else "right"
    return {
        "NS-through": ("NS", ("through", main), "G"),
        "NS-yellow": ("NS", ("through", main), "y"),
        "NS-protected": ("NS", (protected,), "G"),
        "NS-protected-yellow": ("NS", (protected,), "y"),
        "EW-through": ("EW", ("through", main), "G"),
        "EW-yellow": ("EW", ("through", main), "y"),
        "EW-protected": ("EW", (protected,), "G"),
        "EW-protected-yellow": ("EW", (protected,), "y"),
    }

# Default static-program durations (seconds). These only govern the network's
# baked-in default program (used e.g. by the plain `sumo -c ...` verification
# run in Module 2's exit criteria, with no external controller attached).
# Module 3's traci-driven env sets its own durations per configs/traffic.yaml
# (min_green=15, max_green=60, yellow=3) and additionally inserts an all-red
# clearance interval (2s) between conflicting phases -- that transition logic
# is intentionally NOT baked into this static program; see HANDOFF_MODULE_2.md.
_DEFAULT_GREEN_S = 30
_DEFAULT_YELLOW_S = 3


def _require_sumolib():
    if sumolib is None:
        raise ImportError(
            "sumolib is required to generate/inspect SUMO networks but is not "
            "installed. Install SUMO and ensure its `tools` directory (which "
            "contains sumolib) is on PYTHONPATH, e.g. via SUMO_HOME."
        )


def _find_netconvert() -> str:
    exe = shutil.which("netconvert") or shutil.which("netconvert.exe")
    if exe:
        return exe
    sumo_home = os.environ.get("SUMO_HOME")
    if sumo_home:
        candidate = os.path.join(sumo_home, "bin", "netconvert.exe" if os.name == "nt" else "netconvert")
        if os.path.exists(candidate):
            return candidate
    # Common Windows install locations as a last resort.
    for candidate in (
        r"C:\Program Files (x86)\Eclipse\Sumo\bin\netconvert.exe",
        r"C:\Program Files\Eclipse\Sumo\bin\netconvert.exe",
    ):
        if os.path.exists(candidate):
            return candidate
    raise FileNotFoundError(
        "Could not locate the `netconvert` executable. Install SUMO and either "
        "add its bin/ directory to PATH or set SUMO_HOME."
    )


def _write_nodes(path: str) -> None:
    lines = ["<nodes>"]
    for node_id, (x, y) in NODE_COORDS.items():
        node_type = "traffic_light" if node_id == "center" else "priority"
        lines.append(f'    <node id="{node_id}" x="{x}" y="{y}" type="{node_type}"/>')
    lines.append("</nodes>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def _write_edges(path: str) -> None:
    lines = ["<edges>"]
    for approach in ("N", "S", "E", "W"):
        lines.append(
            f'    <edge id="{approach}2C" from="{approach}" to="center" '
            f'numLanes="{NUM_LANES}" speed="{LANE_SPEED_MPS}" priority="1"/>'
        )
        lines.append(
            f'    <edge id="C2{approach}" from="center" to="{approach}" '
            f'numLanes="{NUM_LANES}" speed="{LANE_SPEED_MPS}" priority="1"/>'
        )
    lines.append("</edges>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def _write_connections(path: str, drive_side: str = "right") -> None:
    """
    SUMO lane 0 is rightmost.  RHT has a dedicated geometric-left lane;
    LHT has a dedicated geometric-right lane.  Compass destinations remain
    unchanged in both cases.
    """
    lines = ["<connections>"]
    for edge, mv in MOVEMENTS.items():
        if drive_side == "right":
            lines.append(f'    <connection from="{edge}" to="{mv["right"]}" fromLane="0" toLane="0"/>')
            lines.append(f'    <connection from="{edge}" to="{mv["through"]}" fromLane="0" toLane="1"/>')
            lines.append(f'    <connection from="{edge}" to="{mv["through"]}" fromLane="1" toLane="1"/>')
            lines.append(f'    <connection from="{edge}" to="{mv["left"]}" fromLane="2" toLane="2"/>')
        else:
            lines.append(f'    <connection from="{edge}" to="{mv["right"]}" fromLane="0" toLane="0"/>')
            lines.append(f'    <connection from="{edge}" to="{mv["through"]}" fromLane="1" toLane="1"/>')
            lines.append(f'    <connection from="{edge}" to="{mv["through"]}" fromLane="2" toLane="1"/>')
            lines.append(f'    <connection from="{edge}" to="{mv["left"]}" fromLane="2" toLane="2"/>')
    lines.append("</connections>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def _run_netconvert(netconvert_exe: str, base_dir: str, name: str, tll_file: str = None,
                    drive_side: str = "right") -> str:
    out_file = os.path.join(base_dir, f"{name}.net.xml")
    cmd = [
        netconvert_exe,
        "--node-files", os.path.join(base_dir, f"{name}.nod.xml"),
        "--edge-files", os.path.join(base_dir, f"{name}.edg.xml"),
        "--connection-files", os.path.join(base_dir, f"{name}.con.xml"),
        "--output-file", out_file,
        "--no-turnarounds", "true",
        "--tls.guess-signals", "false",
    ]
    if tll_file:
        cmd += ["--tllogic-files", tll_file]
    if drive_side == "left":
        cmd += ["--lefthand"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"netconvert failed (exit {result.returncode}).\nCMD: {' '.join(cmd)}\n"
            f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )
    return out_file


def _movement_of(from_edge: str, to_edge: str) -> str:
    for movement, exit_edge in MOVEMENTS[from_edge].items():
        if exit_edge == to_edge:
            return movement
    raise ValueError(f"No known movement from {from_edge} to {to_edge}")


def _build_link_table(net_path: str):
    """Return {link_index: (approach_group, movement)} for the TLS in net_path."""
    _require_sumolib()
    net = sumolib.net.readNet(net_path, withPrograms=True)
    tls_list = net.getTrafficLights()
    if not tls_list:
        raise RuntimeError(f"No traffic light found in {net_path} after pass-1 compile.")
    tls = tls_list[0]
    link_table = {}
    for conn in tls.getConnections():
        in_lane, out_lane, link_index = conn[0], conn[1], conn[2]
        from_edge = in_lane.getEdge().getID()
        to_edge = out_lane.getEdge().getID()
        if from_edge not in MOVEMENTS:
            continue
        movement = _movement_of(from_edge, to_edge)
        group = "NS" if from_edge in NS_APPROACHES else "EW"
        link_table[link_index] = (group, movement)
    return tls.getID(), link_table


def _phase_state(link_table: dict, phase_name: str, drive_side: str = "right") -> str:
    group_wanted, movements_wanted, light_char = phase_rules_for_drive_side(drive_side)[phase_name]
    n_links = max(link_table.keys()) + 1 if link_table else 0
    state = ["r"] * n_links
    for link_index, (group, movement) in link_table.items():
        if group == group_wanted and movement in movements_wanted:
            state[link_index] = light_char
    return "".join(state)


def _write_tll(path: str, tls_id: str, link_table: dict, program_id: str = "0",
               drive_side: str = "right") -> None:
    lines = ["<additional>", f'    <tlLogic id="{tls_id}" type="static" programID="{program_id}" offset="0">']
    for phase_name in PHASE_NAMES:
        duration = _DEFAULT_YELLOW_S if "yellow" in phase_name else _DEFAULT_GREEN_S
        state = _phase_state(link_table, phase_name, drive_side)
        lines.append(f'        <phase duration="{duration}" state="{state}"/>')
    lines.append("    </tlLogic>")
    lines.append("</additional>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def generate_4way_intersection(base_dir: str, name: str = "intersection", drive_side: str = "right") -> dict:
    """
    Generate a verified 4-way-intersection SUMO network at
    `<base_dir>/<name>.net.xml`, with an explicit 8-phase TLS program and a
    `<name>.phases.json` sidecar mapping phase name -> phase index.

    Returns a dict with keys: net_file, phases_file, tll_file, tls_id.
    """
    global MOVEMENTS, APPROACH_EDGES
    os.makedirs(base_dir, exist_ok=True)
    original_movements = MOVEMENTS
    if drive_side not in {"left", "right"}:
        raise ValueError("drive_side must be 'left' or 'right'")
    MOVEMENTS = compass_movements()
    APPROACH_EDGES = list(MOVEMENTS)
    netconvert_exe = _find_netconvert()

    nod_path = os.path.join(base_dir, f"{name}.nod.xml")
    edg_path = os.path.join(base_dir, f"{name}.edg.xml")
    con_path = os.path.join(base_dir, f"{name}.con.xml")
    try:
        _write_nodes(nod_path)
        _write_edges(edg_path)
        _write_connections(con_path, drive_side)

    # Pass 1: compile with a netconvert-guessed default program purely to fix
    # connection/link-index topology.
        pass1_net = _run_netconvert(netconvert_exe, base_dir, name, drive_side=drive_side)
        tls_id, link_table = _build_link_table(pass1_net)
        if tls_id != TLS_ID:
        # Not fatal -- just means netconvert named the node's TLS differently
        # than our constant. We use the discovered id from here on.
            pass

    # Build our own explicit 8-phase program from the discovered link table.
        tll_path = os.path.join(base_dir, f"{name}.tll.xml")
        _write_tll(tll_path, tls_id, link_table, program_id="0", drive_side=drive_side)

    # Pass 2: recompile, baking our program directly into the final net.xml.
        final_net = _run_netconvert(netconvert_exe, base_dir, name, tll_file=tll_path,
                                    drive_side=drive_side)

    # Sanity-check pass 2 kept the same link table (topology is deterministic
    # for identical node/edge/connection inputs, but verify rather than assume).
        _, link_table_2 = _build_link_table(final_net)
        if link_table_2.keys() != link_table.keys():
            raise RuntimeError(
            "netconvert produced a different link topology on pass 2 than pass 1; "
            "the baked-in TLS program may not match the final network. "
            f"pass1 links={sorted(link_table.keys())} pass2 links={sorted(link_table_2.keys())}"
            )

        phases_path = os.path.join(base_dir, f"{name}.phases.json")
        phases_payload = {
        "tls_id": tls_id,
        "phase_index": {name_: idx for idx, name_ in enumerate(PHASE_NAMES)},
        "phase_names": PHASE_NAMES,
        "num_phases": len(PHASE_NAMES),
        "min_green": 15,
        "max_green": 60,
        "yellow_duration": 3,
        "all_red_duration": 2,
        "num_links": (max(link_table.keys()) + 1) if link_table else 0,
        }
        with open(phases_path, "w", encoding="utf-8") as f:
            json.dump(phases_payload, f, indent=2)

        print(f"Successfully generated 4-way intersection network at {final_net}")
        print(f"Phase index sidecar written to {phases_path}")

        return {
        "net_file": final_net,
        "phases_file": phases_path,
        "tll_file": tll_path,
        "tls_id": tls_id,
        }
    finally:
        MOVEMENTS = original_movements
        APPROACH_EDGES = list(MOVEMENTS)


if __name__ == "__main__":
    from src.utils.paths import get_sumo_files_dir

    out_dir = os.path.join(get_sumo_files_dir(), "network")
    result = generate_4way_intersection(out_dir, name="intersection")
    print(result)
