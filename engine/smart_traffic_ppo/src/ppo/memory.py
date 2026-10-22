import torch
from typing import List, Tuple
import numpy as np

class Memory:
    def __init__(self):
        self.states = []
        self.actions = []
        self.logprobs = []
        self.rewards = []
        self.is_terminals = []
        self.values = []
        self.action_masks = []
        
    def clear_memory(self):
        del self.states[:]
        del self.actions[:]
        del self.logprobs[:]
        del self.rewards[:]
        del self.is_terminals[:]
        del self.values[:]
        del self.action_masks[:]
        
    def generate_batches(self, batch_size: int) -> Tuple[np.ndarray, List[np.ndarray]]:
        n_states = len(self.states)
        batch_start = np.arange(0, n_states, batch_size)
        indices = np.arange(n_states, dtype=np.int64)
        np.random.shuffle(indices)
        batches = [indices[i:i+batch_size] for i in batch_start]
        
        return np.array(self.states), \
               np.array(self.actions), \
               np.array(self.logprobs), \
               np.array(self.values), \
               np.array(self.rewards), \
               np.array(self.is_terminals), \
               batches
