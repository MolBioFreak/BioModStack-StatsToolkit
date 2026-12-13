import {
  ApiError,
  type ArtifactMetadata,
  type CreateRunRequest,
  type Dataset,
  type DatasetPreview,
  type DatasetProfile,
  type DatasetTransformSpec,
  type DurableApi,
  type JsonObject,
  type RunArtifacts,
  type RunDetail,
  type RunMetadataPatch,
  type RunFilters,
  type RunStatus,
  type RunSummary,
  type Workspace,
} from './durableApi.js'

export type LoadStatus = 'idle' | 'loading' | 'ready' | 'error'
export type LoadCollection<T> = { status: LoadStatus; items: T[]; error: string | null }
export type DatasetPreviewQuery = {
  offset: number
  limit: number
  sortColumnId: string | null
  descending: boolean
}
export type HistoryFilters = {
  workspaceId: string | undefined
  toolId: string
  status: RunStatus | ''
  createdFrom: string
  createdTo: string
  offset: number
  limit: number
}
export type DurableWorkbenchState = {
  workspaces: LoadCollection<Workspace>
  activeWorkspaceId: string | null
  activeWorkspace: Workspace | null
  workspaceActionStatus: LoadStatus
  workspaceActionError: string | null
  datasets: LoadCollection<Dataset>
  selectedDatasetVersionId: string | null
  datasetDetail: Dataset | null
  datasetPreview: DatasetPreview | null
  datasetProfile: DatasetProfile | null
  datasetProfileStatus: LoadStatus
  datasetProfileError: string | null
  datasetPreviewQuery: DatasetPreviewQuery
  datasetPreviewStatus: LoadStatus
  datasetDetailStatus: LoadStatus
  datasetActionStatus: LoadStatus
  datasetTransformStatus: LoadStatus
  datasetTransformError: string | null
  datasetError: string | null
  history: LoadCollection<RunSummary> & { filters: HistoryFilters; hasNext: boolean }
  selectedRun: RunDetail | null
  runArtifacts: ArtifactMetadata[]
  runStatus: LoadStatus
  runError: string | null
  executionFailure: { runId: string | null; status: RunStatus | null; message: string } | null
  rerunStatus: LoadStatus
}

type ApiPort = Pick<DurableApi,
  | 'listWorkspaces'
  | 'getWorkspace'
  | 'createWorkspace'
  | 'listDatasets'
  | 'importDataset'
  | 'getDataset'
  | 'getDatasetPreview'
  | 'createRun'
  | 'listRuns'
  | 'getRun'
  | 'rerunRun'
  | 'listRunArtifacts'
  | 'artifactUrl'
> & Partial<Pick<DurableApi, 'getDatasetProfile' | 'transformDataset' | 'updateRunMetadata'>>
type Listener = (state: DurableWorkbenchState) => void

class RequestLane {
  private generation = 0
  private controller: AbortController | null = null

  begin(): { signal: AbortSignal; isCurrent: () => boolean } {
    this.controller?.abort()
    const controller = new AbortController()
    this.controller = controller
    const generation = ++this.generation
    return {
      signal: controller.signal,
      isCurrent: () => generation === this.generation && !controller.signal.aborted,
    }
  }

  invalidate(): void {
    this.controller?.abort()
    this.controller = null
    this.generation += 1
  }
}

function emptyCollection<T>(): LoadCollection<T> {
  return { status: 'idle', items: [], error: null }
}

function errorMessage(error: unknown): string {
  if (error instanceof Error && error.message.trim()) return error.message.slice(0, 1000)
  return 'The server request could not be completed.'
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}

export class DurableWorkbenchController {
  private readonly api: ApiPort
  private readonly listeners = new Set<Listener>()
  private readonly workspacesLane = new RequestLane()
  private readonly datasetsLane = new RequestLane()
  private readonly datasetImportLane = new RequestLane()
  private readonly datasetDetailLane = new RequestLane()
  private readonly datasetPreviewLane = new RequestLane()
  private readonly datasetTransformLane = new RequestLane()
  private readonly historyLane = new RequestLane()
  private readonly runLane = new RequestLane()
  private readonly executionLane = new RequestLane()
  private state: DurableWorkbenchState

