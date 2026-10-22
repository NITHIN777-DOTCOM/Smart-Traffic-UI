"""
PPO agent.

Module 7 changes (see HANDOFF_MODULE_7.md for full rationale):
- Every hyperparameter that used to be hard-coded inside `update()`
  (entropy_coef=0.01, value_loss_coef=0.5 baked into the `0.5 *` literal,
  max_grad_norm=0.5) is now a configurable constructor argument, so
  `configs/ppo.yaml` genuinely drives every knob (task 1).
- Entropy-coefficient annealing (entropy_coef_start -> entropy_coef_end) and
  a linear learning-rate schedule, both driven by an explicit `progress`
  argument (0..1 fraction of training complete) passed into `update()` by
  the caller (train.py), rather than an internal step counter the agent
  would have to guess at -- this keeps scheduling testable and explicit.
- Value-function clipping (PPO2-style, using the ORIGINAL policy_old value
  predictions recorded in `memory.values` as the clipping baseline).
- Target-KL early stopping: after each of the K_epochs passes, if the
  epoch's mean approximate KL exceeds `target_kl`, remaining epochs for this
  update() call are skipped.
- `clip_fraction` diagnostic (fraction of ratios actually clamped by PPO's
  surrogate objective) added alongside the existing diagnostics.
- `select_action()`/`select_action_deterministic()`/`reset_episode()`: the
  LSTM-aware call surface. When `use_lstm=True`, the agent owns one
  `SequenceHistoryBuffer` per env index (supports both single-env and
  Module 7's optional vectorized multi-env training) and feeds the policy a
  real history window instead of the caller having to know about windowing.
- `state_dict()`/`load_state_dict()`: full agent state (policy + policy_old
  + optimizer + schedule progress) for checkpointing, used by
  `src/ppo/checkpoint.py`.
"""
from typing import Dict, Optional

import torch
import torch.nn as nn
import torch.optim as optim
import numpy as np

from src.ppo.networks import ActorCritic
from src.ppo.memory import Memory
from src.ppo.history import SequenceHistoryBuffer


