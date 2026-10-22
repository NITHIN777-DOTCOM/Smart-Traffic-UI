"""Non-blocking four-head R/Y/G signal state machine.

The policy asks for a phase and green duration; this module owns the safety
timing.  It is tick-driven so camera inference never waits for yellow or
all-red intervals.
"""
from dataclasses import dataclass
from typing import Dict, Optional

import numpy as np


APPROACH_ORDER = ("North", "East", "South", "West")
PHASE_APPROACHES = (("North", "South"), ("North", "South"),
                    ("East", "West"), ("East", "West"))
ASPECTS = {"red", "yellow", "green"}


@dataclass(frozen=True)
class SignalRequest:
    phase_index: int
    green_duration: float
    service_mask: np.ndarray


def all_red_aspects() -> Dict[str, str]:
    return {approach: "red" for approach in APPROACH_ORDER}


def aspects_to_mask(aspects: Dict[str, str]) -> int:
    """Encode North/East/South/West R/Y/G aspects as the ESP32 12-bit mask."""
    mask = 0
    bit_for_aspect = {"red": 0, "yellow": 1, "green": 2}
    try:
        for head, approach in enumerate(APPROACH_ORDER):
            mask |= 1 << (head * 3 + bit_for_aspect[aspects[approach]])
    except (KeyError, TypeError):
        return aspects_to_mask(all_red_aspects())
    return mask


class SignalProgram:
    """Queue requests and transition GREEN -> YELLOW -> ALL_RED -> GREEN."""

    GREEN = "green"
    YELLOW = "yellow"
    ALL_RED = "all_red"

    def __init__(self, min_green: float, max_green: float,
                 yellow_duration: float, all_red_duration: float):
        self.min_green = float(min_green)
        self.max_green = float(max_green)
        self.yellow_duration = float(yellow_duration)
        self.all_red_duration = float(all_red_duration)
        if min(self.min_green, self.max_green, self.yellow_duration, self.all_red_duration) < 0:
            raise ValueError("signal durations must be non-negative")
        if self.max_green < self.min_green:
            raise ValueError("max_green must be >= min_green")
        self.mode = self.ALL_RED
        self.active_phase_index: Optional[int] = None
        self._active_service_mask: Optional[np.ndarray] = None
        self._green_duration = self.min_green
        self._mode_elapsed = 0.0
        self._green_elapsed = 0.0
        self._pending: Optional[SignalRequest] = None

    @staticmethod
    def _validate_request(phase_index: int, service_mask: np.ndarray) -> np.ndarray:
        phase = int(phase_index)
        mask = np.asarray(service_mask, dtype=bool)
        if not 0 <= phase < 4:
            raise ValueError(f"phase_index must be in [0, 3], got {phase}")
        if mask.shape != (4, 2):
            raise ValueError(f"service_mask must have shape (4, 2), got {mask.shape}")
        if not mask[phase].any():
            raise ValueError("requested phase has no serviceable approach")
        return mask.copy()

    def request(self, phase_index: int, duration_s: float, service_mask: np.ndarray) -> None:
        """Queue a policy request; it takes effect only through the interlock."""
        mask = self._validate_request(phase_index, service_mask)
        duration = float(np.clip(float(duration_s), self.min_green, self.max_green))
        request = SignalRequest(int(phase_index), duration, mask)
        if self.mode == self.GREEN and request.phase_index == self.active_phase_index:
            # Staying on the phase extends/shortens the requested green within
            # configured bounds, but cannot retroactively violate min_green.
            self._green_duration = duration
            self._active_service_mask = mask
            self._pending = None
        else:
            self._pending = request

    def fail_safe(self) -> None:
        """Drop immediately to all-red after a policy/transport validation failure."""
        self.mode = self.ALL_RED
        self.active_phase_index = None
        self._active_service_mask = None
        self._pending = None
        self._mode_elapsed = 0.0
        self._green_elapsed = 0.0

    def _start_green(self, request: SignalRequest) -> None:
        self.mode = self.GREEN
        self.active_phase_index = request.phase_index
        self._active_service_mask = request.service_mask
        self._green_duration = request.green_duration
        self._mode_elapsed = 0.0
        self._green_elapsed = 0.0
        self._pending = None

    def _start_yellow(self) -> None:
        self.mode = self.YELLOW
        self._mode_elapsed = 0.0

    def _start_all_red(self) -> None:
        self.mode = self.ALL_RED
        self.active_phase_index = None
        self._active_service_mask = None
        self._mode_elapsed = 0.0
        self._green_elapsed = 0.0

    def _transition_due(self) -> bool:
        if self.mode == self.GREEN:
            changing_phase = self._pending is not None and self._pending.phase_index != self.active_phase_index
            if (changing_phase and self._green_elapsed >= self.min_green) or self._green_elapsed >= self._green_duration:
                self._start_yellow()
                return True
        elif self.mode == self.YELLOW and self._mode_elapsed >= self.yellow_duration:
            self._start_all_red()
            return True
        elif self.mode == self.ALL_RED and self._pending is not None and self._mode_elapsed >= self.all_red_duration:
            self._start_green(self._pending)
            return True
        return False

    def advance(self, dt: float) -> Dict[str, str]:
        """Advance the state machine without sleeping, consuming all elapsed time."""
        remaining = max(0.0, float(dt))
        # A bounded loop avoids a zero-duration configuration spinning forever.
        for _ in range(16):
            if self._transition_due():
                continue
            if remaining <= 0.0:
                break
            if self.mode == self.GREEN:
                boundary = self._green_duration
                if self._pending is not None and self._pending.phase_index != self.active_phase_index:
                    boundary = min(boundary, self.min_green)
                elapsed = self._green_elapsed
            elif self.mode == self.YELLOW:
                boundary, elapsed = self.yellow_duration, self._mode_elapsed
            else:
                boundary, elapsed = self.all_red_duration, self._mode_elapsed
                if self._pending is None:
                    self._mode_elapsed += remaining
                    break
            advance_by = min(remaining, max(0.0, boundary - elapsed))
            if advance_by <= 0.0:
                # The next iteration will consume the due transition.
                continue
            self._mode_elapsed += advance_by
            if self.mode == self.GREEN:
                self._green_elapsed += advance_by
            remaining -= advance_by
        return self.aspects()

    def aspects(self) -> Dict[str, str]:
        """Return one safe aspect per head; closed phase components stay red."""
        result = all_red_aspects()
        if self.mode not in {self.GREEN, self.YELLOW} or self.active_phase_index is None:
            return result
        aspect = "green" if self.mode == self.GREEN else "yellow"
        assert self._active_service_mask is not None
        for component, approach in enumerate(PHASE_APPROACHES[self.active_phase_index]):
            if self._active_service_mask[self.active_phase_index, component]:
                result[approach] = aspect
        return result

    @property
    def remaining_green(self) -> float:
        return max(0.0, self._green_duration - self._green_elapsed) if self.mode == self.GREEN else 0.0

    @property
    def green_elapsed(self) -> float:
        """Seconds the active green has been running (0 outside green)."""
        return self._green_elapsed if self.mode == self.GREEN else 0.0

    @property
    def pending_phase_index(self) -> Optional[int]:
        """Phase queued for a future green transition, if any."""
        return self._pending.phase_index if self._pending is not None else None