  constructor(api: ApiPort, options: { historyPageSize?: number } = {}) {
    const historyPageSize = options.historyPageSize ?? 10
    if (!Number.isInteger(historyPageSize) || historyPageSize < 1 || historyPageSize > 100) {
      throw new Error('historyPageSize must be between 1 and 100')
    }
    this.api = api
    this.state = {
      workspaces: emptyCollection(),
      activeWorkspaceId: null,
      activeWorkspace: null,
      workspaceActionStatus: 'idle',
      workspaceActionError: null,
      datasets: emptyCollection(),
      selectedDatasetVersionId: null,
      datasetDetail: null,
      datasetPreview: null,
      datasetProfile: null,
      datasetProfileStatus: 'idle',
      datasetProfileError: null,
      datasetPreviewQuery: { offset: 0, limit: 100, sortColumnId: null, descending: false },
      datasetPreviewStatus: 'idle',
      datasetDetailStatus: 'idle',
      datasetActionStatus: 'idle',
      datasetTransformStatus: 'idle',
      datasetTransformError: null,
      datasetError: null,
      history: {
        ...emptyCollection<RunSummary>(),
        filters: {
          workspaceId: undefined,
          toolId: '',
          status: '',
          createdFrom: '',
          createdTo: '',
          offset: 0,
          limit: historyPageSize,
        },
        hasNext: false,
      },
      selectedRun: null,
      runArtifacts: [],
      runStatus: 'idle',
      runError: null,
      executionFailure: null,
      rerunStatus: 'idle',
    }
  }

