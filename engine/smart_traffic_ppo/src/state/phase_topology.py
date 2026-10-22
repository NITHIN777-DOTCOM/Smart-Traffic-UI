"""Topology-aware availability for the four shared green signal actions.

The policy chooses one of four *shared* signal groups: NS main, NS protected,
EW main and EW protected.  A group can serve two opposing approaches, so a
single closed road must suppress that road's signal components without making
the surviving opposing road illegal.  ``phase_component_mask`` carries that
finer-grained availability; ``legal_phase_mask`` is its four-action reduction.
"""
import warnings
from typing import Dict, List, Tuple

import numpy as np

from src.sumo_env.sumo_generator import TURN_MAP

APPROACH_ORDER = ("North", "East", "South", "West")


def movement_map(drive_side: str = "right") -> Dict[str, Dict[str, str]]:
    """Return compass geometry for each approach.

    Left and right are defined by vehicle heading, not by the country in which
    the junction sits.  Drive side changes which turn is protected, never a
    North approach's geometric left/right destinations.
    """
    if drive_side not in {"left", "right"}:
        raise ValueError("drive_side must be 'left' or 'right'")
    edge_to_approach = {"N2C": "North", "E2C": "East", "S2C": "South", "W2C": "West"}
    exit_to_approach = {"C2N": "North", "C2E": "East", "C2S": "South", "C2W": "West"}
    return {
        edge_to_approach[edge]: {movement: exit_to_approach[exit_edge]
                                 for movement, exit_edge in movements.items()}
        for edge, movements in TURN_MAP.items()
    }


def phase_movements(drive_side: str = "right") -> Dict[str, List[Tuple[str, str]]]:
    """Return movements served by each legacy-named action.

    The action labels are ``*-through`` and ``*-protected``.  Protected means
    geometric left in RHT and geometric right in LHT.
    """
    moves = movement_map(drive_side)
    protected = "right" if drive_side == "left" else "left"
    main_turn = "left" if protected == "right" else "right"
    return {
        "NS-through": [(a, moves[a][m]) for a in ("North", "South") for m in ("through", main_turn)],
        "NS-protected": [(a, moves[a][protected]) for a in ("North", "South")],
        "EW-through": [(a, moves[a][m]) for a in ("East", "West") for m in ("through", main_turn)],
        "EW-protected": [(a, moves[a][protected]) for a in ("East", "West")],
    }


def phase_component_mask(adjacency: np.ndarray, drive_side: str = "right") -> np.ndarray:
    """Return a ``(4, 2)`` mask for each phase's two source approaches.

    Rows follow ``NS-through, NS-protected, EW-through, EW-protected``; columns are the
    source approaches in that phase (North/South or East/West).  It is the
    signal-controller mask used for a one-road closure.  A component is legal
    when at least one movement from that source in the selected phase remains.
    """
    matrix = np.asarray(adjacency)
    if matrix.shape != (4, 4):
        raise ValueError(f"Expected a 4x4 adjacency matrix, got {matrix.shape}")
    components = []
    for movements in phase_movements(drive_side).values():
        sources = tuple(dict.fromkeys(src for src, _ in movements))
        components.append([
            any(matrix[APPROACH_ORDER.index(src), APPROACH_ORDER.index(dst)] > 0
                for move_src, dst in movements if move_src == src)
            for src in sources
        ])
    return np.asarray(components, dtype=bool)


def legal_phase_mask(adjacency: np.ndarray, drive_side: str = "right") -> np.ndarray:
    """Return four-action legality, reducing per-approach availability safely."""
    mask = phase_component_mask(adjacency, drive_side).any(axis=1)
    if not mask.any():
        warnings.warn("Topology masks every green phase; falling back to all phases", RuntimeWarning, stacklevel=2)
        return np.ones(4, dtype=bool)
    return mask
