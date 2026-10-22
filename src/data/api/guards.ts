import { MODES, type Arm, type Decision, type DeviceStatus, type Metrics, type Mode, type ModeChange, type SeriesPoint } from '../types'

/**
 * Runtime checks that backend JSON matches src/data/types.ts. The live source drops a
 * WebSocket message that fails them instead of handing the UI a malformed Decision.
 */
type Obj = Record<string, unknown>

const ARM_KEYS: readonly Arm[] = ['west', 'east', 'south']
const SIGNALS = ['green', 'yellow', 'red']

const isObj = (x: unknown): x is Obj => typeof x === 'object' && x !== null && !Array.isArray(x)
const isNum = (x: unknown): x is number => typeof x === 'number' && Number.isFinite(x)
const isNumOrNull = (x: unknown) => x === null || isNum(x)
const isStr = (x: unknown): x is string => typeof x === 'string'
const optional = (o: Obj, k: string, check: (x: unknown) => boolean) => !(k in o) || o[k] === undefined || check(o[k])

export const isArm = (x: unknown): x is Arm => ARM_KEYS.includes(x as Arm)
export const isMode = (x: unknown): x is Mode => MODES.includes(x as Mode)

function isArmRecord(x: unknown, check: (v: unknown) => boolean = isNum): boolean {
  return isObj(x) && ARM_KEYS.every((a) => check(x[a])) && Object.keys(x).length === ARM_KEYS.length
}

const DECISION_KEYS = new Set([
  't', 'arms', 'signal', 'durationS', 'yellowS', 'allRedS', 'queue', 'vehicles', 'decisionT', 'extendedAt', 'phase',
  'proposedPhase', 'override', 'overrideRule', 'requestedDurationS', 'winnerArm', 'lqfQueues', 'tieRule', 'source',
])

export function isDecision(x: unknown): x is Decision {
  if (!isObj(x) || !Object.keys(x).every((k) => DECISION_KEYS.has(k))) return false
  return (
    isNum(x.t) &&
    Array.isArray(x.arms) &&
    x.arms.length > 0 &&
    x.arms.every(isArm) &&
    SIGNALS.includes(x.signal as string) &&
    isNum(x.durationS) &&
    optional(x, 'yellowS', isNum) &&
    optional(x, 'allRedS', isNum) &&
    isArmRecord(x.queue) &&
    isArmRecord(x.vehicles) &&
    optional(x, 'decisionT', isNumOrNull) &&
    optional(x, 'extendedAt', (v) => Array.isArray(v) && v.every(isNum)) &&
    optional(x, 'phase', isStr) &&
    optional(x, 'proposedPhase', isStr) &&
    optional(x, 'override', (v) => typeof v === 'boolean') &&
    optional(x, 'overrideRule', (v) => v === null || isStr(v)) &&
    optional(x, 'requestedDurationS', isNum) &&
    optional(x, 'winnerArm', isArm) &&
    optional(x, 'lqfQueues', (v) => isArmRecord(v)) &&
    optional(x, 'tieRule', isStr) &&
    optional(x, 'source', isStr)
  )
}

export function isSeriesPoint(x: unknown): x is SeriesPoint {
  return isObj(x) && isNum(x.t) && isArmRecord(x.queue) && isArmRecord(x.queueNormalised) && isArmRecord(x.vehicles)
}

export function isDeviceStatus(x: unknown): x is DeviceStatus {
  if (!isObj(x)) return false
  const fs = x.failsafe
  const last = x.lastSwitch
  return (
    typeof x.piOnline === 'boolean' &&
    typeof x.esp32 === 'boolean' &&
    isNum(x.cameras) &&
    optional(x, 'ip', isStr) &&
    optional(x, 'camerasLabel', isStr) &&
    optional(x, 'placeholder', (v) => typeof v === 'boolean') &&
    (fs === undefined ||
      (isObj(fs) && typeof fs.active === 'boolean' && typeof fs.applicable === 'boolean' && (fs.reason === null || isStr(fs.reason)))) &&
    (last === undefined || (isObj(last) && isStr(last.at) && isMode(last.from) && isMode(last.to)))
  )
}

export function isModeChange(x: unknown): x is ModeChange {
  return isObj(x) && isStr(x.at) && isMode(x.to) && isStr(x.source) && optional(x, 'from', isMode)
}

function isSummary(x: unknown): boolean {
  if (!isObj(x) || !isObj(x.perArm)) return false
  const perArm = x.perArm
  return (
    isNumOrNull(x.avgWaitS) &&
    isNum(x.avgQueue) &&
    isNumOrNull(x.throughputPerH) &&
    isNum(x.switchesPerH) &&
    isNum(x.vehiclesDetected) &&
    ARM_KEYS.every((a) => {
      const s = perArm[a]
      return isObj(s) && isNumOrNull(s.throughputPerH) && isNumOrNull(s.avgWaitS) && isObj(s.share) && SIGNALS.every((g) => isNum((s.share as Obj)[g]))
    })
  )
}

export function isMetrics(x: unknown): x is Metrics {
  if (!isObj(x) || !isObj(x.decisions)) return false
  const d = x.decisions
  return (
    (x.range === 'clip' || x.range === 'session') &&
    isNum(x.horizonS) &&
    isSummary(x.ppo) &&
    isSummary(x.roundRobin) &&
    Array.isArray(x.queueSeries) &&
    x.queueSeries.every((p) => isObj(p) && isNum(p.t) && isNumOrNull(p.ppo) && isNumOrNull(p.roundRobin)) &&
    Array.isArray(d.ppo) &&
    d.ppo.every(isDecision) &&
    Array.isArray(d.roundRobin) &&
    d.roundRobin.every(isDecision)
  )
}
