"""
Actor-Critic network for PPO traffic-signal control.

Module 7 change: the LSTM path (`use_lstm=True`) is now genuinely fed a
history WINDOW of shape (seq_len, state_dim) per decision -- built by
`src/ppo/history.py::SequenceHistoryBuffer` -- instead of the pre-Module-7
`states.unsqueeze(1)` hack, which manufactured a sequence of length 1 (i.e.
no real history reached the LSTM at all). See `src/ppo/history.py`'s module
docstring for the full "why a per-sample window, not a persisted hidden
state carried across shuffled minibatches" rationale.

The MLP path (`use_lstm=False`) is completely unchanged in shape/behavior --
it remains the baseline architecture Module 7's rush_hour comparison (task
5) trains against.
"""
import numpy as np
import torch
import torch.nn as nn
import warnings
from torch.distributions import Categorical
from typing import Optional, Tuple

class ActorCritic(nn.Module):
    def __init__(self, state_dim: int, action_dims: Tuple[int, int], use_lstm: bool = False,
                 hidden_dim: int = 64, lstm_hidden_dim: int = None):
        super(ActorCritic, self).__init__()
        self.use_lstm = use_lstm
        self.hidden_dim = hidden_dim
        self.state_dim = state_dim

        self.action_dim1 = action_dims[0]
        self.action_dim2 = action_dims[1]

        if self.use_lstm:
            self.lstm_hidden_dim = lstm_hidden_dim or hidden_dim
            self.lstm = nn.LSTM(input_size=state_dim, hidden_size=self.lstm_hidden_dim, batch_first=True)
            fc_input_dim = self.lstm_hidden_dim
        else:
            self.feature_extractor = nn.Sequential(
                nn.Linear(state_dim, self.hidden_dim),
                nn.ReLU(),
                nn.Linear(self.hidden_dim, self.hidden_dim),
                nn.ReLU()
            )
            fc_input_dim = self.hidden_dim

        self.actor_head1 = nn.Sequential(
            nn.Linear(fc_input_dim, self.hidden_dim),
            nn.ReLU(),
            nn.Linear(self.hidden_dim, self.action_dim1),
        )

        self.actor_head2 = nn.Sequential(
            nn.Linear(fc_input_dim, self.hidden_dim),
            nn.ReLU(),
            nn.Linear(self.hidden_dim, self.action_dim2),
        )

        self.critic = nn.Sequential(
            nn.Linear(fc_input_dim, self.hidden_dim),
            nn.ReLU(),
            nn.Linear(self.hidden_dim, 1)
        )

    def forward(self, state, hidden=None, action_mask: Optional[torch.Tensor] = None):
        """
        state:
          - MLP path: (batch, state_dim)
          - LSTM path: (batch, seq_len, state_dim) -- a real window of
            consecutive raw observations, not a length-1 fake sequence.
        """
        if self.use_lstm:
            features, next_hidden = self.lstm(state, hidden)
            features = features[:, -1, :]  # last timestep's output drives the decision
        else:
            features = self.feature_extractor(state)
            next_hidden = None

        logits1 = self.actor_head1(features)
        if action_mask is not None:
            mask = torch.as_tensor(action_mask, device=logits1.device, dtype=torch.bool)
            if mask.ndim == 1:
                mask = mask.unsqueeze(0)
            if mask.shape[-1] != self.action_dim1:
                raise ValueError(f"action_mask must have {self.action_dim1} entries")
            if not torch.all(mask.any(dim=-1)):
                warnings.warn("action_mask disabled every phase; falling back to all phases", RuntimeWarning,
                              stacklevel=2)
                mask = mask.clone()
                mask[~mask.any(dim=-1)] = True
            logits1 = logits1.masked_fill(~mask, -1e9)
        action_probs1 = torch.softmax(logits1, dim=-1)
        action_probs2 = torch.softmax(self.actor_head2(features), dim=-1)

        state_value = self.critic(features)

        return action_probs1, action_probs2, state_value, next_hidden

    def act(self, state, memory, hidden=None, deterministic: bool = False, action_mask=None):
        """
        state:
          - MLP path: np.ndarray shape (state_dim,)
          - LSTM path: np.ndarray shape (seq_len, state_dim) -- a window,
            already built by the caller (PPO.select_action) via
            SequenceHistoryBuffer.push().
        """
        state = torch.from_numpy(state).float().to(next(self.parameters()).device)

        if self.use_lstm:
            state = state.unsqueeze(0)  # (1, seq_len, state_dim)
        else:
            state = state.unsqueeze(0)  # (1, state_dim)

        probs1, probs2, state_value, next_hidden = self.forward(state, hidden, action_mask=action_mask)

        dist1 = Categorical(probs1)
        dist2 = Categorical(probs2)

        if deterministic:
            action1 = torch.argmax(probs1, dim=-1)
            action2 = torch.argmax(probs2, dim=-1)
        else:
            action1 = dist1.sample()
            action2 = dist2.sample()

        memory.states.append(state.squeeze(0).cpu().numpy())
        memory.actions.append([action1.item(), action2.item()])
        memory.logprobs.append((dist1.log_prob(action1) + dist2.log_prob(action2)).item())
        memory.values.append(state_value.item())
        memory.action_masks.append(None if action_mask is None else np.asarray(action_mask, dtype=bool).copy())

        return (action1.item(), action2.item()), next_hidden

    def evaluate(self, states, actions, action_mask=None):
        """
        states:
          - MLP path: (batch, state_dim)
          - LSTM path: (batch, seq_len, state_dim) -- already-batched windows
            (memory.states stores one window per transition when
            use_lstm=True, so np.array(memory.states) naturally comes out as
            (N, seq_len, state_dim); no reshuffling needed here). The LSTM is
            unrolled fresh over each sample's own window -- this is what
            makes BPTT correct here: gradients flow through the actual
            per-sample temporal unroll, not a fabricated length-1 sequence.
        """
        probs1, probs2, state_values, _ = self.forward(states, action_mask=action_mask)

        dist1 = Categorical(probs1)
        dist2 = Categorical(probs2)

        action1 = actions[:, 0]
        action2 = actions[:, 1]

        action_logprobs = dist1.log_prob(action1) + dist2.log_prob(action2)
        dist_entropy = dist1.entropy() + dist2.entropy()

        return action_logprobs, torch.squeeze(state_values, dim=-1), dist_entropy
