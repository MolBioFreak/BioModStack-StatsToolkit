import { StrictMode, useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import './plotly/plotly.css'
import './eda/eda.css'
import {
  buildAnalysisCsv,
  buildVisualization,
  initialRequestForTool,
  type JsonObject,
} from './analysisWorkbench'
import { DatasetBindingForm, GuidedToolForm } from './GuidedToolForm'
import { DurableApi, type RunStatus } from './durableApi'
import { DurableWorkbenchController, readInitialRunIdFromLocation, readInitialViewModeFromLocation, type InitialViewMode } from './durableWorkbench'
import { DatasetEdaExplorer } from './eda/DatasetEdaExplorer'
import { nextPlatformStateAfterFailure } from './platformState'
import { RunProvenanceReceipt } from './RunProvenanceReceipt'
import { ScientificVisualization } from './ScientificVisualization'
import type { FigureInspectorState } from './plotly/figureInspector'
import { installBmsThemeBridge } from './themeBridge'
import {
  buildDatasetRunSpec,
  canVisualizeRun,
  describeDatasetBinding,
  groupToolsByFamily,
  TOOL_PRESENTATION,
  visualizationRequestFromRun,
} from './toolCatalog'
import { createLatestRequestGuard, formatJson, parseToolInput, toolApiUrl } from './toolExecution'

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


const RUN_STATUSES: RunStatus[] = [
  'accepted',
  'validating',
  'prepared',
  'running',
  'materializing',
  'completed',
  'rejected',
  'failed',
  'recovery_required',
]
const FAILURE_STATUSES = new Set<RunStatus>(['rejected', 'failed', 'recovery_required'])

async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(path, { headers: { Accept: 'application/json' } })
  const body = (await response.json()) as T
  if (!response.ok && response.status !== 503) {
    throw new Error(`Request failed with status ${response.status}`)
  }
  return body
}



function displayValue(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'string') return value
  const encoded = JSON.stringify(value)
  return encoded === undefined ? String(value) : encoded
}

function formatTimestamp(value: string | null | undefined): string {
  if (!value) return '—'
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString()
}

