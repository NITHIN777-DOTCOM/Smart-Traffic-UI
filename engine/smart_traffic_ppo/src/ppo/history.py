"""
Module 7 -- sequence history buffer feeding the LSTM policy path (paper Sec
5.9).

Design decision (documented loudly, see HANDOFF_MODULE_7.md): this project's
PPO update shuffles transitions into minibatches (src/ppo/agent.py::PPO.update,
unchanged from Module 1) rather than replaying whole episodes in temporal
order. Carrying a *persisted* LSTM hidden state from one env.step() to the
next and then re-using it across a SHUFFLED minibatch during update() is a
well-known correctness trap: the hidden state would no longer correspond to
"the state right before this transition" once minibatch order no longer
matches rollout order.

Instead, `SequenceHistoryBuffer` gives each decision step its OWN
self-contained fixed-length window of the last `seq_len` raw observation
vectors. The LSTM is unrolled fresh over that window every time (both during
rollout in `PPO.select_action()` and during `PPO.update()`), so:
- the LSTM genuinely receives real historical observations (not the previous
  single-step-sequence-of-length-1 hack in the pre-Module-7 `networks.py`,
  which fed `states.unsqueeze(1)` -- a sequence of length 1, i.e. no history
  at all).
- BPTT during `update()` is correct: gradients flow backward through the
  actual unrolled steps of each sample's own window, independent of
  minibatch shuffling order.
- "hidden-state reset at episode boundaries" is satisfied by resetting the
  window itself (`reset()`) at the start of every episode -- stale history
  from a previous episode can never leak into the new episode's window.

Cold-start padding mirrors `src/state/historical.py::HistoryBuffer`'s own
documented convention: pad with repeats of the OLDEST real observation seen
so far (not zeros), since a zero vector would misleadingly say "nothing was
happening" rather than "we don't have that much history yet".
"""
from collections import deque
from typing import Deque, List

import numpy as np


class SequenceHistoryBuffer:
    """Maintains the last `seq_len` raw observation vectors for ONE rollout
    (one env instance), used to build the fixed-length window fed to the
    LSTM policy at each decision step."""

    def __init__(self, seq_len: int, state_dim: int):
        if seq_len < 1:
            raise ValueError(f"seq_len must be >= 1, got {seq_len}")
        self.seq_len = int(seq_len)
        self.state_dim = int(state_dim)
        self._buf: Deque[np.ndarray] = deque(maxlen=self.seq_len)

    def reset(self) -> None:
        """Clear all history -- call at every episode boundary."""
        self._buf.clear()

    def push(self, obs: np.ndarray) -> np.ndarray:
        """Append the newest observation and return the current window,
        shape (seq_len, state_dim), left-padded with repeats of the oldest
        real observation while the buffer is still filling up."""
        obs = np.asarray(obs, dtype=np.float32).reshape(self.state_dim)
        self._buf.append(obs)
        window: List[np.ndarray] = list(self._buf)
        if len(window) < self.seq_len:
            pad = [window[0]] * (self.seq_len - len(window))
            window = pad + window
        return np.stack(window, axis=0)

    def peek(self, obs: np.ndarray) -> np.ndarray:
        """Like push(), but does NOT mutate the buffer. Used to build the
        GAE bootstrap input from a "next observation" that has not actually
        been consumed by a real select_action() call yet -- if we `push()`ed
        it here, the buffer would be one slot ahead of where the next real
        decision step expects it to be."""
        obs = np.asarray(obs, dtype=np.float32).reshape(self.state_dim)
        window: List[np.ndarray] = list(self._buf) + [obs]
        window = window[-self.seq_len:]
        if len(window) < self.seq_len:
            pad = [window[0]] * (self.seq_len - len(window))
            window = pad + window
        return np.stack(window, axis=0)

    def __len__(self) -> int:
        return len(self._buf)
