import { ARM_LABEL } from './labels'
import { RR_GREEN_S } from './mock/sim'
import { ALL_RED_S, ARMS, YELLOW_S } from './signals'
import type { Evidence, Mode, RoundRobinCycle } from './types'

/** "West → East → South · 25 s green, 3 s yellow, 2 s all-red (90 s cycle)" from the cycle data. */
export function cycleText(c: RoundRobinCycle): string {
  return `${c.order.map((a) => ARM_LABEL[a]).join(' → ')} · ${c.greenS} s green, ${c.yellowS} s yellow, ${c.allRedS} s all-red (${c.cycleS} s cycle)`
}

/** The mock simulator's own round-robin cycle (sample data). */
const MOCK_CYCLE: RoundRobinCycle = {
  order: [...ARMS],
  greenS: RR_GREEN_S,
  yellowS: YELLOW_S,
  allRedS: ALL_RED_S,
  cycleS: (RR_GREEN_S + YELLOW_S + ALL_RED_S) * ARMS.length,
  label: 'Sample data',
  source: 'mock simulator',
}

export interface ModeText {
  /** One line under the option, e.g. "the model picks the phase every 30 s". */
  line: string
  /** Extra detail (the round-robin timing), from the data. */
  detail?: string
}

/** Option descriptions; every number comes from the recorded data (or the mock's own settings). */
export function modeText(ev: Evidence | null | undefined): Record<Mode, ModeText> {
  const info = ev?.runInfo
  const cycle = ev?.cycle ?? MOCK_CYCLE
  return {
    ppo: { line: info ? `the model picks the phase every ${info.decisionIntervalS} s` : 'the model picks the phase' },
    lqf: {
      line: !info
        ? `every ${RR_GREEN_S} s the longest queue gets green`
        : info.lqfIntervalS
          ? `every ${info.lqfIntervalS} s the longest queue gets green`
          : 'no recorded LQF run for this junction yet',
    },
    round_robin: { line: 'assumed fixed cycle', detail: cycleText(cycle) },
  }
}

export function roundRobinCycle(ev: Evidence | null | undefined): RoundRobinCycle {
  return ev?.cycle ?? MOCK_CYCLE
}
