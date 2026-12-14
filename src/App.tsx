import { lazy, Suspense } from 'react'
import { Link, Navigate, Outlet, Route, Routes, useParams } from 'react-router-dom'
import { BackendBanner } from './components/BackendBanner'
import { Header } from './components/Header'
import { WhyPpoPanel } from './components/WhyPpoPanel'
import { liveUi } from './data'
import { NodeProvider } from './data/NodeProvider'
import { nodeTitle, useNetwork } from './data/nodes'
import { ControlPage } from './pages/ControlPage'
import { HardwarePage } from './pages/HardwarePage'
import { JunctionPage } from './pages/JunctionPage'
import { NetworkPage } from './pages/NetworkPage'

// Recharts is heavy; load it only when the dashboard is opened.
const DashboardPage = lazy(() => import('./pages/DashboardPage').then((m) => ({ default: m.DashboardPage })))

export function App() {
  return (
    <>
      <Routes>
        <Route
          path="/"
          element={
            <>
              <Header />
              <NetworkPage />
            </>
          }
        />
        <Route path="/node/:id" element={<NodeLayout />}>
          <Route index element={<Navigate to="live" replace />} />
          <Route path="control" element={<ControlPage />} />
          <Route path="live" element={<JunctionPage />} />
          <Route path="hardware" element={liveUi ? <Navigate to="../live" replace /> : <HardwarePage />} />
          <Route
            path="dashboard"
            element={
              <Suspense fallback={<main className="page muted">Loading dashboard…</main>}>
                <DashboardPage />
              </Suspense>
            }
          />
        </Route>
        {/* v1 routes: the single junction is now J1 (the network's default node). */}
        <Route path="/junction" element={<DefaultNodeRedirect view="live" />} />
        <Route path="/dashboard" element={<DefaultNodeRedirect view="dashboard" />} />
        <Route path="/control" element={<DefaultNodeRedirect view="control" />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
      {/* Outside the routes: stays fixed while the pages change behind it. */}
      {!liveUi && <WhyPpoPanel />}
      <BackendBanner />
    </>
  )
}

function DefaultNodeRedirect({ view }: { view: string }) {
  const { network, error } = useNetwork()
  if (error) return <Navigate to="/" replace />
  return network ? <Navigate to={`/node/${network.defaultNode}/${view}`} replace /> : null
}

/** Live nodes get their data source and mode; anything else gets an honest empty state. */
function NodeLayout() {
  const { id } = useParams()
  const { network, error } = useNetwork()
  const node = network?.nodes.find((n) => n.id === id)

  if (error || (network && !node) || node?.status === 'planned' || (node && !node.dataDir)) {
    return (
      <>
        <Header />
        <main className="page">
          <div className="page-title">
            <h1>{node ? nodeTitle(node) : `Junction ${id}`}</h1>
            <p>
              {error
                ? `Could not load the network: ${error}`
                : node
                  ? 'Planned — not deployed. This junction has no cameras or data yet.'
                  : 'There is no junction with this id in nodes.json.'}
            </p>
          </div>
          <Link to="/" className="btn">
            Back to the network
          </Link>
        </main>
      </>
    )
  }
  if (!node) return <Header />

  return (
    <NodeProvider node={node}>
      <Header node={node} />
      <Outlet />
    </NodeProvider>
  )
}
