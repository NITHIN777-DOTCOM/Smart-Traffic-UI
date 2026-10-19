import type { Arm } from '../data/types'

/** Per-arm chart colours (tokens.css: they differ in lightness as well as hue). */
export const ARM_COLOR: Record<Arm, string> = { west: 'var(--arm-west)', east: 'var(--arm-east)', south: 'var(--arm-south)' }
/** Bar fill pattern per arm: secondary encoding, so arms never rely on colour alone. */
export const ARM_PATTERN: Record<Arm, 'solid' | 'hatch' | 'dots'> = { west: 'solid', east: 'hatch', south: 'dots' }
