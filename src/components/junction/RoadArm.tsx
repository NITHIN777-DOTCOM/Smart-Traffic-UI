import { ARM_LABEL } from '../../data/labels'
import type { Arm, Signal } from '../../data/types'
import { SignalHead } from './SignalHead'

interface Props {
  arm: Arm
  signal: Signal
  description: string
}

/**
 * One road arm: sidewalk, two lanes, dashed centre line, stop line and signal
 * head. India keeps left, so the incoming lane is:
 *   west → top lane (cars face right), east → bottom lane (face left),
 *   south → left lane (face up). Vehicles are drawn by the shared TrafficLayer on top.
 */
export function RoadArm({ arm, signal, description }: Props) {
  const vertical = arm === 'south'

  const head = (
    <SignalHead signal={signal} vertical={vertical} reversed={arm === 'east'} label={ARM_LABEL[arm]} />
  )

  const road = (
    <div className={`road road-${arm}`}>
      <svg className="centre-line" aria-hidden="true">
        {vertical ? (
          <line x1="101" y1="0" x2="101" y2="100%" />
        ) : (
          <line x1="0" y1="101" x2="100%" y2="101" />
        )}
      </svg>
      <div className={`stop-line stop-${arm}`} />
      {vertical && <span className="arm-label arm-label-south">SOUTH ARM</span>}
    </div>
  )

  if (vertical) {
    return (
      <div className="arm arm-south" role="img" aria-label={description}>
        <div className="sidewalk-v">
          <div className="head-south">{head}</div>
        </div>
        {road}
        <div className="sidewalk-v" />
      </div>
    )
  }

  return (
    <div className={`arm arm-${arm}`} role="img" aria-label={description}>
      <div className="sidewalk-h">
        {arm === 'west' && (
          <>
            <span className="arm-label">WEST ARM</span>
            <div className="head-west">{head}</div>
          </>
        )}
      </div>
      {road}
      <div className="sidewalk-h">
        {arm === 'east' && (
          <>
            <div className="head-east">{head}</div>
            <span className="arm-label arm-label-east">EAST ARM</span>
          </>
        )}
      </div>
    </div>
  )
}
