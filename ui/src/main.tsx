import { StrictMode, useCallback, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import { nextPlatformStateAfterFailure } from './platformState'

type Dependency = {
  id: string
  ready: boolean
  detail: string
}

type Health = {
  status: 'alive' | 'ready' | 'not_ready'
  service: string
  version: string
  dependencies?: Dependency[]
}

type Capability = {
  id: string
  version: string
  summary: string
}

type CapabilityRegistry = {
  api_version: string
  registry_version: string
  capabilities: Capability[]
}

type PlatformState = {
  live: Health
  ready: Health
  registry: CapabilityRegistry
}

async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(path, {
    headers: { Accept: 'application/json' },
  })
  const body = (await response.json()) as T
  if (!response.ok && response.status !== 503) {
    throw new Error(`Request failed with status ${response.status}`)
  }
  return body
}

function App() {
  const [state, setState] = useState<PlatformState | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)

  const refresh = useCallback(async () => {
    setLoading(true)
    try {
      const [live, ready, registry] = await Promise.all([
        getJson<Health>('/health/live'),
        getJson<Health>('/health/ready'),
        getJson<CapabilityRegistry>('/api/v1/capabilities'),
      ])
      setState({ live, ready, registry })
      setError(null)
    } catch (requestError) {
      setState((previousState) => nextPlatformStateAfterFailure(previousState))
      setError(requestError instanceof Error ? requestError.message : 'Unable to reach platform')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const isReady = state?.ready.status === 'ready'

  return (
    <main className="shell">
      <header className="hero">
        <div>
          <p className="eyebrow">BioModStack</p>
          <h1>BioModStack Stats Toolkit</h1>
          <p className="subtitle">Neutral platform status and versioned capability discovery.</p>
        </div>
        <button type="button" onClick={() => void refresh()} disabled={loading}>
          {loading ? 'Checking…' : 'Refresh status'}
        </button>
      </header>

      {error ? <p className="alert">Platform unavailable: {error}</p> : null}

      <section aria-labelledby="status-heading">
        <div className="section-heading">
          <h2 id="status-heading">Runtime status</h2>
          <span className={`status-pill ${isReady ? 'ok' : 'waiting'}`}>
            {isReady ? 'Ready' : loading ? 'Checking' : 'Not ready'}
          </span>
        </div>
        <div className="status-grid">
          <article className="card">
            <p className="card-label">Process</p>
            <strong>{state?.live.status ?? 'unknown'}</strong>
            <span>Version {state?.live.version ?? '—'}</span>
          </article>
          <article className="card">
            <p className="card-label">Dependencies</p>
            <strong>{state?.ready.dependencies?.length ?? 0}</strong>
            <span>
              {state?.ready.dependencies?.length
                ? state.ready.dependencies.map((item) => `${item.id}: ${item.detail}`).join(', ')
                : 'No external dependencies declared'}
            </span>
          </article>
          <article className="card">
            <p className="card-label">API contract</p>
            <strong>{state?.registry.api_version ?? '—'}</strong>
            <span>Registry {state?.registry.registry_version ?? '—'}</span>
          </article>
        </div>
      </section>

      <section aria-labelledby="capabilities-heading">
        <div className="section-heading">
          <h2 id="capabilities-heading">Capabilities</h2>
          <span>{state?.registry.capabilities.length ?? 0} registered</span>
        </div>
        <div className="capability-list">
          {state?.registry.capabilities.map((capability) => (
            <article className="capability" key={capability.id}>
              <div>
                <h3>{capability.id}</h3>
                <p>{capability.summary}</p>
              </div>
              <span>v{capability.version}</span>
            </article>
          ))}
          {!loading && state?.registry.capabilities.length === 0 ? (
            <p className="empty">No capabilities are currently registered.</p>
          ) : null}
        </div>
      </section>
    </main>
  )
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
