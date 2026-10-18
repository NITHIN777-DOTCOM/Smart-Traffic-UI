import type { Arm, Mode, Signal } from './types'

export const ARM_LABEL: Record<Arm, string> = { west: 'West', east: 'East', south: 'South' }
export const MODE_LABEL: Record<Mode, string> = {
  ppo: 'PPO model',
  lqf: 'Longest Queue First',
  round_robin: 'Round robin',
}
export const MODE_SHORT: Record<Mode, string> = { ppo: 'PPO', lqf: 'LQF', round_robin: 'RR' }
export const SIGNAL_LABEL: Record<Signal, string> = { green: 'Green', yellow: 'Yellow', red: 'Red' }
