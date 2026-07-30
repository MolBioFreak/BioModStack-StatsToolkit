import { StrictMode, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import {
  buildAnalysisCsv,
  buildVisualization,
  type JsonObject,
} from './analysisWorkbench'
import { GuidedToolForm } from './GuidedToolForm'
import { nextPlatformStateAfterFailure } from './platformState'
import { ScientificVisualization } from './ScientificVisualization'
import {
  createLatestRequestGuard,
  executeTool,
  formatJson,
  parseToolInput,
  toolApiUrl,
} from './toolExecution'

type Dependency = { id: string; ready: boolean; detail: string }
type Health = {
  status: 'alive' | 'ready' | 'not_ready'
  service: string
  version: string
  dependencies?: Dependency[]
}
type Capability = { id: string; version: string; summary: string }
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
type ToolCatalog = { api_version: string; registry_version: string; tools: ToolSummary[] }
type ToolDetail = {
  api_version: string
  tool: ToolSummary
  request_schema: Record<string, unknown>
  example_request: JsonObject
  execute_url: string
}
type PlatformState = {
  live: Health
  ready: Health
  registry: CapabilityRegistry
  catalog: ToolCatalog
}

const TOOL_PRESENTATION: Record<string, { label: string; family: string; short: string }> = {
  'doe.generate_design': {
    label: 'Generate experimental design',
    family: 'Design of experiments',
    short: 'Create factorial, response-surface, or screening run matrices.',
  },
  'doe.fit_quadratic_response_surface': {
    label: 'Fit response surface',
    family: 'Design of experiments',
    short: 'Model a measured response over a coded-factor design.',
  },
  'inference.one_sample_t': {
    label: 'One-sample comparison',
    family: 'Statistical inference',
    short: 'Compare one sample mean with a reference value.',
  },
  'inference.paired_t': {
    label: 'Paired comparison',
    family: 'Statistical inference',
    short: 'Compare matched before/after or paired measurements.',
  },
  'inference.welch_t': {
    label: 'Independent-group comparison',
    family: 'Statistical inference',
    short: 'Compare two independent groups without assuming equal variance.',
  },
  'models.simple_ols': {
    label: 'Linear regression',
    family: 'Regression',
    short: 'Fit and diagnose a simple X-to-Y linear model.',
  },
  'quality.individuals_limits': {
    label: 'Individuals control chart',
    family: 'Quality engineering',
    short: 'Visualize ordered measurements against statistical control limits.',
  },
  'quality.individuals_capability': {
    label: 'Individuals capability',
    family: 'Quality engineering',
    short: 'Estimate within/overall capability from individual observations.',
  },
  'quality.process_capability': {
    label: 'Subgroup process capability',
    family: 'Quality engineering',
    short: 'Estimate Cp/Cpk and Pp/Ppk from consecutive subgroups.',
  },
}

const FAMILY_ORDER = ['Statistical inference', 'Regression', 'Quality engineering', 'Design of experiments']

async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(path, { headers: { Accept: 'application/json' } })
  const body = (await response.json()) as T
  if (!response.ok && response.status !== 503) {
    throw new Error(`Request failed with status ${response.status}`)
  }
  return body
}

