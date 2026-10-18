import type { Arm } from '../data/types'

/** Per-arm chart colours (tokens.css: they differ in lightness as well as hue). */
export const ARM_COLOR: Record<Arm, string> = { west: 'var(--arm-west)', east: 'var(--arm-east)', south: 'var(--arm-south)' }
/** Line dash per arm: secondary encoding, so arms never rely on colour alone. */
export const ARM_DASH: Record<Arm, string | undefined> = { west: undefined, east: '6 4', south: '2 3' }