function utcToLocalDateTimeInput(value: string): string {
  if (!value) return ''
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return ''
  const pad = (part: number) => String(part).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

function localDateTimeInputToUtc(value: string): string {
  if (!value) return ''
  const date = new Date(value)
  return Number.isFinite(date.getTime()) ? date.toISOString() : ''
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
  const durableController = useMemo(
    () => new DurableWorkbenchController(new DurableApi(), { historyPageSize: 10 }),
    [],
  )
  const [durable, setDurable] = useState(durableController.snapshot)
  const [state, setState] = useState<PlatformState | null>(null)
  const [platformError, setPlatformError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [selectedToolId, setSelectedToolId] = useState<string | null>(null)
  const [toolDetail, setToolDetail] = useState<ToolDetail | null>(null)
  const [toolRequest, setToolRequest] = useState<JsonObject | null>(null)
  const [advancedInput, setAdvancedInput] = useState('')
  const [formRevision, setFormRevision] = useState(0)
  const [toolError, setToolError] = useState<string | null>(null)
  const [loadingTool, setLoadingTool] = useState(false)
  const failedContract = useRef(false)
  const [contractRetry, setContractRetry] = useState(0)
  const [workspaceName, setWorkspaceName] = useState('')
  const [workspaceDescription, setWorkspaceDescription] = useState('')
  const [datasetName, setDatasetName] = useState('')
  const [datasetFile, setDatasetFile] = useState<File | null>(null)
  const [datasetBindings, setDatasetBindings] = useState<Record<string, string[]>>({})
  const [datasetParameters, setDatasetParameters] = useState<JsonObject>({})
  const [newRunTitle, setNewRunTitle] = useState('')
  const [newRunNotes, setNewRunNotes] = useState('')
  const [editingRunLabels, setEditingRunLabels] = useState(false)
  const [editRunTitle, setEditRunTitle] = useState('')
  const [editRunNotes, setEditRunNotes] = useState('')
  const [savingRunLabels, setSavingRunLabels] = useState(false)
  const [runLabelStatus, setRunLabelStatus] = useState<string | null>(null)

  useEffect(() => installBmsThemeBridge(), [])

  const initialRunId = useMemo(() => readInitialRunIdFromLocation(), [])
  const [viewMode, setViewMode] = useState<InitialViewMode>(() => readInitialViewModeFromLocation())
  const linkedRunSectionRef = useRef<HTMLElement | null>(null)
  const didAutoFocusLinkedRunRef = useRef(false)

  useEffect(() => {
    const unsubscribe = durableController.subscribe(setDurable)
    void durableController.initialize(initialRunId)
    return () => {
      unsubscribe()
      durableController.dispose()
    }
  }, [durableController, initialRunId])

  const savedToolId = state?.catalog.tools.find(tool => tool.id === durable.selectedRun?.tool_id)?.id
  useEffect(() => {
    if (savedToolId) setSelectedToolId(savedToolId)
  }, [durable.selectedRun?.run_id, savedToolId])

  const platformRequestGuard = useMemo(() => createLatestRequestGuard(), [])
  const refresh = useCallback(async () => {
    const isCurrent = platformRequestGuard.begin()
    setLoading(true)
    try {
      const [live, ready, registry, catalog] = await Promise.all([
        getJson<Health>('health/live'),
        getJson<Health>('health/ready'),
        getJson<CapabilityRegistry>('api/v1/capabilities'),
        getJson<ToolCatalog>('api/v1/tools'),
      ])
      if (!isCurrent()) return
      setState({ live, ready, registry, catalog })
      // Refresh remains an explicit retry for a failed contract, never for a stable form.
      if (failedContract.current) setContractRetry((revision) => revision + 1)
      setSelectedToolId((current) =>
        current && catalog.tools.some((tool) => tool.id === current)
          ? current
          : (catalog.tools.find((tool) => tool.id === 'inference.one_sample_t')?.id ?? catalog.tools[0]?.id ?? null),
      )
      setPlatformError(null)
    } catch (requestError) {
      if (!isCurrent()) return
      setState((previousState) => nextPlatformStateAfterFailure(previousState))
      setSelectedToolId(null)
      setToolDetail(null)
      setPlatformError(requestError instanceof Error ? requestError.message : 'Unable to reach platform')
    } finally {
      if (isCurrent()) setLoading(false)
    }
  }, [platformRequestGuard])

  useEffect(() => {
    void refresh()
    return () => platformRequestGuard.invalidate()
  }, [refresh, platformRequestGuard])

  const selectedTool = state?.catalog.tools.find((tool) => tool.id === selectedToolId)
  const contractToolId = selectedTool?.id
  const contractVersion = selectedTool?.version
  const contractUrl = selectedTool?.contract_url

  useEffect(() => {
    failedContract.current = false
    if (!contractToolId || contractUrl === undefined) {
      setToolDetail(null)
      setLoadingTool(false)
      return
    }
    let active = true
    setLoadingTool(true)
    setToolError(null)
    void Promise.resolve()
      .then(() => getJson<ToolDetail>(toolApiUrl(contractToolId, contractUrl, 'contract')))
      .then((detail) => {
        if (!active) return
        if (detail.tool.id !== contractToolId) {
          throw new Error(`tool contract identity mismatch for ${contractToolId}`)
        }
        toolApiUrl(contractToolId, detail.execute_url, 'execute')
        const initialRequest = initialRequestForTool(detail.tool.id, detail.example_request)
        setToolDetail(detail)
        setToolRequest(initialRequest)
        setAdvancedInput(formatJson(initialRequest))
        setFormRevision((revision) => revision + 1)
      })
      .catch((requestError: unknown) => {
        if (!active) return
        failedContract.current = true
        setToolDetail(null)
        setToolError(requestError instanceof Error ? requestError.message : 'Unable to load tool contract')
      })
      .finally(() => { if (active) setLoadingTool(false) })
    // Stable metadata is not a draft reset. Hydrate only on contract identity
    // changes or an explicit retry of a failed load, retaining the existing defaults.
    return () => { active = false }
  }, [contractToolId, contractVersion, contractUrl, contractRetry])

  const groupedTools = useMemo(() => groupToolsByFamily(state?.catalog.tools ?? []), [state])

  const bindingDescriptor = useMemo(
    () => (toolDetail ? describeDatasetBinding(toolDetail.tool.id, toolDetail.request_schema, toolDetail.example_request) : null),
    [toolDetail],
  )

  useEffect(() => {
    setDatasetBindings({})
    setDatasetParameters(bindingDescriptor ? structuredClone(bindingDescriptor.initialParameters) : {})
  }, [bindingDescriptor, durable.selectedDatasetVersionId])

  const isDatasetBindingActive = Boolean(durable.selectedDatasetVersionId && durable.datasetDetail)
  const datasetBindingBlocker = useMemo(() => {
    if (!isDatasetBindingActive || !bindingDescriptor) return null
    if (bindingDescriptor.roles.length === 0) {
      return 'This workflow does not use tabular dataset columns; switch to Direct guided inputs.'
    }
    try {
      buildDatasetRunSpec(bindingDescriptor.roles, datasetBindings, datasetParameters)
      return null
    } catch (error) {
      return error instanceof Error ? error.message : 'Complete required dataset column bindings.'
    }
  }, [bindingDescriptor, datasetBindings, datasetParameters, isDatasetBindingActive])

  const updateRequest = (request: JsonObject) => {
    setToolRequest(request)
    setAdvancedInput(formatJson(request))
    setToolError(null)
  }

  const applyAdvancedJson = () => {
    try {
      const request = parseToolInput(advancedInput)
      setToolRequest(request)
      setFormRevision((revision) => revision + 1)
      setToolError(null)
    } catch (requestError) {
      setToolError(requestError instanceof Error ? requestError.message : 'Invalid JSON request')
    }
  }

  const runSelectedTool = useCallback(async () => {
    if (!toolDetail || !toolRequest) return
    setToolError(null)
    const metadata = {
      title: newRunTitle.trim() || undefined,
      notes: newRunNotes.trim() || undefined,
    }
    try {
      if (isDatasetBindingActive && durable.selectedDatasetVersionId && bindingDescriptor) {
        const { variables, parameters } = buildDatasetRunSpec(
          bindingDescriptor.roles,
          datasetBindings,
          datasetParameters,
        )
        await durableController.createDatasetRun(
          toolDetail.tool.id,
          durable.selectedDatasetVersionId,
          variables,
          parameters,
          metadata,
        )
      } else {
        await durableController.createRun(
          toolDetail.tool.id,
          structuredClone(toolRequest),
          metadata,
        )
      }
      setNewRunTitle('')
      setNewRunNotes('')
    } catch (requestError) {
      setToolError(requestError instanceof Error ? requestError.message : 'Execution failed')
    }
  }, [
    bindingDescriptor,
    datasetBindings,
    datasetParameters,
    durable.selectedDatasetVersionId,
    durableController,
    isDatasetBindingActive,
    newRunNotes,
    newRunTitle,
    toolDetail,
    toolRequest,
  ])

  const notifyParentRunUpdated = useCallback((runId: string, title: string | null, notes: string | null) => {
    if (typeof window === 'undefined' || window.parent === window) return
    let targetOrigin = window.location.origin
    if (document.referrer) {
      try {
        targetOrigin = new URL(document.referrer).origin
      } catch {
        targetOrigin = window.location.origin
      }
    }
    window.parent.postMessage(
      { type: 'bms-stats-run-updated', runId, title, notes },
      targetOrigin,
    )
  }, [])

  const openRunLabelEditor = useCallback(() => {
    setEditRunTitle(durable.selectedRun?.title ?? '')
    setEditRunNotes(durable.selectedRun?.notes ?? '')
    setRunLabelStatus(null)
    setEditingRunLabels(true)
  }, [durable.selectedRun])

  const saveRunLabels = useCallback(async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const current = durable.selectedRun
    if (!current) return
    setSavingRunLabels(true)
    setRunLabelStatus(null)
    try {
      const updated = await durableController.updateRunMetadata(current.run_id, {
        title: editRunTitle.trim() || null,
        notes: editRunNotes.trim() || null,
        expectedRevision: current.revision,
      })
      setEditingRunLabels(false)
      setRunLabelStatus('Saved')
      notifyParentRunUpdated(updated.run_id, updated.title ?? null, updated.notes ?? null)
    } catch (error) {
      setRunLabelStatus(error instanceof Error ? error.message : 'Could not save name/caption')
    } finally {
      setSavingRunLabels(false)
    }
  }, [durable.selectedRun, durableController, editRunNotes, editRunTitle, notifyParentRunUpdated])

  const savePanelFigureSettings = useCallback(
    async (panelKey: string, patch: Partial<FigureInspectorState> | null) => {
      const current = durable.selectedRun
      if (!current) return
      await durableController.updateRunMetadata(current.run_id, {
        figureSettingsPatch: { [panelKey]: patch as Record<string, unknown> | null },
        expectedRevision: current.revision,
      })
    },
    [durable.selectedRun, durableController],
  )

  useEffect(() => {
    setEditingRunLabels(false)
    setRunLabelStatus(null)
  }, [durable.selectedRun?.run_id])

  const createWorkspace = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    try {
      await durableController.createWorkspace(workspaceName, workspaceDescription)
      setWorkspaceName('')
      setWorkspaceDescription('')
    } catch {
      // Controller publishes the safe server error.
    }
  }

  const importDataset = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!datasetFile) return
    const form = event.currentTarget
    try {
      await durableController.importDataset(datasetName, datasetFile)
      setDatasetName('')
      setDatasetFile(null)
      form.reset()
    } catch {
      // Controller publishes the safe server error.
    }
  }

  const selectSavedRun = async (runId: string) => {
    setToolError(null)
    await durableController.loadRun(runId)
  }

  const rerunSelected = async () => {
    try {
      await durableController.rerunSelected()
    } catch {
      // Controller publishes the safe server error.
    }
  }

  const isReady = state?.ready.status === 'ready'
  const executing = durable.runStatus === 'loading'
  const presentation = selectedToolId ? TOOL_PRESENTATION[selectedToolId] : null
  const selectedRun = durable.selectedRun
  const visualizableRun = canVisualizeRun(selectedRun) ? selectedRun : null
  const visualizationRequest = visualizationRequestFromRun(visualizableRun)
  const visualization = visualizableRun
    ? buildVisualization(visualizableRun.tool_id, visualizationRequest, visualizableRun.result)
    : null
  const receiptTimestamp = selectedRun?.completed_at
    ?? selectedRun?.failed_at
    ?? selectedRun?.started_at
    ?? selectedRun?.created_at
  const receiptFailure = selectedRun ? FAILURE_STATUSES.has(selectedRun.status) : false
  const persistedError = selectedRun?.status === 'rejected' || selectedRun?.status === 'failed'
    ? selectedRun.error.message
    : null
  const receiptMessage = durable.executionFailure?.message ?? persistedError

  useEffect(() => {
    if (viewMode !== 'workbench' || !initialRunId || didAutoFocusLinkedRunRef.current) return
    if (selectedRun?.run_id !== initialRunId) return
    didAutoFocusLinkedRunRef.current = true
    const target = linkedRunSectionRef.current
    if (target && typeof target.scrollIntoView === 'function') {
      requestAnimationFrame(() => {
        target.scrollIntoView({ block: 'start' })
      })
    }
  }, [initialRunId, selectedRun?.run_id, viewMode])

  const runReceiptSection = selectedRun ? (
    <section ref={linkedRunSectionRef} className={`run-receipt ${receiptFailure ? 'failure' : ''}`} aria-labelledby="receipt-heading" aria-live="polite">
      <div className="receipt-heading">
        <div><p className="eyebrow">Durable execution</p><h4 id="receipt-heading">Saved run receipt</h4></div>
        <span className={`status-pill ${receiptFailure ? 'failed' : selectedRun.status === 'completed' ? 'ok' : 'waiting'}`}>{selectedRun.status}</span>
      </div>
      {receiptFailure && receiptMessage ? <p className="alert" role="alert">{receiptMessage}</p> : null}
      <dl className="receipt-grid">
        <div><dt>Run ID</dt><dd><code>{selectedRun.run_id}</code></dd></div>
        <div><dt>Timestamp</dt><dd>{formatTimestamp(receiptTimestamp)}</dd></div>
        <div><dt>Tool</dt><dd><code>{selectedRun.tool_id ?? 'unavailable'}</code></dd></div>
        <div><dt>Tool version</dt><dd>{selectedRun.tool_version ?? selectedRun.tool?.version ?? 'unavailable'}</dd></div>
        <div><dt>Dataset version</dt><dd><code>{selectedRun.dataset_version_id ?? 'direct inputs'}</code></dd></div>
        {selectedRun.rerun_of_run_id ? <div><dt>Rerun of</dt><dd><code>{selectedRun.rerun_of_run_id}</code></dd></div> : null}
      </dl>

      <RunProvenanceReceipt run={selectedRun} />

      <div className="parameter-provenance">
        <h5>Parameter provenance</h5>
        {Object.entries(selectedRun.parameters ?? {}).length > 0 ? (
          <ul>{Object.entries(selectedRun.parameters ?? {}).map(([name, receipt]) => <li key={name}><code>{name}</code><span>{displayValue(receipt.value)}</span><strong className={`origin-label origin-${receipt.source}`}>{receipt.source.replace('_', ' ')}</strong></li>)}</ul>
        ) : <p className="empty-inline">No parameter receipts were returned for this run.</p>}
      </div>

      <div className="saved-artifacts">
        <div><h5>Saved artifacts</h5><p>Primary server-saved outputs with durable metadata.</p></div>
        {durable.runArtifacts.length > 0 ? (
          <ul>{durable.runArtifacts.map((artifact) => <li key={artifact.artifact_id}><a href={durableController.artifactUrl(artifact.artifact_id)}><strong>Open saved {artifact.kind} artifact</strong><span>{artifact.media_type} · {artifact.size_bytes} bytes</span><code>{artifact.sha256}</code></a></li>)}</ul>
        ) : <p className="empty-inline">No saved artifact metadata was returned for this run.</p>}
      </div>
      <div className="receipt-actions">
        <button type="button" onClick={() => void rerunSelected()} disabled={durable.rerunStatus === 'loading'}>{durable.rerunStatus === 'loading' ? 'Starting durable rerun…' : 'Rerun saved request'}</button>
      </div>
    </section>
  ) : null

  if (viewMode === 'run') {
    const runToolMeta = selectedRun?.tool_id ? TOOL_PRESENTATION[selectedRun.tool_id] : null
    const runStatusPillClass = !selectedRun
      ? 'waiting'
      : receiptFailure
        ? 'failed'
        : selectedRun.status === 'completed'
          ? 'ok'
          : 'waiting'
    return (
      <main className="shell compact run-preview-shell" data-stats-view="run">
        <header className="run-preview-header">
          <div className="run-preview-heading">
            <p className="eyebrow">
              Saved Stats Toolkit run{durable.activeWorkspace ? ` · ${durable.activeWorkspace.name}` : ''}
            </p>
            <div className="run-preview-title-row">
              <h1>{selectedRun?.title || runToolMeta?.label || selectedRun?.tool_id || 'Saved run'}</h1>
              <span className={`status-pill ${runStatusPillClass}`}>
                {selectedRun?.status ?? (durable.runError ? 'unavailable' : 'loading')}
              </span>
            </div>
            {selectedRun?.notes ? <p className="run-notes-display">{selectedRun.notes}</p> : null}
            <div className="run-preview-meta">
              {selectedRun?.title && runToolMeta?.label ? <span>{runToolMeta.label}</span> : null}
              <code>{selectedRun?.run_id ?? initialRunId ?? ''}</code>
              {receiptTimestamp ? <span>{formatTimestamp(receiptTimestamp)}</span> : null}
              {runLabelStatus && !editingRunLabels ? <span className="run-label-status" role="status">{runLabelStatus}</span> : null}
            </div>
          </div>
          <div className="runtime-summary">
            {selectedRun ? (
              <button className="secondary-button" type="button" onClick={openRunLabelEditor}>
                {editingRunLabels ? 'Editing name' : 'Edit name & caption'}
              </button>
            ) : null}
            <button className="secondary-button" type="button" onClick={() => setViewMode('workbench')}>Open full workbench</button>
          </div>
        </header>
        {selectedRun && editingRunLabels ? (
          <form className="run-label-editor" onSubmit={(e) => void saveRunLabels(e)}>
            <div className="run-label-editor-fields">
              <label>
                <span>Run name</span>
                <input
                  type="text"
                  value={editRunTitle}
                  onChange={(e) => setEditRunTitle(e.target.value)}
                  maxLength={200}
                  placeholder={runToolMeta?.label ?? selectedRun.tool_id ?? 'Optional run name'}
                />
              </label>
              <label>
                <span>Caption / notes</span>
                <input
                  type="text"
                  value={editRunNotes}
                  onChange={(e) => setEditRunNotes(e.target.value)}
                  maxLength={4000}
                  placeholder="Optional caption or description of what this analysis shows"
                />
              </label>
            </div>
            <div className="run-label-editor-actions">
              <button type="submit" disabled={savingRunLabels}>{savingRunLabels ? 'Saving…' : 'Save'}</button>
              <button type="button" className="secondary-button" onClick={() => setEditingRunLabels(false)} disabled={savingRunLabels}>Cancel</button>
              {runLabelStatus ? <span className="run-label-status" role="status">{runLabelStatus}</span> : null}
            </div>
          </form>
        ) : null}

        {durable.runError && !durable.executionFailure ? <p className="alert" role="alert">Saved run unavailable: {durable.runError}</p> : null}
        {platformError ? <p className="alert">Platform unavailable: {platformError}</p> : null}

        {!selectedRun && !durable.runError && !durable.executionFailure ? (
          <div className="result-empty" role="status">
            <div><h4>Loading saved run…</h4><p>Fetching server-saved results and visualization from BioModStack Stats Toolkit.</p></div>
          </div>
        ) : null}

        {visualization && visualizableRun ? (
          <>
            <ScientificVisualization
              model={visualization}
              savedFigureSettings={selectedRun?.figure_settings as Record<string, Partial<FigureInspectorState>> | undefined}
              onSavePanelSettings={selectedRun ? savePanelFigureSettings : undefined}
            />
            <div className="secondary-export">
              <div><strong>Local visualization export</strong><span>Secondary convenience export generated from the selected saved run; use Saved artifacts below as the durable source.</span></div>
              <button className="secondary-button" type="button" onClick={() => downloadCsv(
                `${visualizableRun.tool_id}-visualization.csv`,
                buildAnalysisCsv(visualizableRun.tool_id, visualizationRequest, visualizableRun.result),
              )}>Local visualization CSV (secondary)</button>
            </div>
            <details className="schema-panel run-preview-receipt-details" open={receiptFailure}>
              <summary>Saved run receipt, provenance &amp; artifacts ({durable.runArtifacts.length})</summary>
              <div className="run-preview-receipt-body">
                {runReceiptSection}
                <details className="schema-panel"><summary>Raw saved run response</summary><pre>{formatJson(selectedRun)}</pre></details>
              </div>
            </details>
          </>
        ) : selectedRun ? (
          <>
            {runReceiptSection}
            <details className="schema-panel"><summary>Raw saved run response</summary><pre>{formatJson(selectedRun)}</pre></details>
          </>
        ) : null}
      </main>
    )
  }

  return (
    <main className="shell compact">
      <header className="hero">
        <div>
          <h1>BioModStack Stats Toolkit</h1>
          <p className="subtitle">
            Guided statistical analysis for real measurements, with durable workspace history and exact server-saved receipts.
          </p>
        </div>
        <div className="runtime-summary">
          <span className={`status-pill ${isReady ? 'ok' : 'waiting'}`}>{isReady ? 'Ready' : loading ? 'Checking' : 'Not ready'}</span>
          <button className="secondary-button" type="button" onClick={() => void refresh()} disabled={loading}>{loading ? 'Checking…' : 'Refresh'}</button>
        </div>
      </header>

      {durable.runError && !durable.executionFailure ? <p className="alert" role="alert">Saved run unavailable: {durable.runError}</p> : null}
      {platformError ? <p className="alert">Platform unavailable: {platformError}</p> : null}

      <section className="durable-strip" aria-labelledby="workspace-heading">
        <div className="durable-panel workspace-selector">
          <p className="eyebrow">Durable project scope</p>
          <h2 id="workspace-heading">Active workspace</h2>
          <label htmlFor="workspace-select">Server workspace</label>
          <select
            id="workspace-select"
            value={durable.activeWorkspaceId ?? ''}
            onChange={(event) => { void durableController.selectWorkspace(event.target.value) }}
            disabled={durable.workspaces.status === 'loading' || durable.workspaces.items.length === 0}
          >
            {durable.workspaces.items.length === 0 ? <option value="">No workspaces available</option> : null}
            {durable.workspaces.items.map((workspace) => (
              <option key={workspace.workspace_id} value={workspace.workspace_id}>
                {workspace.name}{workspace.workspace_id === 'ws_default' ? ' (default)' : ''}
              </option>
            ))}
          </select>
          {durable.activeWorkspace ? (
            <p className="scope-summary">
              <strong>{durable.activeWorkspace.name}</strong>
              <span>{durable.activeWorkspace.workspace_id === 'ws_default' ? 'Default workspace' : durable.activeWorkspace.workspace_id}</span>
              {durable.activeWorkspace.description ? <small>{durable.activeWorkspace.description}</small> : null}
            </p>
          ) : <p className="empty-inline">No active workspace. Create one to enable durable runs.</p>}
          {durable.workspaces.error ? <p className="inline-error" role="alert">{durable.workspaces.error}</p> : null}
        </div>

        <form className="durable-panel compact-form" onSubmit={(event) => { void createWorkspace(event) }}>
          <p className="eyebrow">Project management</p>
          <h2>Create workspace</h2>
          <label htmlFor="workspace-name">Workspace name</label>
          <input id="workspace-name" value={workspaceName} onChange={(event) => setWorkspaceName(event.target.value)} maxLength={200} required />
          <label htmlFor="workspace-description">Description <span>(optional)</span></label>
          <textarea id="workspace-description" value={workspaceDescription} onChange={(event) => setWorkspaceDescription(event.target.value)} maxLength={2000} rows={2} />
          <button type="submit" disabled={durable.workspaceActionStatus === 'loading'}>
            {durable.workspaceActionStatus === 'loading' ? 'Creating…' : 'Create workspace'}
          </button>
          {durable.workspaceActionError ? <p className="inline-error" role="alert">{durable.workspaceActionError}</p> : null}
        </form>

        <form className="durable-panel compact-form" onSubmit={(event) => { void importDataset(event) }}>
          <p className="eyebrow">Workspace data</p>
          <h2>Import dataset</h2>
          <label htmlFor="dataset-name">Dataset name</label>
          <input id="dataset-name" value={datasetName} onChange={(event) => setDatasetName(event.target.value)} maxLength={200} required />
          <label htmlFor="dataset-file">Parquet, CSV, TSV, JSONL, or XLSX file</label>
          <input
            id="dataset-file"
            type="file"
            accept=".parquet,.csv,.tsv,.jsonl,.xlsx,application/vnd.apache.parquet,text/csv,text/tab-separated-values,application/x-ndjson,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            onChange={(event) => setDatasetFile(event.target.files?.[0] ?? null)}
            required
          />
          <button type="submit" disabled={!durable.activeWorkspaceId || !datasetFile || durable.datasetActionStatus === 'loading'}>
            {durable.datasetActionStatus === 'loading' ? 'Importing…' : 'Import dataset'}
          </button>
          {durable.datasetError ? <p className="inline-error" role="alert">{durable.datasetError}</p> : null}
        </form>
      </section>

      <section className="dataset-workbench durable-panel" aria-labelledby="datasets-heading">
        <div className="section-heading-row">
          <div>
            <p className="eyebrow">Server versions</p>
            <h2 id="datasets-heading">Dataset library</h2>
            <p>Select an imported dataset to bind its columns to analysis variables for server-side execution, or choose Direct guided inputs for inline entry.</p>
          </div>
          <button className="secondary-button" type="button" onClick={() => void durableController.refreshDatasets()} disabled={!durable.activeWorkspaceId || durable.datasets.status === 'loading'}>
            {durable.datasets.status === 'loading' ? 'Loading…' : 'Refresh datasets'}
          </button>
        </div>
        <div className="dataset-layout">
          <div className="dataset-list" role="list" aria-label="Datasets in active workspace">
            <button
              type="button"
              className={!durable.selectedDatasetVersionId ? 'active' : ''}
              aria-pressed={!durable.selectedDatasetVersionId}
              onClick={() => void durableController.selectDataset(null)}
            >
              <strong>Direct guided inputs</strong><span>No dataset binding</span>
            </button>
            {durable.datasets.items.map((dataset) => (
              <button
                type="button"
                role="listitem"
                className={durable.selectedDatasetVersionId === dataset.dataset_version_id ? 'active' : ''}
                aria-pressed={durable.selectedDatasetVersionId === dataset.dataset_version_id}
                key={dataset.dataset_version_id}
                onClick={() => void durableController.selectDataset(dataset.dataset_version_id)}
              >
                <strong>{dataset.name}</strong>
                <span>{dataset.shape.rows} rows × {dataset.shape.columns} columns</span>
                <small>{dataset.dataset_version_id}</small>
              </button>
            ))}
            {durable.datasets.status === 'ready' && durable.datasets.items.length === 0 ? <p className="empty-inline">No datasets have been imported into this workspace.</p> : null}
          </div>
          <div className="dataset-detail">
            {durable.datasetDetailStatus === 'loading' ? <p className="empty-inline">Loading dataset detail and preview…</p> : null}
            {durable.datasetDetail ? (
              <>
                <div className="dataset-metadata">
                  <div><span>Name</span><strong>{durable.datasetDetail.name}</strong></div>
                  <div><span>Version ID</span><code>{durable.datasetDetail.dataset_version_id}</code></div>
                  <div><span>Shape</span><strong>{durable.datasetDetail.shape.rows} × {durable.datasetDetail.shape.columns}</strong></div>
                  <div><span>Imported</span><strong>{formatTimestamp(durable.datasetDetail.created_at)}</strong></div>
                </div>
                <details className="column-detail">
                  <summary>Column detail ({durable.datasetDetail.columns.length})</summary>
                  <ul>{durable.datasetDetail.columns.map((column) => <li key={column.column_id}><code>{column.column_id}</code><span>{column.display_name}</span></li>)}</ul>
                </details>
              </>
            ) : !durable.selectedDatasetVersionId ? <p className="empty-inline">Direct guided inputs are active. Select an imported dataset above to bind columns directly to analysis variables.</p> : null}
            {durable.datasetDetail ? (
              <DatasetEdaExplorer
                key={durable.datasetDetail.dataset_version_id}
                dataset={durable.datasetDetail}
                preview={durable.datasetPreview}
                profile={durable.datasetProfile}
                previewStatus={durable.datasetPreviewStatus}
                profileStatus={durable.datasetProfileStatus}
                profileError={durable.datasetProfileError}
                previewQuery={durable.datasetPreviewQuery}
                transformStatus={durable.datasetTransformStatus}
                transformError={durable.datasetTransformError}
                onLoadPreview={(options) => durableController.loadDatasetPreview(options)}
                onTransform={(spec) => durableController.transformSelectedDataset(spec)}
              />
            ) : null}
          </div>
        </div>
      </section>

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
                return <button className={`tool-option ${selectedToolId === tool.id ? 'active' : ''}`} key={tool.id} type="button" aria-pressed={selectedToolId === tool.id} onClick={() => setSelectedToolId(tool.id)}>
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

              {toolError && !durable.executionFailure ? <p className="alert" role="alert">Analysis unavailable: {toolError}</p> : null}
              {durable.executionFailure && !selectedRun ? (
                <section className="run-receipt failure" aria-live="polite">
                  <div className="receipt-heading"><div><p className="eyebrow">Durable execution</p><h4>Saved run receipt</h4></div><span className="status-pill failed">{durable.executionFailure.status ?? 'failed'}</span></div>
                  <p className="alert" role="alert">{durable.executionFailure.message}</p>
                  <dl className="receipt-grid"><div><dt>Run ID</dt><dd><code>{durable.executionFailure.runId ?? 'not assigned'}</code></dd></div><div><dt>Status</dt><dd>{durable.executionFailure.status ?? 'request failed'}</dd></div></dl>
                </section>
              ) : null}

              {selectedRun ? (
                <div className="run-label-banner">
                  {editingRunLabels ? (
                    <form className="run-label-editor" onSubmit={(e) => void saveRunLabels(e)}>
                      <div className="run-label-editor-fields">
                        <label>
                          <span>Run name</span>
                          <input
                            type="text"
                            value={editRunTitle}
                            onChange={(e) => setEditRunTitle(e.target.value)}
                            maxLength={200}
                            placeholder={selectedRun.tool_id ? (TOOL_PRESENTATION[selectedRun.tool_id]?.label ?? selectedRun.tool_id) : 'Optional run name'}
                          />
                        </label>
                        <label>
                          <span>Caption / notes</span>
                          <input
                            type="text"
                            value={editRunNotes}
                            onChange={(e) => setEditRunNotes(e.target.value)}
                            maxLength={4000}
                            placeholder="Optional caption or notes for this run"
                          />
                        </label>
                      </div>
                      <div className="run-label-editor-actions">
                        <button type="submit" disabled={savingRunLabels}>{savingRunLabels ? 'Saving…' : 'Save'}</button>
                        <button type="button" className="secondary-button" onClick={() => setEditingRunLabels(false)} disabled={savingRunLabels}>Cancel</button>
                        {runLabelStatus ? <span className="run-label-status" role="status">{runLabelStatus}</span> : null}
                      </div>
                    </form>
                  ) : (
                    <div className="run-label-summary">
                      <div>
                        <strong>{selectedRun.title || (selectedRun.tool_id ? (TOOL_PRESENTATION[selectedRun.tool_id]?.label ?? selectedRun.tool_id) : selectedRun.run_id)}</strong>
                        {selectedRun.notes ? <p className="run-notes-display">{selectedRun.notes}</p> : null}
                      </div>
                      <div className="run-label-summary-actions">
                        {runLabelStatus ? <span className="run-label-status" role="status">{runLabelStatus}</span> : null}
                        <button type="button" className="secondary-button" onClick={openRunLabelEditor}>Edit name &amp; caption</button>
                      </div>
                    </div>
                  )}
                </div>
              ) : null}

              {runReceiptSection}

              {visualization && visualizableRun ? (
                <>
                  <ScientificVisualization
              model={visualization}
              savedFigureSettings={selectedRun?.figure_settings as Record<string, Partial<FigureInspectorState>> | undefined}
              onSavePanelSettings={selectedRun ? savePanelFigureSettings : undefined}
            />
                  <div className="secondary-export">
                    <div><strong>Local visualization export</strong><span>Secondary convenience export generated from the selected saved run; use Saved artifacts above as the durable source.</span></div>
                    <button className="secondary-button" type="button" onClick={() => downloadCsv(
                      `${visualizableRun.tool_id}-visualization.csv`,
                      buildAnalysisCsv(visualizableRun.tool_id, visualizationRequest, visualizableRun.result),
                    )}>Local visualization CSV (secondary)</button>
                  </div>
                </>
              ) : (
                <div className="result-empty">
                  <div className="empty-illustration"><span /><span /><span /></div>
                  <div><h4>{executing ? 'Saving durable analysis…' : 'No analysis has been run'}</h4><p>{executing ? 'The server is validating, executing, and saving a durable run receipt.' : 'Enter real measurements to generate diagnostics. No sample results are shown automatically.'}</p></div>
                </div>
              )}

              <section id="guided-setup" className="guided-setup-section" aria-label="Configure analysis with your data">
                <div className="custom-data-heading">
                  <p className="eyebrow">Your data</p>
                  <h4>{isDatasetBindingActive ? 'Bind dataset columns and analysis settings' : 'Enter measurements and analysis settings'}</h4>
                  <p>
                    {isDatasetBindingActive
                      ? 'Map columns from the selected dataset version to this tool and configure parameters. Results appear only after you explicitly run this request.'
                      : 'Paste measurements directly or import CSV/TSV data. Results appear only after you explicitly run this request.'}
                  </p>
                </div>
                {isDatasetBindingActive && durable.datasetDetail ? (
                  <DatasetBindingForm
                    key={`bind-${toolDetail.tool.id}-${durable.datasetDetail.dataset_version_id}`}
                    toolId={toolDetail.tool.id}
                    schema={toolDetail.request_schema}
                    exampleRequest={toolDetail.example_request}
                    dataset={durable.datasetDetail}
                    bindings={datasetBindings}
                    parameters={datasetParameters}
                    onBindingsChange={setDatasetBindings}
                    onParametersChange={setDatasetParameters}
                    onValidationError={setToolError}
                    onSwitchToDirect={() => { void durableController.selectDataset(null) }}
                  />
                ) : (
                  <GuidedToolForm
                    key={`${toolDetail.tool.id}-${formRevision}`}
                    toolId={toolDetail.tool.id}
                    schema={toolDetail.request_schema}
                    request={toolRequest}
                    onRequestChange={updateRequest}
                    onValidationError={setToolError}
                  />
                )}

                <div className="run-create-labels">
                  <label>
                    <span>Run name (optional)</span>
                    <input
                      type="text"
                      value={newRunTitle}
                      onChange={(e) => setNewRunTitle(e.target.value)}
                      maxLength={200}
                      placeholder="e.g. Condition A vs Condition B"
                    />
                  </label>
                  <label>
                    <span>Caption / notes (optional)</span>
                    <input
                      type="text"
                      value={newRunNotes}
                      onChange={(e) => setNewRunNotes(e.target.value)}
                      maxLength={4000}
                      placeholder="Optional note explaining what this run compares"
                    />
                  </label>
                </div>

                <div className="run-bar">
                  <button
                    type="button"
                    onClick={() => void runSelectedTool()}
                    disabled={
                      executing
                      || loadingTool
                      || !isReady
                      || !durable.activeWorkspaceId
                      || Boolean(toolError)
                      || Boolean(datasetBindingBlocker)
                    }
                  >
                    {executing ? 'Saving durable analysis…' : 'Run analysis'}
                  </button>
                  <span>
                    {!isReady || !durable.activeWorkspaceId
                      ? 'Runtime and an Active workspace are required.'
                      : isDatasetBindingActive && durable.datasetDetail
                        ? (datasetBindingBlocker
                            ?? `Creates a dataset-backed server run in ${durable.activeWorkspace?.name ?? 'the Active workspace'} using ${durable.datasetDetail.name} (${durable.datasetDetail.dataset_version_id}).`)
                        : `Creates a saved server run in ${durable.activeWorkspace?.name ?? 'the Active workspace'} from the direct guided inputs shown.`}
                  </span>
                </div>
              </section>

              <details className="advanced-panel">
                <summary>Advanced JSON request</summary>
                <div className="advanced-content">
                  {isDatasetBindingActive && durable.datasetDetail ? (
                    <>
                      <p>Canonical dataset-bound run payload that will be submitted to the server.</p>
                      <pre>{formatJson({
                        schema_version: '1.0',
                        workspace_id: durable.activeWorkspaceId,
                        tool_id: toolDetail.tool.id,
                        dataset_version_id: durable.datasetDetail.dataset_version_id,
                        variables: datasetBindings,
                        parameters: datasetParameters,
                      })}</pre>
                    </>
                  ) : (
                    <>
                      <p>Edit the exact machine-readable inputs only when the guided controls are insufficient.</p>
                      <textarea id="advanced-input" aria-label="Advanced JSON request" spellCheck={false} value={advancedInput} onChange={(event) => setAdvancedInput(event.target.value)} />
                      <div className="action-row"><button className="secondary-button" type="button" onClick={applyAdvancedJson}>Apply JSON to guided setup</button></div>
                    </>
                  )}
                </div>
              </details>

              {selectedRun ? <details className="schema-panel"><summary>Raw saved run response</summary><pre>{formatJson(selectedRun)}</pre></details> : null}
              <details className="schema-panel"><summary>Machine-readable request schema</summary><pre>{formatJson(toolDetail.request_schema)}</pre></details>
            </>
          ) : !loadingTool ? <p className="empty">Select an analysis to begin.</p> : null}
        </div>
      </section>

      <section className="history-panel durable-panel" aria-labelledby="history-heading">
        <div className="section-heading-row">
          <div><p className="eyebrow">Durable records</p><h2 id="history-heading">Run history</h2><p>Reload a server-saved result or create a new run from its saved request.</p></div>
          <button className="secondary-button" type="button" onClick={() => void durableController.refreshHistory()} disabled={!durable.activeWorkspaceId || durable.history.status === 'loading'}>Refresh history</button>
        </div>
        <div className="history-filters" aria-label="Run history filters">
          <label>Tool<select value={durable.history.filters.toolId} onChange={(event) => void durableController.setHistoryFilters({ toolId: event.target.value })}><option value="">All tools</option>{state?.catalog.tools.map((tool) => <option key={tool.id} value={tool.id}>{TOOL_PRESENTATION[tool.id]?.label ?? tool.id}</option>)}</select></label>
          <label>Status<select value={durable.history.filters.status} onChange={(event) => void durableController.setHistoryFilters({ status: event.target.value as RunStatus | '' })}><option value="">All statuses</option>{RUN_STATUSES.map((status) => <option value={status} key={status}>{status.replace('_', ' ')}</option>)}</select></label>
          <label>Created from (local time)<input type="datetime-local" step="1" value={utcToLocalDateTimeInput(durable.history.filters.createdFrom)} onChange={(event) => void durableController.setHistoryFilters({ createdFrom: localDateTimeInputToUtc(event.target.value) })} /></label>
          <label>Created to (local time)<input type="datetime-local" step="1" value={utcToLocalDateTimeInput(durable.history.filters.createdTo)} onChange={(event) => void durableController.setHistoryFilters({ createdTo: localDateTimeInputToUtc(event.target.value) })} /></label>
        </div>
        {durable.history.error ? <p className="alert" role="alert">Run history unavailable: {durable.history.error}</p> : null}
        <div className="table-scroll">
          <table className="history-table">
            <caption className="visually-hidden">Saved run history for the Active workspace</caption>
            <thead><tr><th scope="col">Run</th><th scope="col">Tool</th><th scope="col">Status</th><th scope="col">Timestamp</th><th scope="col">Action</th></tr></thead>
            <tbody>
              {durable.history.items.map((run) => (
                <tr key={run.run_id} className={selectedRun?.run_id === run.run_id ? 'selected' : ''}>
                  <td>{run.title ? <strong>{run.title}</strong> : null}<code>{run.run_id}</code>{run.notes ? <small className="history-note">{run.notes.length > 90 ? `${run.notes.slice(0, 90)}…` : run.notes}</small> : null}</td><td>{TOOL_PRESENTATION[run.tool_id]?.label ?? run.tool_id}<small>v{run.tool_version}</small></td><td><span className={`history-status ${FAILURE_STATUSES.has(run.status) ? 'failed' : run.status === 'completed' ? 'complete' : ''}`}>{run.status}</span></td><td>{formatTimestamp(run.completed_at ?? run.failed_at ?? run.created_at)}</td><td><button className="secondary-button" type="button" onClick={() => void selectSavedRun(run.run_id)}>Open saved run</button></td>
                </tr>
              ))}
              {durable.history.status === 'ready' && durable.history.items.length === 0 ? <tr><td colSpan={5} className="empty-table">No saved runs match these filters.</td></tr> : null}
            </tbody>
          </table>
        </div>
        <div className="pagination">
          <button className="secondary-button" type="button" onClick={() => void durableController.previousHistoryPage()} disabled={durable.history.filters.offset === 0 || durable.history.status === 'loading'}>Previous</button>
          <span>Page {Math.floor(durable.history.filters.offset / durable.history.filters.limit) + 1}</span>
          <button className="secondary-button" type="button" onClick={() => void durableController.nextHistoryPage()} disabled={!durable.history.hasNext || durable.history.status === 'loading'}>Next</button>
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