function downloadJson(filename: string, value: unknown) {
  const blob = new Blob([`${formatJson(value)}\n`], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.click()
  URL.revokeObjectURL(url)
}

function downloadCsv(filename: string, value: string) {
  const blob = new Blob([value], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.click()
  URL.revokeObjectURL(url)
}

function App() {
  const [state, setState] = useState<PlatformState | null>(null)
  const [platformError, setPlatformError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [selectedToolId, setSelectedToolId] = useState<string | null>(null)
  const [toolDetail, setToolDetail] = useState<ToolDetail | null>(null)
  const [toolRequest, setToolRequest] = useState<JsonObject | null>(null)
  const [advancedInput, setAdvancedInput] = useState('')
  const [formRevision, setFormRevision] = useState(0)
  const [executedRequest, setExecutedRequest] = useState<JsonObject | null>(null)
  const [toolResult, setToolResult] = useState<unknown>(null)
  const [toolError, setToolError] = useState<string | null>(null)
  const [loadingTool, setLoadingTool] = useState(false)
  const [executing, setExecuting] = useState(false)
  const executionGuard = useRef(createLatestRequestGuard()).current
  const autoExecutedTool = useRef<string | null>(null)

  const refresh = useCallback(async () => {
    executionGuard.invalidate()
    setExecuting(false)
    setLoading(true)
    try {
      const [live, ready, registry, catalog] = await Promise.all([
        getJson<Health>('health/live'),
        getJson<Health>('health/ready'),
        getJson<CapabilityRegistry>('api/v1/capabilities'),
        getJson<ToolCatalog>('api/v1/tools'),
      ])
      setState({ live, ready, registry, catalog })
      setSelectedToolId((current) =>
        current && catalog.tools.some((tool) => tool.id === current)
          ? current
          : (catalog.tools.find((tool) => tool.id === 'inference.one_sample_t')?.id ?? catalog.tools[0]?.id ?? null),
      )
      setPlatformError(null)
    } catch (requestError) {
      setState((previousState) => nextPlatformStateAfterFailure(previousState))
      setSelectedToolId(null)
      setToolDetail(null)
      setPlatformError(requestError instanceof Error ? requestError.message : 'Unable to reach platform')
    } finally {
      setLoading(false)
    }
  }, [executionGuard])

  useEffect(() => { void refresh() }, [refresh])

  useEffect(() => {
    if (!selectedToolId || !state) {
      setToolDetail(null)
      return
    }
    const selectedTool = state.catalog.tools.find((tool) => tool.id === selectedToolId)
    if (!selectedTool) return
    let active = true
    executionGuard.invalidate()
    setExecuting(false)
    setLoadingTool(true)
    setToolError(null)
    setToolResult(null)
    setExecutedRequest(null)
    void getJson<ToolDetail>(toolApiUrl(selectedTool.id, selectedTool.contract_url, 'contract'))
      .then((detail) => {
        if (!active) return
        if (detail.tool.id !== selectedTool.id) {
          throw new Error(`tool contract identity mismatch for ${selectedTool.id}`)
        }
        toolApiUrl(selectedTool.id, detail.execute_url, 'execute')
        setToolDetail(detail)
        setToolRequest(detail.example_request)
        setAdvancedInput(formatJson(detail.example_request))
        setFormRevision((revision) => revision + 1)
      })
      .catch((requestError: unknown) => {
        if (!active) return
        setToolDetail(null)
        setToolError(requestError instanceof Error ? requestError.message : 'Unable to load tool contract')
      })
      .finally(() => { if (active) setLoadingTool(false) })
    return () => { active = false }
  }, [executionGuard, selectedToolId, state])

  const groupedTools = useMemo(() => {
    const groups = new Map<string, ToolSummary[]>()
    for (const family of FAMILY_ORDER) groups.set(family, [])
    for (const tool of state?.catalog.tools ?? []) {
      const family = TOOL_PRESENTATION[tool.id]?.family ?? 'Other'
      groups.set(family, [...(groups.get(family) ?? []), tool])
    }
    return [...groups.entries()].filter(([, tools]) => tools.length > 0)
  }, [state])

  const selectTool = (toolId: string) => {
    executionGuard.invalidate()
    setExecuting(false)
    setSelectedToolId(toolId)
  }

  const updateRequest = (request: JsonObject) => {
    setToolRequest(request)
    setAdvancedInput(formatJson(request))
    setToolResult(null)
    setExecutedRequest(null)
    setToolError(null)
  }

  const applyAdvancedJson = () => {
    try {
      const request = parseToolInput(advancedInput)
      setToolRequest(request)
      setFormRevision((revision) => revision + 1)
      setToolResult(null)
      setExecutedRequest(null)
      setToolError(null)
    } catch (requestError) {
      setToolError(requestError instanceof Error ? requestError.message : 'Invalid JSON request')
    }
  }

  const resetExample = () => {
    if (!toolDetail) return
    setToolRequest(toolDetail.example_request)
    setAdvancedInput(formatJson(toolDetail.example_request))
    setFormRevision((revision) => revision + 1)
    setToolResult(null)
    setExecutedRequest(null)
    setToolError(null)
  }

  const runSelectedTool = useCallback(async () => {
    if (!toolDetail || !toolRequest) return
    const requestSnapshot = structuredClone(toolRequest)
    const isCurrentRequest = executionGuard.begin()
    setExecuting(true)
    setToolError(null)
    setToolResult(null)
    setExecutedRequest(null)
    try {
      const result = await executeTool(
        toolDetail.tool.id,
        toolDetail.execute_url,
        formatJson(requestSnapshot),
        (url, init) => fetch(url, init),
      )
      if (isCurrentRequest()) {
        setToolResult(result)
        setExecutedRequest(requestSnapshot)
      }
    } catch (requestError) {
      if (isCurrentRequest()) {
        setToolError(requestError instanceof Error ? requestError.message : 'Execution failed')
      }
    } finally {
      if (isCurrentRequest()) setExecuting(false)
    }
  }, [executionGuard, toolDetail, toolRequest])

  useEffect(() => {
    if (
      !toolDetail
      || !toolRequest
      || state?.ready.status !== 'ready'
      || autoExecutedTool.current === toolDetail.tool.id
    ) return
    autoExecutedTool.current = toolDetail.tool.id
    void runSelectedTool()
  }, [runSelectedTool, state?.ready.status, toolDetail, toolRequest])

  const isReady = state?.ready.status === 'ready'
  const presentation = selectedToolId ? TOOL_PRESENTATION[selectedToolId] : null
  const visualization = toolResult && executedRequest && selectedToolId
    ? buildVisualization(selectedToolId, executedRequest, toolResult)
    : null

  return (
    <main className="shell compact">
      <header className="hero">
        <div>
          <h1>BioModStack Stats Toolkit</h1>
          <p className="subtitle">
            Guided statistical analysis for real measurements, with purpose-built scientific charts and an exact versioned API underneath.
          </p>
        </div>
        <div className="runtime-summary">
          <a className="bms-return-link" href="/"><span aria-hidden="true">←</span> Back to BioModStack</a>
          <span className={`status-pill ${isReady ? 'ok' : 'waiting'}`}>{isReady ? 'Ready' : loading ? 'Checking' : 'Not ready'}</span>
          <button className="secondary-button" type="button" onClick={() => void refresh()} disabled={loading}>{loading ? 'Checking…' : 'Refresh'}</button>
        </div>
      </header>

      {platformError ? <p className="alert">Platform unavailable: {platformError}</p> : null}

      <section className="workspace" aria-labelledby="workbench-heading">
        <aside className="tool-sidebar">
          <div className="sidebar-heading">
            <p className="eyebrow">Analyses</p>
            <h2 id="workbench-heading">Choose a workflow</h2>
            <p>{state?.catalog.tools.length ?? 0} validated tools</p>
          </div>
          {groupedTools.map(([family, tools]) => (
            <div className="tool-family" key={family}>
              <h3>{family}</h3>
              {tools.map((tool) => {
                const item = TOOL_PRESENTATION[tool.id]
                return <button className={`tool-option ${selectedToolId === tool.id ? 'active' : ''}`} key={tool.id} type="button" aria-pressed={selectedToolId === tool.id} onClick={() => selectTool(tool.id)}>
                  <strong>{item?.label ?? tool.id}</strong>
                  <span>{item?.short ?? tool.summary}</span>
                  <span className="tool-action">Open workflow <b aria-hidden="true">→</b></span>
                </button>
              })}
            </div>
          ))}
        </aside>

        <div className="analysis-panel">
          {loadingTool ? <p className="empty">Loading analysis contract…</p> : null}
          {toolDetail && toolRequest ? (
            <>
              <div className="tool-heading">
                <div>
                  <p className="eyebrow">{presentation?.family ?? 'Analysis'}</p>
                  <h3>{presentation?.label ?? toolDetail.tool.id}</h3>
                  <p>{presentation?.short ?? toolDetail.tool.summary}</p>
                </div>
                <span className="version-chip">v{toolDetail.tool.version}</span>
              </div>

              {toolError ? <p className="alert" role="alert">Analysis unavailable: {toolError}</p> : null}

              {visualization ? (
                <>
                  <div className="example-result-banner">
                    <div>
                      <strong>Live example visualization</strong>
                      <span>Calculated now through the real API—not a static mockup.</span>
                    </div>
                    <button type="button" onClick={() => document.getElementById('guided-setup')?.scrollIntoView({ behavior: 'smooth', block: 'start' })}>
                      Use my data
                    </button>
                  </div>
                  <ScientificVisualization model={visualization} />
                  <div className="export-row">
                    <button className="secondary-button" type="button" onClick={() => {
                      if (executedRequest) {
                        downloadCsv(
                          `${toolDetail.tool.id}-analysis.csv`,
                          buildAnalysisCsv(toolDetail.tool.id, executedRequest, toolResult),
                        )
                      }
                    }}>Download analysis CSV</button>
                    <button className="secondary-button" type="button" onClick={() => downloadJson(`${toolDetail.tool.id}-result.json`, toolResult)}>Download result JSON</button>
                    <button className="secondary-button" type="button" onClick={() => downloadJson(`${toolDetail.tool.id}-request.json`, executedRequest)}>Download request JSON</button>
                  </div>
                </>
              ) : (
                <div className="result-empty">
                  <div className="empty-illustration"><span /><span /><span /></div>
                  <div><h4>{executing ? 'Building the live example visualization…' : 'Visualization unavailable'}</h4><p>{executing ? 'The selected workflow runs automatically with validated example data.' : 'Check the runtime status or configure your own data below.'}</p></div>
                </div>
              )}

              <section id="guided-setup" className="guided-setup-section" aria-label="Configure analysis with your data">
                <div className="custom-data-heading">
                  <p className="eyebrow">Your data</p>
                  <h4>Configure and rerun this analysis</h4>
                  <p>Replace the example values, paste measurements, or import CSV/TSV data.</p>
                </div>
                <GuidedToolForm
                  key={`${toolDetail.tool.id}-${formRevision}`}
                  toolId={toolDetail.tool.id}
                  schema={toolDetail.request_schema}
                  request={toolRequest}
                  onRequestChange={updateRequest}
                  onValidationError={setToolError}
                />

                <div className="run-bar">
                  <button type="button" onClick={() => void runSelectedTool()} disabled={executing || loadingTool || !isReady || Boolean(toolError)}>
                    {executing ? 'Running analysis…' : 'Run with my data'}
                  </button>
                  <button className="secondary-button" type="button" onClick={resetExample} disabled={executing}>Restore example values</button>
                  <span>{isReady ? 'Executes through the same allowlisted API used by agents.' : 'Runtime is not ready.'}</span>
                </div>
              </section>

              <details className="advanced-panel">
                <summary>Advanced JSON request</summary>
                <div className="advanced-content">
                  <p>Edit the exact machine-readable request only when the guided controls are insufficient.</p>
                  <textarea id="advanced-input" spellCheck={false} value={advancedInput} onChange={(event) => setAdvancedInput(event.target.value)} />
                  <div className="action-row"><button className="secondary-button" type="button" onClick={applyAdvancedJson}>Apply JSON to guided setup</button></div>
                </div>
              </details>

              {toolResult ? <details className="schema-panel"><summary>Raw execution response</summary><pre>{formatJson(toolResult)}</pre></details> : null}
              <details className="schema-panel"><summary>Machine-readable request schema</summary><pre>{formatJson(toolDetail.request_schema)}</pre></details>
            </>
          ) : !loadingTool ? <p className="empty">Select an analysis to begin.</p> : null}
        </div>
      </section>

      <details className="platform-details">
        <summary>Runtime and registered capability details</summary>
        <div className="status-grid">
          <article className="card"><p className="card-label">Process</p><strong>{state?.live.status ?? 'unknown'}</strong><span>Version {state?.live.version ?? '—'}</span></article>
          <article className="card"><p className="card-label">Executable tools</p><strong>{state?.catalog.tools.length ?? 0}</strong><span>Static API allowlist</span></article>
          <article className="card"><p className="card-label">API contract</p><strong>{state?.catalog.api_version ?? '—'}</strong><span>Registry {state?.catalog.registry_version ?? '—'}</span></article>
        </div>
      </details>
    </main>
  )
}

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