  get snapshot(): DurableWorkbenchState {
    return this.state
  }

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener)
    listener(this.state)
    return () => this.listeners.delete(listener)
  }

  dispose(): void {
    this.workspacesLane.invalidate()
    this.datasetsLane.invalidate()
    this.datasetImportLane.invalidate()
    this.datasetDetailLane.invalidate()
    this.datasetPreviewLane.invalidate()
    this.datasetTransformLane.invalidate()
    this.historyLane.invalidate()
    this.runLane.invalidate()
    this.executionLane.invalidate()
    this.listeners.clear()
  }

  private publish(next: DurableWorkbenchState): void {
    this.state = next
    for (const listener of this.listeners) listener(next)
  }

  private update(patch: Partial<DurableWorkbenchState>): void {
    this.publish({ ...this.state, ...patch })
  }

  async initialize(linkedRunId?: string | null): Promise<void> {
    await this.refreshWorkspaces(undefined, linkedRunId)
  }

  async refreshWorkspaces(preferredWorkspaceId?: string, linkedRunId?: string | null): Promise<void> {
    const request = this.workspacesLane.begin()
    this.update({
      workspaces: { ...this.state.workspaces, status: 'loading', error: null },
      workspaceActionError: null,
    })
    try {
      const { workspaces } = await this.api.listWorkspaces({ signal: request.signal })
      if (!request.isCurrent()) return
      let linked: Awaited<ReturnType<typeof this.fetchRun>> | undefined
      let linkError: string | null = null
      if (linkedRunId) {
        try {
          const result = await this.fetchRun(linkedRunId, request.signal)
          const workspaceId = result[0].workspace_id
          if (!workspaces.some(item => item.workspace_id === workspaceId)) {
            workspaces.push(await this.api.getWorkspace(workspaceId, request.signal))
          }
          linked = result
        } catch (error) {
          linkError = errorMessage(error)
        }
        if (!request.isCurrent()) return
      }
      this.update({ workspaces: { status: 'ready', items: workspaces, error: null } })
      const current = linked?.[0].workspace_id ?? preferredWorkspaceId ?? this.state.activeWorkspaceId
      const selected = (current && workspaces.find((item) => item.workspace_id === current))
        ?? workspaces.find((item) => item.workspace_id === 'ws_default')
        ?? workspaces.find((item) => item.status === 'active')
        ?? workspaces[0]
        ?? null
      if (!selected) {
        this.clearWorkspaceScope()
        if (linkError) this.update({ runError: linkError, runStatus: 'error' })
        return
      }
      let refresh
      if (selected.workspace_id !== this.state.activeWorkspaceId) {
        refresh = this.activateWorkspace(selected)
      } else {
        this.update({ activeWorkspace: selected })
        refresh = Promise.all([this.refreshDatasets(), this.refreshHistory()])
      }
      if (linked) this.update({ selectedRun: linked[0], runArtifacts: linked[1].artifacts, runStatus: 'ready' })
      else if (linkError) this.update({ runError: linkError, runStatus: 'error' })
      await refresh
    } catch (error) {
      if (!request.isCurrent() || isAbort(error)) return
      const message = errorMessage(error)
      this.update({
        workspaces: { status: 'error', items: [], error: message },
        activeWorkspaceId: null,
        activeWorkspace: null,
      })
      this.clearWorkspaceScope()
    }
  }

  private clearWorkspaceScope(): void {
    this.datasetsLane.invalidate()
    this.datasetImportLane.invalidate()
    this.datasetDetailLane.invalidate()
    this.datasetPreviewLane.invalidate()
    this.datasetTransformLane.invalidate()
    this.historyLane.invalidate()
    this.runLane.invalidate()
    this.executionLane.invalidate()
    this.update({
      activeWorkspaceId: null,
      activeWorkspace: null,
      datasets: { status: 'ready', items: [], error: null },
      selectedDatasetVersionId: null,
      datasetDetail: null,
      datasetPreview: null,
      datasetProfile: null,
      datasetProfileStatus: 'idle',
      datasetProfileError: null,
      datasetPreviewQuery: { offset: 0, limit: 100, sortColumnId: null, descending: false },
      datasetPreviewStatus: 'idle',
      datasetDetailStatus: 'idle',
      datasetActionStatus: 'idle',
      datasetTransformStatus: 'idle',
      datasetTransformError: null,
      datasetError: null,
      history: {
        ...this.state.history,
        status: 'ready',
        items: [],
        error: null,
        filters: { ...this.state.history.filters, workspaceId: undefined, offset: 0 },
        hasNext: false,
      },
      selectedRun: null,
      runArtifacts: [],
      runStatus: 'idle',
      runError: null,
      executionFailure: null,
    })
  }

  private async activateWorkspace(workspace: Workspace): Promise<void> {
    this.datasetsLane.invalidate()
    this.datasetImportLane.invalidate()
    this.datasetDetailLane.invalidate()
    this.datasetPreviewLane.invalidate()
    this.datasetTransformLane.invalidate()
    this.historyLane.invalidate()
    this.runLane.invalidate()
    this.executionLane.invalidate()
    this.update({
      activeWorkspaceId: workspace.workspace_id,
      activeWorkspace: workspace,
      datasets: emptyCollection(),
      selectedDatasetVersionId: null,
      datasetDetail: null,
      datasetPreview: null,
      datasetProfile: null,
      datasetProfileStatus: 'idle',
      datasetProfileError: null,
      datasetPreviewQuery: { offset: 0, limit: 100, sortColumnId: null, descending: false },
      datasetPreviewStatus: 'idle',
      datasetDetailStatus: 'idle',
      datasetActionStatus: 'idle',
      datasetTransformStatus: 'idle',
      datasetTransformError: null,
      datasetError: null,
      history: {
        ...emptyCollection<RunSummary>(),
        filters: {
          ...this.state.history.filters,
          workspaceId: workspace.workspace_id,
          offset: 0,
        },
        hasNext: false,
      },
      selectedRun: null,
      runArtifacts: [],
      runStatus: 'idle',
      runError: null,
      executionFailure: null,
    })
    await Promise.all([this.refreshDatasets(), this.refreshHistory()])
  }

  async selectWorkspace(workspaceId: string): Promise<void> {
    const workspace = this.state.workspaces.items.find((item) => item.workspace_id === workspaceId)
    if (!workspace) throw new Error('Select a workspace returned by the server.')
    if (workspace.workspace_id === this.state.activeWorkspaceId) return
    await this.activateWorkspace(workspace)
  }

  async createWorkspace(name: string, description = ''): Promise<void> {
    this.update({ workspaceActionStatus: 'loading', workspaceActionError: null })
    try {
      const created = await this.api.createWorkspace({ name, description })
      this.update({ workspaceActionStatus: 'ready' })
      await this.refreshWorkspaces(created.workspace_id)
    } catch (error) {
      this.update({ workspaceActionStatus: 'error', workspaceActionError: errorMessage(error) })
      throw error
    }
  }

  async refreshDatasets(): Promise<void> {
    const workspaceId = this.state.activeWorkspaceId
    if (!workspaceId) return
    const request = this.datasetsLane.begin()
    this.update({ datasets: { ...this.state.datasets, status: 'loading', error: null } })
    try {
      const response = await this.api.listDatasets(workspaceId, { signal: request.signal })
      if (!request.isCurrent() || this.state.activeWorkspaceId !== workspaceId) return
      this.update({ datasets: { status: 'ready', items: response.datasets, error: null } })
    } catch (error) {
      if (!request.isCurrent() || isAbort(error)) return
      const message = errorMessage(error)
      this.update({ datasets: { status: 'error', items: [], error: message }, datasetError: message })
    }
  }

  async selectDataset(datasetVersionId: string | null): Promise<void> {
    this.datasetPreviewLane.invalidate()
    if (datasetVersionId === null) {
      this.datasetDetailLane.invalidate()
      this.update({
        selectedDatasetVersionId: null,
        datasetDetail: null,
        datasetPreview: null,
        datasetProfile: null,
        datasetProfileStatus: 'idle',
        datasetProfileError: null,
        datasetPreviewQuery: { offset: 0, limit: 100, sortColumnId: null, descending: false },
        datasetPreviewStatus: 'idle',
        datasetDetailStatus: 'idle',
        datasetTransformStatus: 'idle',
        datasetTransformError: null,
        datasetError: null,
      })
      return
    }
    const listed = this.state.datasets.items.find((item) => item.dataset_version_id === datasetVersionId)
    if (!listed) throw new Error('Select a dataset returned for the active workspace.')
    const request = this.datasetDetailLane.begin()
    const initialPreviewQuery: DatasetPreviewQuery = {
      offset: 0,
      limit: 100,
      sortColumnId: null,
      descending: false,
    }
    const hasProfileApi = typeof this.api.getDatasetProfile === 'function'
    this.update({
      selectedDatasetVersionId: datasetVersionId,
      datasetDetail: null,
      datasetPreview: null,
      datasetProfile: null,
      datasetProfileStatus: hasProfileApi ? 'loading' : 'idle',
      datasetProfileError: null,
      datasetPreviewQuery: initialPreviewQuery,
      datasetPreviewStatus: 'loading',
      datasetDetailStatus: 'loading',
      datasetTransformStatus: 'idle',
      datasetTransformError: null,
      datasetError: null,
    })
    try {
      const profilePromise = hasProfileApi && this.api.getDatasetProfile
        ? this.api.getDatasetProfile(datasetVersionId, request.signal).then(
            (profile) => ({ ok: true as const, profile }),
            (error: unknown) => ({ ok: false as const, error }),
          )
        : Promise.resolve(null)
      const [detail, preview, profileOutcome] = await Promise.all([
        this.api.getDataset(datasetVersionId, request.signal),
        this.api.getDatasetPreview(datasetVersionId, {
          offset: initialPreviewQuery.offset,
          limit: initialPreviewQuery.limit,
          signal: request.signal,
        }),
        profilePromise,
      ])
      if (!request.isCurrent() || this.state.selectedDatasetVersionId !== datasetVersionId) return
      let datasetProfile: DatasetProfile | null = null
      let datasetProfileStatus: LoadStatus = 'idle'
      let datasetProfileError: string | null = null
      if (profileOutcome !== null) {
        if (profileOutcome.ok) {
          datasetProfile = profileOutcome.profile
          datasetProfileStatus = 'ready'
        } else if (!isAbort(profileOutcome.error)) {
          datasetProfileStatus = 'error'
          datasetProfileError = errorMessage(profileOutcome.error)
        }
      }
      this.update({
        datasetDetail: detail,
        datasetPreview: preview,
        datasetProfile,
        datasetProfileStatus,
        datasetProfileError,
        datasetPreviewStatus: 'ready',
        datasetDetailStatus: 'ready',
      })
    } catch (error) {
      if (!request.isCurrent() || isAbort(error)) return
      this.update({
        datasetDetailStatus: 'error',
        datasetPreviewStatus: 'error',
        datasetProfileStatus: hasProfileApi ? 'error' : 'idle',
        datasetError: errorMessage(error),
      })
    }
  }

  async loadDatasetPreview(options: {
    offset?: number
    limit?: number
    sortColumnId?: string | null
    descending?: boolean
  } = {}): Promise<DatasetPreview | null> {
    const versionId = this.state.selectedDatasetVersionId
    if (!versionId) throw new Error('Select a dataset before paging or sorting preview rows.')
    const prev = this.state.datasetPreviewQuery
    const sortChanged = (options.sortColumnId !== undefined && options.sortColumnId !== prev.sortColumnId)
      || (options.descending !== undefined && options.descending !== prev.descending)
    const nextQuery: DatasetPreviewQuery = {
      offset: options.offset !== undefined ? options.offset : (sortChanged ? 0 : prev.offset),
      limit: options.limit !== undefined ? options.limit : prev.limit,
      sortColumnId: options.sortColumnId !== undefined ? options.sortColumnId : prev.sortColumnId,
      descending: options.descending !== undefined ? options.descending : prev.descending,
    }
    const request = this.datasetPreviewLane.begin()
    this.update({
      datasetPreviewQuery: nextQuery,
      datasetPreviewStatus: 'loading',
      datasetError: null,
    })
    try {
      const preview = await this.api.getDatasetPreview(versionId, {
        offset: nextQuery.offset,
        limit: nextQuery.limit,
        sortColumnId: nextQuery.sortColumnId,
        descending: nextQuery.descending,
        signal: request.signal,
      })
      if (!request.isCurrent() || this.state.selectedDatasetVersionId !== versionId) return null
      this.update({ datasetPreview: preview, datasetPreviewStatus: 'ready' })
      return preview
    } catch (error) {
      if (!request.isCurrent() || isAbort(error)) return null
      this.update({ datasetPreviewStatus: 'error', datasetError: errorMessage(error) })
      return null
    }
  }

  async transformSelectedDataset(spec: DatasetTransformSpec): Promise<Dataset | null> {
    const workspaceId = this.state.activeWorkspaceId
    const sourceVersionId = this.state.selectedDatasetVersionId
    if (!workspaceId) throw new Error('Select an active workspace before transforming a dataset.')
    if (!sourceVersionId) throw new Error('Select a dataset before applying a transform.')
    if (typeof this.api.transformDataset !== 'function') {
      throw new Error('Dataset transform API is not available.')
    }
    const request = this.datasetTransformLane.begin()
    this.update({ datasetTransformStatus: 'loading', datasetTransformError: null, datasetError: null })
    try {
      const derived = await this.api.transformDataset(sourceVersionId, spec, request.signal)
      if (!request.isCurrent() || this.state.activeWorkspaceId !== workspaceId) return null
      await this.refreshDatasets()
      if (!request.isCurrent() || this.state.activeWorkspaceId !== workspaceId) return null
      const derivedIsSelectable = this.state.datasets.items.some(
        (item) => item.workspace_id === workspaceId
          && item.dataset_version_id === derived.dataset_version_id,
      )
      if (derivedIsSelectable) {
        await this.selectDataset(derived.dataset_version_id)
        if (!request.isCurrent() || this.state.activeWorkspaceId !== workspaceId) return null
      }
      this.update({ datasetTransformStatus: 'ready', datasetTransformError: null })
      return derived
    } catch (error) {
      if (!request.isCurrent() || this.state.activeWorkspaceId !== workspaceId || isAbort(error)) return null
      this.update({ datasetTransformStatus: 'error', datasetTransformError: errorMessage(error) })
      throw error
    }
  }

  async importDataset(name: string, file: File): Promise<void> {
    const workspaceId = this.state.activeWorkspaceId
    if (!workspaceId) throw new Error('Select an active workspace before importing a dataset.')
    const request = this.datasetImportLane.begin()
    this.update({ datasetActionStatus: 'loading', datasetError: null })
    try {
      const imported = await this.api.importDataset({ workspaceId, name, file }, request.signal)
      if (!request.isCurrent() || this.state.activeWorkspaceId !== workspaceId) return
      await this.refreshDatasets()
      if (!request.isCurrent() || this.state.activeWorkspaceId !== workspaceId) return
      const importedIsSelectable = this.state.datasets.items.some(
        (item) => item.workspace_id === workspaceId
          && item.dataset_version_id === imported.dataset_version_id,
      )
      if (importedIsSelectable) {
        await this.selectDataset(imported.dataset_version_id)
        if (!request.isCurrent() || this.state.activeWorkspaceId !== workspaceId) return
      }
      this.update({ datasetActionStatus: 'ready' })
    } catch (error) {
      if (!request.isCurrent() || this.state.activeWorkspaceId !== workspaceId || isAbort(error)) return
      this.update({ datasetActionStatus: 'error', datasetError: errorMessage(error) })
      throw error
    }
  }

  async createRun(
    toolId: string,
    inputs: JsonObject,
    metadata?: { title?: string; notes?: string },
  ): Promise<RunDetail | null> {
    const workspaceId = this.state.activeWorkspaceId
    if (!workspaceId) throw new Error('Select an active workspace before running an analysis.')
    return this.submitRun({
      workspaceId,
      toolId,
      inputs,
      ...(metadata?.title ? { title: metadata.title } : {}),
      ...(metadata?.notes ? { notes: metadata.notes } : {}),
    })
  }

  async createDatasetRun(
    toolId: string,
    datasetVersionId: string,
    variables: Record<string, string[]>,
    parameters: JsonObject = {},
    metadata?: { title?: string; notes?: string },
  ): Promise<RunDetail | null> {
    const workspaceId = this.state.activeWorkspaceId
    if (!workspaceId) throw new Error('Select an active workspace before running an analysis.')
    return this.submitRun({
      workspaceId,
      toolId,
      datasetVersionId,
      variables,
      parameters,
      ...(metadata?.title ? { title: metadata.title } : {}),
      ...(metadata?.notes ? { notes: metadata.notes } : {}),
    })
  }

  async updateRunMetadata(runId: string, patch: RunMetadataPatch): Promise<RunDetail> {
    if (!this.api.updateRunMetadata) {
      throw new Error('Run metadata update is unavailable')
    }
    const updated = await this.api.updateRunMetadata(runId, patch)
    const nextHistoryItems = this.state.history.items.map((item) =>
      item.run_id === runId
        ? {
            ...item,
            title: updated.title ?? null,
            notes: updated.notes ?? null,
            revision: updated.revision ?? item.revision,
          }
        : item,
    )
    this.update({
      selectedRun: this.state.selectedRun?.run_id === runId ? updated : this.state.selectedRun,
      history: {
        ...this.state.history,
        items: nextHistoryItems,
      },
    })
    return updated
  }

  private async submitRun(payload: CreateRunRequest): Promise<RunDetail | null> {
    const workspaceId = payload.workspaceId
    const request = this.executionLane.begin()
    this.runLane.invalidate()
    this.update({
      selectedRun: null,
      runArtifacts: [],
      runStatus: 'loading',
      runError: null,
      executionFailure: null,
    })
    try {
      const run = await this.api.createRun(payload, request.signal)
      if (!request.isCurrent() || this.state.activeWorkspaceId !== workspaceId) return null
      const artifactResponse = await this.api.listRunArtifacts(run.run_id, request.signal)
      if (!request.isCurrent() || this.state.activeWorkspaceId !== workspaceId) return null
      this.update({
        selectedRun: run,
        runArtifacts: artifactResponse.artifacts,
        runStatus: 'ready',
        runError: null,
        executionFailure: null,
      })
      await this.refreshHistory()
      return request.isCurrent() && this.state.activeWorkspaceId === workspaceId ? run : null
    } catch (error) {
      if (!request.isCurrent() || isAbort(error)) return null
      const message = errorMessage(error)
      const failure = error instanceof ApiError
        ? { runId: error.runId, status: error.runStatus, message }
        : { runId: null, status: null, message }
      if (error instanceof ApiError && error.runId) {
        await this.loadRunWithinExecution(error.runId)
        if (!request.isCurrent() || this.state.activeWorkspaceId !== workspaceId) return null
        await this.refreshHistory()
      }
      if (request.isCurrent() && this.state.activeWorkspaceId === workspaceId) {
        this.update({
          runStatus: this.state.selectedRun ? 'ready' : 'error',
          runError: message,
          executionFailure: failure,
        })
      }
      throw error
    }
  }

  async refreshHistory(): Promise<void> {
    const workspaceId = this.state.activeWorkspaceId
    if (!workspaceId) return
    const request = this.historyLane.begin()
    const filters = { ...this.state.history.filters, workspaceId }
    this.publish({
      ...this.state,
      history: { ...this.state.history, status: 'loading', error: null, filters },
    })
    try {
      const query: RunFilters = {
        workspaceId,
        toolId: filters.toolId || undefined,
        status: filters.status,
        createdFrom: filters.createdFrom || undefined,
        createdTo: filters.createdTo || undefined,
        offset: filters.offset,
        limit: filters.limit,
      }
      const response = await this.api.listRuns(query, request.signal)
      if (!request.isCurrent() || this.state.activeWorkspaceId !== workspaceId) return
      this.publish({
        ...this.state,
        history: {
          ...this.state.history,
          status: 'ready',
          items: response.runs,
          error: null,
          filters,
          hasNext: response.runs.length === filters.limit,
        },
      })
    } catch (error) {
      if (!request.isCurrent() || isAbort(error)) return
      this.publish({
        ...this.state,
        history: { ...this.state.history, status: 'error', items: [], error: errorMessage(error), hasNext: false },
      })
    }
  }

  async setHistoryFilters(patch: {
    toolId?: string
    status?: RunStatus | ''
    createdFrom?: string
    createdTo?: string
  }): Promise<void> {
    this.publish({
      ...this.state,
      history: {
        ...this.state.history,
        filters: { ...this.state.history.filters, ...patch, offset: 0 },
      },
    })
    await this.refreshHistory()
  }

  async nextHistoryPage(): Promise<void> {
    if (!this.state.history.hasNext || this.state.history.status === 'loading') return
    this.publish({
      ...this.state,
      history: {
        ...this.state.history,
        filters: {
          ...this.state.history.filters,
          offset: this.state.history.filters.offset + this.state.history.filters.limit,
        },
      },
    })
    await this.refreshHistory()
  }

  async previousHistoryPage(): Promise<void> {
    if (this.state.history.filters.offset === 0 || this.state.history.status === 'loading') return
    this.publish({
      ...this.state,
      history: {
        ...this.state.history,
        filters: {
          ...this.state.history.filters,
          offset: Math.max(0, this.state.history.filters.offset - this.state.history.filters.limit),
        },
      },
    })
    await this.refreshHistory()
  }

  async loadRun(runId: string): Promise<RunDetail | null> {
    this.executionLane.invalidate()
    this.update({ rerunStatus: 'idle' })
    return this.loadRunWithinExecution(runId)
  }

  private fetchRun(runId: string, signal: AbortSignal) {
    return Promise.all([this.api.getRun(runId, signal), this.api.listRunArtifacts(runId, signal)])
  }

  private async loadRunWithinExecution(runId: string): Promise<RunDetail | null> {
    const request = this.runLane.begin()
    this.update({ runStatus: 'loading', runError: null, selectedRun: null, runArtifacts: [], executionFailure: null })
    try {
      const [run, artifactResponse] = await this.fetchRun(runId, request.signal)
      if (!request.isCurrent()) return null
      const artifacts = (artifactResponse as RunArtifacts).artifacts
      this.update({ selectedRun: run, runArtifacts: artifacts, runStatus: 'ready', runError: null })
      return run
    } catch (error) {
      if (!request.isCurrent() || isAbort(error)) return null
      this.update({ runStatus: 'error', runError: errorMessage(error), selectedRun: null, runArtifacts: [] })
      return null
    }
  }

  async rerunSelected(): Promise<RunDetail | null> {
    const selected = this.state.selectedRun
    if (!selected) throw new Error('Select a saved run before rerunning.')
    const workspaceId = this.state.activeWorkspaceId
    const request = this.executionLane.begin()
    this.update({ rerunStatus: 'loading', runError: null })
    try {
      const rerun = await this.api.rerunRun(selected.run_id, request.signal)
      if (!request.isCurrent() || this.state.activeWorkspaceId !== workspaceId) return null
      const loaded = await this.loadRunWithinExecution(rerun.run_id)
      if (!request.isCurrent() || this.state.activeWorkspaceId !== workspaceId) return null
      this.update({ rerunStatus: 'ready' })
      await this.refreshHistory()
      return loaded
    } catch (error) {
      if (!request.isCurrent() || isAbort(error)) return null
      this.update({ rerunStatus: 'error', runError: errorMessage(error) })
      throw error
    }
  }

  artifactUrl(artifactId: string): string {
    return this.api.artifactUrl(artifactId)
  }
}

export type InitialViewMode = 'workbench' | 'run'

export function readInitialRunIdFromLocation(): string | null {
  const search = typeof globalThis !== 'undefined' && 'location' in globalThis
    ? (globalThis as { location?: { search?: string } }).location?.search ?? ''
    : ''
  return new URLSearchParams(search).get('run_id')
}

export function readInitialViewModeFromLocation(): InitialViewMode {
  const search = typeof globalThis !== 'undefined' && 'location' in globalThis
    ? (globalThis as { location?: { search?: string } }).location?.search ?? ''
    : ''
  const params = new URLSearchParams(search)
  const runId = params.get('run_id')?.trim()
  return params.get('view') === 'run' && Boolean(runId) ? 'run' : 'workbench'
}
