import { useMapLayout } from '../../data/nodes'
import { HoloCityMap } from './HoloCityMap'
import './city.css'

/**
 * The tilted holographic city as a fixed full-viewport layer behind the page content
 * (lowest z-index, hidden from assistive tech, no pointer events). Static: drawn once.
 */
export function CityBackdrop() {
  const { map } = useMapLayout()
  if (!map) return null
  return (
    <div className="city-backdrop" aria-hidden="true">
      <div className="holo-tilt">
        <HoloCityMap map={map} />
      </div>
    </div>
  )
}