class PPO:
    def __init__(self, state_dim: int, action_dims: tuple,
                 lr: float = 0.0003, lr_final: Optional[float] = None, lr_schedule: str = "constant",
                 gamma: float = 0.99, gae_lambda: float = 0.95, K_epochs: int = 10,
                 eps_clip: float = 0.2, batch_size: int = 64,
                 value_loss_coef: float = 0.5, max_grad_norm: float = 0.5,
                 entropy_coef_start: float = 0.01, entropy_coef_end: float = 0.001,
                 use_value_clip: bool = True, value_clip_range: float = 0.2,
                 target_kl: Optional[float] = None,
                 use_lstm: bool = False, lstm_hidden_dim: int = 64, lstm_seq_len: int = 8,
                 hidden_dim: int = 64,
                 device: str = 'cpu'):
        self.state_dim = state_dim
        self.action_dims = tuple(action_dims)
        self.gamma = gamma
        self.gae_lambda = gae_lambda
        self.ep_clip = eps_clip
        self.K_epochs = K_epochs
        self.batch_size = batch_size
        self.device = device

        self.lr = lr
        self.lr_final = lr_final if lr_final is not None else lr
        self.lr_schedule = lr_schedule  # "constant" | "linear"
        self.value_loss_coef = value_loss_coef
        self.max_grad_norm = max_grad_norm
        self.entropy_coef_start = entropy_coef_start
        self.entropy_coef_end = entropy_coef_end
        self.use_value_clip = use_value_clip
        self.value_clip_range = value_clip_range
        self.target_kl = target_kl

        self.use_lstm = use_lstm
        self.lstm_hidden_dim = lstm_hidden_dim
        self.lstm_seq_len = lstm_seq_len
        self.hidden_dim = hidden_dim

        self.policy = ActorCritic(state_dim, action_dims, use_lstm,
                                   hidden_dim=hidden_dim, lstm_hidden_dim=lstm_hidden_dim).to(device)
        self.optimizer = optim.Adam(self.policy.parameters(), lr=lr)

        self.policy_old = ActorCritic(state_dim, action_dims, use_lstm,
                                       hidden_dim=hidden_dim, lstm_hidden_dim=lstm_hidden_dim).to(device)
        self.policy_old.load_state_dict(self.policy.state_dict())

        self.MseLoss = nn.MSELoss()

        # Diagnostics
        self.diagnostics = {}
        self.current_entropy_coef = entropy_coef_start
        self.current_lr = lr
        self.last_progress = 0.0

        # Per-env-index history buffers, only used when use_lstm=True.
        self._history_buffers: Dict[int, SequenceHistoryBuffer] = {}

    # ------------------------------------------------------------------ #
    # Config snapshot -- used to reconstruct an identically-shaped agent
    # from a checkpoint (see src/ppo/checkpoint.py).
    # ------------------------------------------------------------------ #
    def get_config(self) -> dict:
        return {
            "state_dim": self.state_dim,
            "action_dims": list(self.action_dims),
            "lr": self.lr, "lr_final": self.lr_final, "lr_schedule": self.lr_schedule,
            "gamma": self.gamma, "gae_lambda": self.gae_lambda, "K_epochs": self.K_epochs,
            "eps_clip": self.ep_clip, "batch_size": self.batch_size,
            "value_loss_coef": self.value_loss_coef, "max_grad_norm": self.max_grad_norm,
            "entropy_coef_start": self.entropy_coef_start, "entropy_coef_end": self.entropy_coef_end,
            "use_value_clip": self.use_value_clip, "value_clip_range": self.value_clip_range,
            "target_kl": self.target_kl,
            "use_lstm": self.use_lstm, "lstm_hidden_dim": self.lstm_hidden_dim,
            "lstm_seq_len": self.lstm_seq_len, "hidden_dim": self.hidden_dim,
            "device": self.device,
        }

    @classmethod
    def from_config(cls, config: dict) -> "PPO":
        return cls(**config)

    # ------------------------------------------------------------------ #
    # LSTM-aware action selection
    # ------------------------------------------------------------------ #
    def reset_episode(self, env_idx: int = 0) -> None:
        """Clear this env index's history window -- call right after
        env.reset(), before the first select_action() of the new episode.
        A no-op (but still safe to call) when use_lstm=False."""
        if not self.use_lstm:
            return
        buf = self._history_buffers.get(env_idx)
        if buf is None:
            buf = SequenceHistoryBuffer(self.lstm_seq_len, self.state_dim)
            self._history_buffers[env_idx] = buf
        buf.reset()

    def select_action(self, obs: np.ndarray, memory: Memory, env_idx: int = 0, action_mask=None):
        """Sampling (stochastic) action selection for rollout collection."""
        return self._select(obs, memory, env_idx, deterministic=False, action_mask=action_mask)

    def select_action_deterministic(self, obs: np.ndarray, memory: Optional[Memory], env_idx: int = 0, action_mask=None):
        """Argmax (deterministic) action selection for evaluation. `memory`
        may be None -- a throwaway Memory is used internally so eval never
        needs to carry rollout bookkeeping it will not use."""
        return self._select(obs, memory if memory is not None else Memory(), env_idx, deterministic=True, action_mask=action_mask)

    def _select(self, obs: np.ndarray, memory: Memory, env_idx: int, deterministic: bool, action_mask=None):
        if self.use_lstm:
            buf = self._history_buffers.get(env_idx)
            if buf is None:
                buf = SequenceHistoryBuffer(self.lstm_seq_len, self.state_dim)
                self._history_buffers[env_idx] = buf
            window = buf.push(obs)
            action, _ = self.policy_old.act(window, memory, deterministic=deterministic, action_mask=action_mask)
        else:
            action, _ = self.policy_old.act(np.asarray(obs, dtype=np.float32), memory, deterministic=deterministic, action_mask=action_mask)
        return action

    def relabel_last_action(self, memory: Memory, executed_action) -> float:
        """Action-shield correction (see GOVERNOR_DIAGNOSIS_AND_FIX.md).

        When a safety layer (Module 8's `EdgeCaseGovernor`) replaces the action
        the policy sampled, the transition PPO stores becomes
        `(s, a_proposed, logprob_old(a_proposed))` while `rewards[t]` and the
        next state come from `a_executed`. PPO's clipped surrogate is

            ratio_t = pi_new(a_t | s_t) / pi_old(a_t | s_t),   L = ratio_t * A_t

        and it is only a valid (importance-sampling-corrected) estimator of the
        policy gradient when `a_t` is the action that actually produced `A_t`.
        With a shield in place it is not, and the resulting update pushes
        probability mass onto `a_proposed` in proportion to how well
        `a_executed` performed.

        This method restores the identity by rewriting the LAST recorded
        transition to `(s, a_executed, logprob_old(a_executed))`, i.e. it
        treats the composed `governor . pi_old` as the behaviour policy and
        importance-weights back to it -- the standard correction for action
        shielding, and the only one that leaves GAE, the minibatch shuffle and
        the surrogate itself untouched (nothing here depends on the order in
        which transitions are later shuffled, because the relabelling is a
        pure per-transition rewrite performed at collection time).

        CONSEQUENCE, stated plainly: the policy PPO then improves is the
        SHIELDED policy, so it learns to imitate the governor wherever the
        governor acts. `pi_old(a_executed | s)` can also be very small (the
        governor is deterministic), producing large ratios -- bounded, but not
        removed, by `eps_clip`. Returns the recomputed log-probability so the
        caller can log the ratio.

        No-op (returns the existing stored log-prob) when the executed action
        equals the recorded one.
        """
        if not memory.actions:
            return 0.0
        recorded = [int(x) for x in memory.actions[-1]]
        executed = [int(x) for x in executed_action]
        if recorded == executed:
            return float(memory.logprobs[-1])

        state_np = np.asarray(memory.states[-1], dtype=np.float32)
        with torch.no_grad():
            st = torch.from_numpy(state_np).unsqueeze(0).to(self.device)
            probs1, probs2, _v, _h = self.policy_old(st)
            lp = (torch.log(probs1[0, executed[0]] + 1e-12)
                  + torch.log(probs2[0, executed[1]] + 1e-12)).item()

        memory.actions[-1] = executed
        memory.logprobs[-1] = float(lp)
        return float(lp)

    def peek_window(self, obs: np.ndarray, env_idx: int = 0) -> np.ndarray:
        """Non-mutating lookahead: what the LSTM history window WOULD be if
        `obs` were the next pushed observation, without consuming a buffer
        slot -- used to build the GAE bootstrap `next_state` input for
        update() without disturbing the buffer for the next real
        select_action() call. No-op passthrough when use_lstm=False."""
        if not self.use_lstm:
            return np.asarray(obs, dtype=np.float32)
        buf = self._history_buffers.get(env_idx)
        if buf is None:
            buf = SequenceHistoryBuffer(self.lstm_seq_len, self.state_dim)
            self._history_buffers[env_idx] = buf
        return buf.peek(obs)

    # ------------------------------------------------------------------ #
    # Learning-rate / entropy-coefficient scheduling
    # ------------------------------------------------------------------ #
    def _apply_schedule(self, progress: Optional[float]) -> None:
        if progress is None:
            progress = self.last_progress
        progress = float(np.clip(progress, 0.0, 1.0))
        self.last_progress = progress

        self.current_entropy_coef = self.entropy_coef_start + (
            self.entropy_coef_end - self.entropy_coef_start) * progress

        if self.lr_schedule == "linear":
            self.current_lr = self.lr + (self.lr_final - self.lr) * progress
        else:
            self.current_lr = self.lr

        for pg in self.optimizer.param_groups:
            pg["lr"] = self.current_lr

    # ------------------------------------------------------------------ #
    # PPO update
    # ------------------------------------------------------------------ #
    def _compute_gae(self, memory: Memory, next_state: Optional[np.ndarray]):
        """GAE-lambda advantages/returns for ONE temporally-contiguous
        rollout (one Memory). Kept as its own method so `update_multi()`
        (task 9, vectorized envs) can call it once per sub-env BEFORE
        concatenating -- computing GAE over transitions interleaved from
        different envs would incorrectly bootstrap env A's advantage off
        env B's next-step value, since the backward recursion below assumes
        `values[t+1]` is literally the same rollout's next step."""
        # IMPORTANT: `memory.values` must NOT be mutated here -- copy into a
        # local list so the caller's list is untouched (Module 1 fix,
        # preserved).
        values = list(memory.values)
        if next_state is not None:
            # `next_state` must already be in the shape the policy expects:
            # (state_dim,) for MLP, or (seq_len, state_dim) for LSTM -- the
            # caller builds the latter via PPO.peek_window() so this method
            # stays agnostic to windowing.
            with torch.no_grad():
                ns_tensor = torch.FloatTensor(next_state).unsqueeze(0).to(self.device)
                _, _, next_value, _ = self.policy_old(ns_tensor)
                values.append(next_value.item())
        else:
            values.append(0.0)  # Assume terminal if no next state

        rewards = memory.rewards
        dones = memory.is_terminals

        advantages = np.zeros(len(rewards), dtype=np.float32)
        last_gae = 0.0

        for t in reversed(range(len(rewards))):
            mask = 1.0 - int(dones[t])
            delta = rewards[t] + self.gamma * values[t + 1] * mask - values[t]
            advantages[t] = last_gae = delta + self.gamma * self.gae_lambda * mask * last_gae

        old_values_arr = np.array(values[:-1], dtype=np.float32)
        returns = advantages + old_values_arr

        states_arr = np.array(memory.states)
        actions_arr = np.array(memory.actions)
        logprobs_arr = np.array(memory.logprobs)

        return states_arr, actions_arr, logprobs_arr, advantages, returns, old_values_arr

    def update(self, memory: Memory, next_state: np.ndarray = None, progress: Optional[float] = None):
        """Single-rollout PPO update (the original, unchanged entry point --
        every pre-Module-7 caller/test keeps working exactly as before)."""
        self._apply_schedule(progress)
        states_arr, actions_arr, logprobs_arr, advantages, returns, old_values_arr = \
            self._compute_gae(memory, next_state)
        self.diagnostics = self._optimize(
            states_arr, actions_arr, logprobs_arr, advantages, returns, old_values_arr,
            action_masks=memory.action_masks,
        )
        return self.diagnostics

    def update_multi(self, memories, next_states=None, progress: Optional[float] = None):
        """Multi-rollout PPO update for vectorized training (task 9):
        computes GAE independently per sub-env Memory (each is its own
        temporally-clean trajectory), THEN concatenates the resulting
        (states, actions, logprobs, advantages, returns) arrays across all
        sub-envs before the shared minibatch-SGD optimization step -- this
        is what makes it safe to mix transitions from N independent envs in
        one PPO update without corrupting the GAE recursion."""
        self._apply_schedule(progress)
        if next_states is None:
            next_states = [None] * len(memories)

        all_states, all_actions, all_logprobs, all_adv, all_ret, all_old_v, all_masks = [], [], [], [], [], [], []
        for memory, next_state in zip(memories, next_states):
            if len(memory.rewards) == 0:
                continue
            s, a, lp, adv, ret, ov = self._compute_gae(memory, next_state)
            all_states.append(s)
            all_actions.append(a)
            all_logprobs.append(lp)
            all_adv.append(adv)
            all_ret.append(ret)
            all_old_v.append(ov)
            all_masks.extend(memory.action_masks)

        states_arr = np.concatenate(all_states, axis=0)
        actions_arr = np.concatenate(all_actions, axis=0)
        logprobs_arr = np.concatenate(all_logprobs, axis=0)
        advantages = np.concatenate(all_adv, axis=0)
        returns = np.concatenate(all_ret, axis=0)
        old_values_arr = np.concatenate(all_old_v, axis=0)

        self.diagnostics = self._optimize(
            states_arr, actions_arr, logprobs_arr, advantages, returns, old_values_arr,
            action_masks=all_masks,
        )
        return self.diagnostics

    def _optimize(self, states_arr, actions_arr, logprobs_arr, advantages, returns, old_values_arr,
                  action_masks=None):
        total_policy_loss = 0.0
        total_value_loss = 0.0
        total_entropy = 0.0
        total_loss = 0.0
        total_kl = 0.0
        total_clip_frac = 0.0
        total_entropy_raw = 0.0
        updates_count = 0

        for epoch in range(self.K_epochs):
            n_samples = len(states_arr)
            indices = np.arange(n_samples)
            np.random.shuffle(indices)

            epoch_kl_sum = 0.0
            epoch_updates = 0

            for start in range(0, n_samples, self.batch_size):
                end = start + self.batch_size
                batch_idx = indices[start:end]

                b_states = torch.FloatTensor(states_arr[batch_idx]).to(self.device)
                b_actions = torch.LongTensor(actions_arr[batch_idx]).to(self.device)
                b_logprobs = torch.FloatTensor(logprobs_arr[batch_idx]).to(self.device)
                b_advantages = torch.FloatTensor(advantages[batch_idx]).to(self.device)
                b_returns = torch.FloatTensor(returns[batch_idx]).to(self.device)
                b_old_values = torch.FloatTensor(old_values_arr[batch_idx]).to(self.device)

                if len(b_advantages) > 1:
                    b_advantages = (b_advantages - b_advantages.mean()) / (b_advantages.std() + 1e-8)

                masks = None
                if action_masks and any(m is not None for m in action_masks):
                    masks = np.asarray([m if m is not None else np.ones(self.action_dims[0], dtype=bool)
                                        for m in action_masks], dtype=bool)[batch_idx]
                    masks = torch.as_tensor(masks, device=self.device)
                logprobs, state_values, dist_entropy = self.policy.evaluate(b_states, b_actions, action_mask=masks)

                ratios = torch.exp(logprobs - b_logprobs)

                surr1 = ratios * b_advantages
                surr2 = torch.clamp(ratios, 1 - self.ep_clip, 1 + self.ep_clip) * b_advantages
                policy_loss = -torch.min(surr1, surr2).mean()

                if self.use_value_clip:
                    value_pred_clipped = b_old_values + torch.clamp(
                        state_values - b_old_values, -self.value_clip_range, self.value_clip_range)
                    vf_loss1 = (state_values - b_returns) ** 2
                    vf_loss2 = (value_pred_clipped - b_returns) ** 2
                    value_loss = self.value_loss_coef * torch.max(vf_loss1, vf_loss2).mean()
                else:
                    value_loss = self.value_loss_coef * self.MseLoss(state_values, b_returns)

                entropy_bonus = self.current_entropy_coef * dist_entropy.mean()

                loss = policy_loss + value_loss - entropy_bonus

                self.optimizer.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(self.policy.parameters(), max_norm=self.max_grad_norm)
                self.optimizer.step()

                total_policy_loss += policy_loss.item()
                total_value_loss += value_loss.item()
                total_entropy += entropy_bonus.item()
                total_entropy_raw += dist_entropy.mean().item()
                total_loss += loss.item()
                with torch.no_grad():
                    kl = (b_logprobs - logprobs).mean().item()
                    clip_frac = ((ratios - 1.0).abs() > self.ep_clip).float().mean().item()
                total_kl += kl
                total_clip_frac += clip_frac
                epoch_kl_sum += kl
                epoch_updates += 1
                updates_count += 1

            # Target-KL early stopping: check after each full epoch.
            if self.target_kl is not None and epoch_updates > 0:
                epoch_kl = epoch_kl_sum / epoch_updates
                if abs(epoch_kl) > self.target_kl:
                    break

        self.policy_old.load_state_dict(self.policy.state_dict())

        var_y = np.var(returns)
        with torch.no_grad():
            states_tensor = torch.FloatTensor(states_arr).to(self.device)
            _, _, v_pred, _ = self.policy(states_tensor)
            v_pred = v_pred.squeeze(-1)
        ev = np.nan if var_y == 0 else 1 - np.var(returns - v_pred.cpu().numpy()) / var_y

        return {
            'policy_loss': total_policy_loss / updates_count if updates_count > 0 else 0,
            'value_loss': total_value_loss / updates_count if updates_count > 0 else 0,
            # NOTE: 'entropy' is the entropy *bonus* (coef * H), kept under
            # this key for backward compatibility with existing CSV logs and
            # plots. It is NOT the policy's entropy, and reading it as such is
            # actively misleading: because entropy_coef anneals 0.01 -> 0.001,
            # this number falls 10x on its own even if H never moves. The
            # pre-diagnosis 3000-episode runs looked like an entropy collapse
            # (0.0272 -> 0.00205) purely for this reason; dividing out the
            # coefficient shows H actually went 2.75 -> 1.80 against a maximum
            # of 2*ln(4) = 2.77, i.e. no collapse at all. Use 'entropy_raw'.
            'entropy': total_entropy / updates_count if updates_count > 0 else 0,
            'entropy_raw': total_entropy_raw / updates_count if updates_count > 0 else 0,
            'entropy_max': float(np.sum(np.log(np.array(self.action_dims, dtype=np.float64)))),
            'total_loss': total_loss / updates_count if updates_count > 0 else 0,
            'kl_divergence': total_kl / updates_count if updates_count > 0 else 0,
            'clip_fraction': total_clip_frac / updates_count if updates_count > 0 else 0,
            'explained_variance': float(ev),
            'avg_advantage': float(np.mean(advantages)),
            'entropy_coef': self.current_entropy_coef,
            'learning_rate': self.current_lr,
            'updates_performed': updates_count,
        }

    # ------------------------------------------------------------------ #
    # Checkpointing
    # ------------------------------------------------------------------ #
    def state_dict(self) -> dict:
        return {
            "policy": self.policy.state_dict(),
            "policy_old": self.policy_old.state_dict(),
            "optimizer": self.optimizer.state_dict(),
            "last_progress": self.last_progress,
            "current_entropy_coef": self.current_entropy_coef,
            "current_lr": self.current_lr,
        }

    def load_state_dict(self, d: dict) -> None:
        self.policy.load_state_dict(d["policy"])
        self.policy_old.load_state_dict(d["policy_old"])
        self.optimizer.load_state_dict(d["optimizer"])
        self.last_progress = d.get("last_progress", 0.0)
        self.current_entropy_coef = d.get("current_entropy_coef", self.entropy_coef_start)
        self.current_lr = d.get("current_lr", self.lr)
