/**
 * Vehicle types for the junction animation, top view, roughly 14 px per metre.
 * Speeds are px/s, accelerations px/s²: two-wheelers pick up quickly, lorries and buses slowly.
 */
export type VehicleKind = 'car' | 'auto' | 'bike' | 'scooter' | 'bus' | 'lorry'

export interface VehicleSpec {
  len: number
  width: number
  cruise: number
  accel: number
  /** Comfortable braking used to plan stops. */
  brake: number
  colors: readonly string[]
}

export const VEHICLES: Record<VehicleKind, VehicleSpec> = {
  car: { len: 60, width: 27, cruise: 110, accel: 70, brake: 160, colors: ['#d9d9d9', '#5f9ea0', '#8a8f98', '#b84a3e', '#2f4a6d', '#ececec', '#3a3a3a'] },
  auto: { len: 38, width: 20, cruise: 82, accel: 60, brake: 150, colors: ['#e8c32e', '#3f8f4a'] },
  bike: { len: 30, width: 12, cruise: 120, accel: 115, brake: 180, colors: ['#b0b0b0', '#d0503f', '#6a8fc5'] },
  scooter: { len: 28, width: 13, cruise: 100, accel: 100, brake: 170, colors: ['#e6e6e6', '#8fc3d9', '#e0a050'] },
  bus: { len: 150, width: 35, cruise: 92, accel: 38, brake: 130, colors: ['#b8322a'] },
  lorry: { len: 118, width: 33, cruise: 82, accel: 30, brake: 125, colors: ['#c9792b', '#4e6a3c', '#3d5a80'] },
}
