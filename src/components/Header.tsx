import { Link, NavLink } from 'react-router-dom'
import { liveUi } from '../data'
import { useEvidence, useStatus } from '../data/hooks'
import type { NodeDef } from '../data/nodes'
import { Logo } from './Logo'

const NODE_VIEWS = [
  { to: 'control', label: 'Control' },
  { to: 'live', label: 'Live Junction' },
  { to: 'dashboard', label: 'Dashboard' },
  // The hardware page simulates an ESP32 link; the live Pi build drives on-screen signals only.
  ...(liveUi ? [] : [{ to: 'hardware', label: 'Hardware' }]),
]

const pill = ({ isActive }: { isActive: boolean }) => `nav-pill${isActive ? ' active' : ''}`

/** App header. Inside a junction it names the node and links its views. */
export function Header({ node }: { node?: NodeDef }) {
  return (
    <header className="app-header">
      <Link to="/" className="brand">
        <Logo />
        <span>Smart Traffic</span>
      </Link>
      <nav aria-label="Main" className="nav">
        <NavLink to="/" end className={pill}>
          Network
        </NavLink>
        {node && (
          <>
            <span className="node-chip" title={node.description}>
              <span className="num">{node.id}</span> · {node.name}
            </span>
            {NODE_VIEWS.map((v) => (
              <NavLink key={v.to} to={`/node/${node.id}/${v.to}`} className={pill}>
                {v.label}
              </NavLink>
            ))}
          </>
        )}
      </nav>
      {node && <NodeStatus />}
    </header>
  )
}

function NodeStatus() {
  const { data: status, error } = useStatus()
  const { data: evidence } = useEvidence()
  const online = !error && status?.piOnline
  const label = status?.placeholder
    ? 'No device · recorded replay'
    : status || error
      ? online
        ? 'Pi online'
        : 'Pi offline'
      : 'Connecting…'
  const provisional = evidence?.runInfo.provisional
  const failsafe = status?.failsafe

  return (
    <div className="header-status">
      {provisional && (
        <span className="provisional-badge" title={`Model ${evidence?.runInfo.modelFile}: reward ${evidence?.runInfo.rewardLabel}`}>
          {evidence?.runInfo.provisionalLabel ?? 'Provisional — old-reward model'}
        </span>
      )}
      {failsafe?.active && (
        <span className="failsafe-chip" role="alert" title={failsafe.reason ?? undefined}>
          <span className="dot dot-red" />
          Fail-safe (all-red)
        </span>
      )}
      <span
        className="status-chip"
        role="status"
        title={failsafe && !failsafe.applicable ? `Fail-safe: ${failsafe.reason}` : undefined}
      >
        <span
          className={`dot ${status?.placeholder ? 'dot-muted' : online ? 'dot-green' : status || error ? 'dot-red' : 'dot-muted'}`}
        />
        {label}
      </span>
    </div>
  )
}
