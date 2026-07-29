import { StrictMode, useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import { nextPlatformStateAfterFailure } from './platformState'
import {
  createLatestRequestGuard,
  executeTool,
  formatJson,
  toolApiUrl,
} from './toolExecution'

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

type ToolSummary = {
  id: string
  kind: 'tool'
  version: string
  summary: string
  contract_url: string
  execute_url: string
}

type ToolCatalog = {
  api_version: string
  registry_version: string
  tools: ToolSummary[]
}

type ToolDetail = {
  api_version: string
  tool: ToolSummary
  request_schema: Record<string, unknown>
  example_request: Record<string, unknown>
  execute_url: string
}

type PlatformState = {
  live: Health
  ready: Health
  registry: CapabilityRegistry
  catalog: ToolCatalog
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
  const [selectedToolId, setSelectedToolId] = useState<string | null>(null)
  const [toolDetail, setToolDetail] = useState<ToolDetail | null>(null)
  const [toolInput, setToolInput] = useState('')
  const [toolResult, setToolResult] = useState<unknown>(null)
  const [toolError, setToolError] = useState<string | null>(null)
  const [loadingTool, setLoadingTool] = useState(false)
  const [executing, setExecuting] = useState(false)
  const executionGuard = useRef(createLatestRequestGuard()).current

  const refresh = useCallback(async () => {
    executionGuard.invalidate()
    setExecuting(false)
    setLoading(true)
    try {
      const [live, ready, registry, catalog] = await Promise.all([
        getJson<Health>('/health/live'),
        getJson<Health>('/health/ready'),
        getJson<CapabilityRegistry>('/api/v1/capabilities'),
        getJson<ToolCatalog>('/api/v1/tools'),
      ])
      setState({ live, ready, registry, catalog })
      setSelectedToolId((current) =>
        current && catalog.tools.some((tool) => tool.id === current)
          ? current
          : (catalog.tools[0]?.id ?? null),
      )
      setError(null)
    } catch (requestError) {
      setState((previousState) => nextPlatformStateAfterFailure(previousState))
      setSelectedToolId(null)
      setToolDetail(null)
      setError(requestError instanceof Error ? requestError.message : 'Unable to reach platform')
    } finally {
      setLoading(false)
    }
  }, [executionGuard])

  useEffect(() => {
    void refresh()
  }, [refresh])

  useEffect(() => {
    if (!selectedToolId || !state) {
      setToolDetail(null)
      return
    }
    const selectedTool = state.catalog.tools.find((tool) => tool.id === selectedToolId)
    if (!selectedTool) {
      setToolDetail(null)
      return
    }
    let active = true
    executionGuard.invalidate()
    setExecuting(false)
    setLoadingTool(true)
    setToolError(null)
    setToolResult(null)
    void Promise.resolve()
      .then(() => getJson<ToolDetail>(toolApiUrl(selectedTool.id, selectedTool.contract_url, 'contract')))
      .then((detail) => {
        if (!active) return
        if (detail.tool.id !== selectedTool.id) {
          throw new Error(`tool contract identity mismatch for ${selectedTool.id}`)
        }
        toolApiUrl(selectedTool.id, detail.execute_url, 'execute')
        setToolDetail(detail)
        setToolInput(formatJson(detail.example_request))
      })
      .catch((requestError: unknown) => {
        if (!active) return
        setToolDetail(null)
        setToolError(
          requestError instanceof Error ? requestError.message : 'Unable to load tool contract',
        )
      })
      .finally(() => {
        if (active) setLoadingTool(false)
      })
    return () => {
      active = false
    }
  }, [executionGuard, selectedToolId, state])

  const runSelectedTool = useCallback(async () => {
    if (!toolDetail) return
    const isCurrentRequest = executionGuard.begin()
    setExecuting(true)
    setToolError(null)
    setToolResult(null)
    try {
      const result = await executeTool(
        toolDetail.tool.id,
        toolDetail.execute_url,
        toolInput,
        (url, init) => fetch(url, init),
      )
      if (isCurrentRequest()) setToolResult(result)
    } catch (requestError) {
      if (isCurrentRequest()) {
        setToolError(requestError instanceof Error ? requestError.message : 'Execution failed')
      }
    } finally {
      if (isCurrentRequest()) setExecuting(false)
    }
  }, [executionGuard, toolDetail, toolInput])

  const isReady = state?.ready.status === 'ready'
  const requiredFields = Array.isArray(toolDetail?.request_schema.required)
    ? toolDetail.request_schema.required.join(', ')
    : 'none'

  return (
    <main className="shell">
      <header className="hero">
        <div>
          <p className="eyebrow">BioModStack</p>
          <h1>BioModStack Stats Toolkit</h1>
          <p className="subtitle">
            Discover, configure, and execute deterministic statistical tools through the versioned
            API contract.
          </p>
        </div>
        <button type="button" onClick={() => void refresh()} disabled={loading}>
          {loading ? 'Checking…' : 'Refresh platform'}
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
            <p className="card-label">Executable tools</p>
            <strong>{state?.catalog.tools.length ?? 0}</strong>
            <span>Static allowlist exposed through JSON HTTP</span>
          </article>
          <article className="card">
            <p className="card-label">API contract</p>
            <strong>{state?.catalog.api_version ?? '—'}</strong>
            <span>Registry {state?.catalog.registry_version ?? '—'}</span>
          </article>
        </div>
      </section>

      <section aria-labelledby="workbench-heading">
        <div className="section-heading">
          <div>
            <h2 id="workbench-heading">Analysis workbench</h2>
            <p className="section-copy">Select a tool, edit its discovered example, and run it.</p>
          </div>
          <span>{state?.catalog.tools.length ?? 0} available</span>
        </div>

        <div className="workbench">
          <nav className="tool-list" aria-label="Statistical tools">
            {state?.catalog.tools.map((tool) => (
              <button
                className={`tool-option ${selectedToolId === tool.id ? 'active' : ''}`}
                key={tool.id}
                type="button"
                aria-pressed={selectedToolId === tool.id}
                onClick={() => {
                  executionGuard.invalidate()
                  setExecuting(false)
                  setSelectedToolId(tool.id)
                }}
              >
                <strong>{tool.id}</strong>
                <span>{tool.summary}</span>
              </button>
            ))}
            {!loading && state?.catalog.tools.length === 0 ? (
              <p className="empty">No executable tools are currently registered.</p>
            ) : null}
          </nav>

          <div className="analysis-panel">
            {loadingTool ? <p className="empty">Loading tool contract…</p> : null}
            {toolDetail ? (
              <>
                <div className="tool-heading">
                  <div>
                    <p className="eyebrow">Selected tool</p>
                    <h3>{toolDetail.tool.id}</h3>
                    <p>{toolDetail.tool.summary}</p>
                  </div>
                  <span className="version-chip">v{toolDetail.tool.version}</span>
                </div>

                <div className="contract-summary">
                  <span>
                    Required: <strong>{requiredFields}</strong>
                  </span>
                  <span>
                    Additional fields:{' '}
                    <strong>
                      {toolDetail.request_schema.additionalProperties === false
                        ? 'rejected'
                        : 'allowed'}
                    </strong>
                  </span>
                </div>

                <label className="input-label" htmlFor="tool-input">
                  Request JSON
                </label>
                <textarea
                  id="tool-input"
                  spellCheck={false}
                  value={toolInput}
                  onChange={(event) => setToolInput(event.target.value)}
                />
                <div className="action-row">
                  <button
                    type="button"
                    onClick={() => void runSelectedTool()}
                    disabled={executing || loadingTool || !isReady}
                  >
                    {executing ? 'Running…' : 'Run analysis'}
                  </button>
                  <button
                    className="secondary-button"
                    type="button"
                    onClick={() => {
                      setToolInput(formatJson(toolDetail.example_request))
                      setToolError(null)
                      setToolResult(null)
                    }}
                    disabled={executing}
                  >
                    Reset example
                  </button>
                </div>

                {toolError ? (
                  <p className="alert" role="alert">
                    Analysis failed: {toolError}
                  </p>
                ) : null}

                <div className="result-panel" aria-live="polite">
                  <div className="result-heading">
                    <h4>Result</h4>
                    <span>{toolResult ? 'Completed' : 'Waiting for execution'}</span>
                  </div>
                  {toolResult ? (
                    <pre>{formatJson(toolResult)}</pre>
                  ) : (
                    <p className="empty-result">
                      Validated results, tool identity, warnings, and provenance will appear here.
                    </p>
                  )}
                </div>

                <details className="schema-panel">
                  <summary>View machine-readable request schema</summary>
                  <pre>{formatJson(toolDetail.request_schema)}</pre>
                </details>
              </>
            ) : !loadingTool ? (
              <p className="empty">Select an available tool to load its execution contract.</p>
            ) : null}
          </div>
        </div>
      </section>

      <section aria-labelledby="capabilities-heading">
        <div className="section-heading">
          <h2 id="capabilities-heading">Platform capabilities</h2>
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
