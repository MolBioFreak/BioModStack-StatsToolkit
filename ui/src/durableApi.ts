export type JsonObject = Record<string, unknown>

export type WorkspaceStatus = 'active' | 'archived'
export type Workspace = {
  workspace_id: string
  name: string
  description: string
  status: WorkspaceStatus | string
  revision: number
  created_at: string
  updated_at: string
}
export type WorkspaceList = { offset: number; limit: number; workspaces: Workspace[] }

export type DatasetShape = { rows: number; columns: number }
export type DatasetColumn = {
  column_id: string
  display_name: string
  source_name?: string
  physical_type?: string
  semantic_type?: string
  nullable?: boolean
  missing_count?: number
  [key: string]: unknown
}
export type Dataset = {
  workspace_id: string
  dataset_id: string
  dataset_version_id: string
  name: string
  shape: DatasetShape
  columns: DatasetColumn[]
  created_at: string
  parent_version_id?: string | null
  operation?: Record<string, unknown>
  source?: Record<string, unknown>
  [key: string]: unknown
}
export type DatasetList = { offset: number; limit: number; datasets: Dataset[] }
export type DatasetPreview = {
  dataset_version_id: string
  offset: number
  limit: number
  total: number
  rows: JsonObject[]
}
export type DatasetPreviewOptions = {
  offset?: number
  limit?: number
  sortColumnId?: string | null
  descending?: boolean
  signal?: AbortSignal
}
export type DatasetProfileNumericSummary = {
  min?: number | null
  max?: number | null
  mean?: number | null
  median?: number | null
  stddev?: number | null
}
export type DatasetProfileTopValue = {
  value: string
  count: number
}
export type DatasetProfileColumn = {
  column_id: string
  name: string
  physical_type: string
  missing_count: number
  distinct_count: number
  summary?: DatasetProfileNumericSummary
  top_values?: DatasetProfileTopValue[]
}
export type DatasetProfile = {
  dataset_version_id: string
  row_count: number
  columns: DatasetProfileColumn[]
}
export type DatasetFilterComparisonOperator = 'eq' | 'ne' | 'gt' | 'gte' | 'lt' | 'lte'
export type DatasetFilterNullOperator = 'is_null' | 'not_null'
export type DatasetTransformFilterSpec =
  | {
      type: 'filter'
      column_id: string
      operator: DatasetFilterComparisonOperator
      value: string | number | boolean
    }
  | {
      type: 'filter'
      column_id: string
      operator: 'in'
      value: Array<string | number | boolean>
    }
  | {
      type: 'filter'
      column_id: string
      operator: DatasetFilterNullOperator
    }
export type DatasetTransformSelectSpec = {
  type: 'select'
  column_ids: string[]
}
export type DatasetTransformSortSpec = {
  type: 'sort'
  column_ids: string[]
  descending?: boolean
}
export type DatasetTransformSpec =
  | DatasetTransformFilterSpec
  | DatasetTransformSelectSpec
  | DatasetTransformSortSpec

export type RunStatus =
  | 'accepted'
  | 'validating'
  | 'prepared'
  | 'running'
  | 'materializing'
  | 'completed'
  | 'rejected'
  | 'failed'
  | 'recovery_required'
export type ParameterSource = 'selected' | 'defaulted' | 'method_fixed' | 'derived' | 'dataset_bound'
export type ParameterReceipt = { value: unknown; source: ParameterSource; [key: string]: unknown }
export type ArtifactMetadata = {
  artifact_id: string
  kind: string
  media_type: string
  sha256: string
  size_bytes: number
  [key: string]: unknown
}
export type StorageReceipt = { artifact_id: string; sha256: string; size_bytes: number }
export type DeploymentProvenance = { source_revision: string; image_digest: string }
export type SavedFigureSettingsMap = Record<string, Record<string, unknown>>
export type RunMetadataPatch = {
  title?: string | null
  notes?: string | null
  figureSettings?: SavedFigureSettingsMap
  figureSettingsPatch?: Record<string, Record<string, unknown> | null>
  expectedRevision?: number
}
type RunSummaryFields = {
  schema_version: '1.0'
  run_id: string
  workspace_id: string
  dataset_version_id: string | null
  rerun_of_run_id: string | null
  tool_id: string
  tool_version: string
  title?: string | null
  notes?: string | null
  revision?: number
  created_at: string
  started_at: string | null
  completed_at: string | null
  failed_at: string | null
}

export type RunSummary = RunSummaryFields & (
  | { status: 'accepted'; deployment: null }
  | { status: 'recovery_required'; deployment: DeploymentProvenance | null }
  | {
      status: Exclude<RunStatus, 'accepted' | 'recovery_required'>
      deployment: DeploymentProvenance
    }
)
export type RunProvenance = {
  kernel: { module: string; callable: string; version: string }
  engine: { package: string; method: string; version: string }
  runtime: {
    python: string
    numpy: string
    application: string
    source_revision: string
    image_digest: string
  }
}
export type DeploymentOnlyRunProvenance = { runtime: DeploymentProvenance }
export type PersistedRunError = { code: string; message: string }
export type RecoveryReceipt = { summary: string; explanation: string }
export type ActiveRunStatus = Exclude<RunStatus, 'completed' | 'rejected' | 'failed' | 'recovery_required'>
type RunDetailBase = {
  schema_version: '1.0'
  run_id: string
  workspace_id: string
  dataset_version_id: string | null
  rerun_of_run_id: string | null
  tool_id: string | null
  tool_version: string | null
  title?: string | null
  notes?: string | null
  figure_settings?: SavedFigureSettingsMap
  revision?: number
  created_at: string | null
  started_at: string | null
  completed_at: string | null
  failed_at: string | null
  tool?: { id: string; version: string }
  dataset?: { dataset_version_id: string; [key: string]: unknown } | null
  request?: JsonObject
  parameters?: Record<string, ParameterReceipt>
  population?: JsonObject
  diagnostics?: unknown[]
  warnings?: unknown[]
  outputs?: unknown[]
  artifacts?: ArtifactMetadata[]
}
export type ActiveRunDetail = RunDetailBase & (
  | { status: 'accepted'; deployment: null }
  | {
      status: Exclude<ActiveRunStatus, 'accepted'>
      deployment: DeploymentProvenance
    }
)
export type CompletedRunDetail = RunDetailBase & {
  status: 'completed'
  tool_id: string
  tool_version: string
  deployment: DeploymentProvenance
  provenance: RunProvenance
  result: JsonObject
  storage_receipt: StorageReceipt
}
export type RejectedRunDetail = RunDetailBase & {
  status: 'rejected'
  deployment: DeploymentProvenance
  provenance: DeploymentOnlyRunProvenance
  error: PersistedRunError
  error_storage_receipt: StorageReceipt
}
export type FailedRunDetail = RunDetailBase & {
  status: 'failed'
  deployment: DeploymentProvenance
  provenance: DeploymentOnlyRunProvenance
  error: PersistedRunError
  error_storage_receipt: StorageReceipt
}
export type RecoveryRequiredRunDetail = RunDetailBase & {
  status: 'recovery_required'
  deployment: DeploymentProvenance | null
  recovery: RecoveryReceipt
}
export type RunDetail =
  | ActiveRunDetail
  | CompletedRunDetail
  | RejectedRunDetail
  | FailedRunDetail
  | RecoveryRequiredRunDetail
export type RunList = { offset: number; limit: number; runs: RunSummary[] }
export type RunArtifacts = { run_id: string; artifacts: ArtifactMetadata[] }
export type RunFilters = {
  workspaceId?: string
  toolId?: string
  status?: RunStatus | ''
  createdFrom?: string
  createdTo?: string
  offset?: number
  limit?: number
}
type CreateRunRequestBase = {
  workspaceId: string
  toolId: string
  title?: string
  notes?: string
}
export type InlineCreateRunRequest = CreateRunRequestBase & {
  inputs: JsonObject
  datasetVersionId?: never
  variables?: never
  parameters?: never
}
export type DatasetCreateRunRequest = CreateRunRequestBase & {
  datasetVersionId: string
  variables: Record<string, string[]>
  parameters?: JsonObject
  inputs?: never
}
export type CreateRunRequest = InlineCreateRunRequest | DatasetCreateRunRequest

export type DurableFetchResponse = {
  ok: boolean
  status: number
  text: () => Promise<string>
}
export type DurableFetch = (url: string, init?: RequestInit) => Promise<DurableFetchResponse>

type Parser<T> = (value: unknown) => T

type ErrorBody = {
  detail?: unknown
  run_id?: unknown
  status?: unknown
  error?: unknown
}

const RUN_STATUSES = new Set<RunStatus>([
  'accepted', 'validating', 'prepared', 'running', 'materializing',
  'completed', 'rejected', 'failed', 'recovery_required',
])
const PARAMETER_SOURCES = new Set<ParameterSource>([
  'selected', 'defaulted', 'method_fixed', 'derived', 'dataset_bound',
])
const STRICT_UTC_TIMESTAMP = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,6})?Z$/

export class ApiError extends Error {
  readonly statusCode: number
  readonly body: unknown
  readonly runId: string | null
  readonly runStatus: RunStatus | null

  constructor(message: string, statusCode: number, body: unknown) {
    super(message)
    this.name = 'ApiError'
    this.statusCode = statusCode
    this.body = body
    const errorBody = isRecord(body) ? body as ErrorBody : {}
    this.runId = typeof errorBody.run_id === 'string' ? errorBody.run_id : null
    this.runStatus = isRunStatus(errorBody.status) ? errorBody.status : null
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function requiredString(record: Record<string, unknown>, key: string, context: string): string {
  const value = record[key]
  if (typeof value !== 'string' || value.length === 0) throw new Error(`Malformed ${context} response`)
  return value
}

function nullableString(record: Record<string, unknown>, key: string, context: string): string | null {
  const value = record[key]
  if (value === null || value === undefined) return null
  if (typeof value !== 'string') throw new Error(`Malformed ${context} response`)
  return value
}

function requiredNullableString(record: Record<string, unknown>, key: string, context: string): string | null {
  if (!Object.prototype.hasOwnProperty.call(record, key)) throw new Error(`Malformed ${context} response`)
  return nullableString(record, key, context)
}

function finiteNumber(record: Record<string, unknown>, key: string, context: string): number {
  const value = record[key]
  if (typeof value !== 'number' || !Number.isFinite(value)) throw new Error(`Malformed ${context} response`)
  return value
}

function boundedInteger(value: number | undefined, fallback: number, minimum: number, maximum: number, label: string): number {
  const resolved = value ?? fallback
  if (!Number.isInteger(resolved) || resolved < minimum || resolved > maximum) {
    throw new Error(`${label} must be between ${minimum} and ${maximum}`)
  }
  return resolved
}

function boundedId(value: string, label: string): string {
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,159}$/.test(value)) throw new Error(`invalid ${label} ID`)
  return value
}

function strictUtcTimestamp(value: string, label: string): string {
  const match = value.match(STRICT_UTC_TIMESTAMP)
  if (!match) throw new Error(`${label} must be a strict UTC timestamp ending in Z`)
  const milliseconds = Date.parse(value)
  if (!Number.isFinite(milliseconds)) throw new Error(`${label} must be a valid UTC timestamp`)
  const parsed = new Date(milliseconds)
  const parts = match.slice(1, 7).map(Number)
  if (
    parsed.getUTCFullYear() !== parts[0]
    || parsed.getUTCMonth() + 1 !== parts[1]
    || parsed.getUTCDate() !== parts[2]
    || parsed.getUTCHours() !== parts[3]
    || parsed.getUTCMinutes() !== parts[4]
    || parsed.getUTCSeconds() !== parts[5]
  ) throw new Error(`${label} must be a valid UTC timestamp`)
  return value
}

function isRunStatus(value: unknown): value is RunStatus {
  return typeof value === 'string' && RUN_STATUSES.has(value as RunStatus)
}

function safeDetail(body: unknown, status: number): string {
  if (isRecord(body)) {
    if (typeof body.detail === 'string' && body.detail.trim()) return body.detail.slice(0, 1000)
    if (isRecord(body.error) && typeof body.error.message === 'string' && body.error.message.trim()) {
      return body.error.message.slice(0, 1000)
    }
    if (body.detail !== undefined) {
      try { return JSON.stringify(body.detail).slice(0, 1000) } catch { /* use fallback */ }
    }
  }
  return `Request failed with status ${status}`
}

function parseJson(source: string, status: number, ok: boolean): unknown {
  try {
    return JSON.parse(source) as unknown
  } catch {
    if (ok) throw new Error(`Request succeeded with status ${status} but did not return JSON`)
    throw new ApiError(`Request failed with status ${status} (non-JSON response)`, status, null)
  }
}

function parseWorkspace(value: unknown): Workspace {
  if (!isRecord(value)) throw new Error('Malformed workspace response')
  const revision = finiteNumber(value, 'revision', 'workspace')
  return {
    ...value,
    workspace_id: requiredString(value, 'workspace_id', 'workspace'),
    name: requiredString(value, 'name', 'workspace'),
    description: typeof value.description === 'string' ? value.description : '',
    status: requiredString(value, 'status', 'workspace'),
    revision,
    created_at: requiredString(value, 'created_at', 'workspace'),
    updated_at: requiredString(value, 'updated_at', 'workspace'),
  }
}

function parseWorkspaceList(value: unknown): WorkspaceList {
  if (!isRecord(value) || !Array.isArray(value.workspaces)) throw new Error('Malformed workspace list response')
  try {
    return {
      offset: finiteNumber(value, 'offset', 'workspace list'),
      limit: finiteNumber(value, 'limit', 'workspace list'),
      workspaces: value.workspaces.map(parseWorkspace),
    }
  } catch {
    throw new Error('Malformed workspace list response')
  }
}

function parseDataset(value: unknown): Dataset {
  if (!isRecord(value) || !isRecord(value.shape) || !Array.isArray(value.columns)) {
    throw new Error('Malformed dataset response')
  }
  const columns = value.columns.map((column) => {
    if (!isRecord(column)) throw new Error('Malformed dataset response')
    return {
      ...column,
      column_id: requiredString(column, 'column_id', 'dataset'),
      display_name: requiredString(column, 'display_name', 'dataset'),
    }
  })
  return {
    ...value,
    workspace_id: requiredString(value, 'workspace_id', 'dataset'),
    dataset_id: requiredString(value, 'dataset_id', 'dataset'),
    dataset_version_id: requiredString(value, 'dataset_version_id', 'dataset'),
    name: requiredString(value, 'name', 'dataset'),
    shape: {
      rows: finiteNumber(value.shape, 'rows', 'dataset'),
      columns: finiteNumber(value.shape, 'columns', 'dataset'),
    },
    columns,
    created_at: requiredString(value, 'created_at', 'dataset'),
  }
}

function parseDatasetList(value: unknown): DatasetList {
  if (!isRecord(value) || !Array.isArray(value.datasets)) throw new Error('Malformed dataset list response')
  return {
    offset: finiteNumber(value, 'offset', 'dataset list'),
    limit: finiteNumber(value, 'limit', 'dataset list'),
    datasets: value.datasets.map(parseDataset),
  }
}

function parseDatasetPreview(value: unknown): DatasetPreview {
  if (!isRecord(value) || !Array.isArray(value.rows) || value.rows.some((row) => !isRecord(row))) {
    throw new Error('Malformed dataset preview response')
  }
  return {
    dataset_version_id: requiredString(value, 'dataset_version_id', 'dataset preview'),
    offset: finiteNumber(value, 'offset', 'dataset preview'),
    limit: finiteNumber(value, 'limit', 'dataset preview'),
    total: finiteNumber(value, 'total', 'dataset preview'),
    rows: value.rows as JsonObject[],
  }
}

function optionalNullableFiniteNumber(
  record: Record<string, unknown>,
  key: string,
  context: string,
): number | null | undefined {
  if (!Object.prototype.hasOwnProperty.call(record, key)) return undefined
  const value = record[key]
  if (value === null || value === undefined) return null
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    throw new Error(`Malformed ${context} response`)
  }
  return value
}

export function parseDatasetProfile(value: unknown): DatasetProfile {
  if (!isRecord(value) || !Array.isArray(value.columns)) {
    throw new Error('Malformed dataset profile response')
  }
  const rowCount = finiteNumber(value, 'row_count', 'dataset profile')
  if (rowCount < 0) throw new Error('Malformed dataset profile response')
  const columns: DatasetProfileColumn[] = value.columns.map((entry) => {
    if (!isRecord(entry)) throw new Error('Malformed dataset profile response')
    const missingCount = finiteNumber(entry, 'missing_count', 'dataset profile')
    const distinctCount = finiteNumber(entry, 'distinct_count', 'dataset profile')
    if (missingCount < 0 || distinctCount < 0) {
      throw new Error('Malformed dataset profile response')
    }
    const column: DatasetProfileColumn = {
      column_id: requiredString(entry, 'column_id', 'dataset profile'),
      name: requiredString(entry, 'name', 'dataset profile'),
      physical_type: requiredString(entry, 'physical_type', 'dataset profile'),
      missing_count: missingCount,
      distinct_count: distinctCount,
    }
    if (entry.summary !== undefined) {
      if (!isRecord(entry.summary)) throw new Error('Malformed dataset profile response')
      const summary: DatasetProfileNumericSummary = {}
      const min = optionalNullableFiniteNumber(entry.summary, 'min', 'dataset profile')
      const max = optionalNullableFiniteNumber(entry.summary, 'max', 'dataset profile')
      const mean = optionalNullableFiniteNumber(entry.summary, 'mean', 'dataset profile')
      const median = optionalNullableFiniteNumber(entry.summary, 'median', 'dataset profile')
      const stddev = optionalNullableFiniteNumber(entry.summary, 'stddev', 'dataset profile')
      if (min !== undefined) summary.min = min
      if (max !== undefined) summary.max = max
      if (mean !== undefined) summary.mean = mean
      if (median !== undefined) summary.median = median
      if (stddev !== undefined) summary.stddev = stddev
      column.summary = summary
    }
    if (entry.top_values !== undefined) {
      if (!Array.isArray(entry.top_values)) throw new Error('Malformed dataset profile response')
      column.top_values = entry.top_values.map((item) => {
        if (!isRecord(item) || typeof item.value !== 'string') {
          throw new Error('Malformed dataset profile response')
        }
        const count = finiteNumber(item, 'count', 'dataset profile')
        if (count < 0) throw new Error('Malformed dataset profile response')
        return { value: item.value, count }
      })
    }
    return column
  })
  return {
    dataset_version_id: requiredString(value, 'dataset_version_id', 'dataset profile'),
    row_count: rowCount,
    columns,
  }
}

function serializeTransformSpec(spec: DatasetTransformSpec): JsonObject {
  if (spec.type === 'filter') {
    const columnId = boundedId(spec.column_id, 'column')
    switch (spec.operator) {
      case 'is_null':
      case 'not_null':
        return { type: 'filter', column_id: columnId, operator: spec.operator }
      case 'in': {
        if (!Array.isArray(spec.value) || spec.value.length === 0 || spec.value.length > 10000) {
          throw new Error('in filter requires between 1 and 10000 values')
        }
        return { type: 'filter', column_id: columnId, operator: 'in', value: [...spec.value] }
      }
      case 'eq':
      case 'ne':
      case 'gt':
      case 'gte':
      case 'lt':
      case 'lte': {
        if (spec.value === undefined || spec.value === null) {
          throw new Error('filter comparison requires a value')
        }
        if (typeof spec.value === 'number' && !Number.isFinite(spec.value)) {
          throw new Error('filter comparison numeric value must be finite')
        }
        return { type: 'filter', column_id: columnId, operator: spec.operator, value: spec.value }
      }
      default:
        throw new Error('unsupported filter operator')
    }
  }
  if (spec.type === 'select') {
    if (!Array.isArray(spec.column_ids) || spec.column_ids.length === 0) {
      throw new Error('select transform requires at least one column')
    }
    const columnIds = spec.column_ids.map((id) => boundedId(id, 'column'))
    return { type: 'select', column_ids: columnIds }
  }
  if (spec.type === 'sort') {
    if (!Array.isArray(spec.column_ids) || spec.column_ids.length === 0) {
      throw new Error('sort transform requires at least one column')
    }
    const columnIds = spec.column_ids.map((id) => boundedId(id, 'column'))
    return { type: 'sort', column_ids: columnIds, descending: Boolean(spec.descending) }
  }
  throw new Error('unsupported dataset transform type')
}

function parseRunSummary(value: unknown): RunSummary {
  if (!isRecord(value) || !isRunStatus(value.status)) throw new Error('Malformed run response')
  const toolId = typeof value.tool_id === 'string'
    ? value.tool_id
    : isRecord(value.tool) && typeof value.tool.id === 'string' ? value.tool.id : null
  const toolVersion = typeof value.tool_version === 'string'
    ? value.tool_version
    : isRecord(value.tool) && typeof value.tool.version === 'string' ? value.tool.version : null
  if (!toolId || !toolVersion || value.schema_version !== '1.0') throw new Error('Malformed run response')
  return {
    schema_version: '1.0',
    run_id: requiredString(value, 'run_id', 'run'),
    workspace_id: requiredString(value, 'workspace_id', 'run'),
    dataset_version_id: nullableString(value, 'dataset_version_id', 'run') ?? (
      isRecord(value.dataset) ? nullableString(value.dataset, 'dataset_version_id', 'run') : null
    ),
    rerun_of_run_id: nullableString(value, 'rerun_of_run_id', 'run'),
    tool_id: toolId,
    tool_version: toolVersion,
    title: nullableString(value, 'title', 'run'),
    notes: nullableString(value, 'notes', 'run'),
    revision: typeof value.revision === 'number' && Number.isInteger(value.revision) ? value.revision : undefined,
    status: value.status,
    created_at: typeof value.created_at === 'string'
      ? value.created_at
      : typeof value.started_at === 'string' ? value.started_at : '',
    started_at: nullableString(value, 'started_at', 'run'),
    completed_at: nullableString(value, 'completed_at', 'run'),
    failed_at: nullableString(value, 'failed_at', 'run'),
    deployment: parseLifecycleDeployment(value.status, value.deployment),
  } as RunSummary
}

function parseStorageReceipt(value: unknown): StorageReceipt | undefined {
  if (value === undefined) return undefined
  if (!isRecord(value)) throw new Error('Malformed run response')
  return {
    artifact_id: requiredString(value, 'artifact_id', 'run'),
    sha256: requiredString(value, 'sha256', 'run'),
    size_bytes: finiteNumber(value, 'size_bytes', 'run'),
  }
}

function parseParameters(value: unknown): Record<string, ParameterReceipt> | undefined {
  if (value === undefined) return undefined
  if (!isRecord(value)) throw new Error('Malformed run response')
  const parsed: Record<string, ParameterReceipt> = {}
  for (const [name, receipt] of Object.entries(value)) {
    if (!isRecord(receipt) || !PARAMETER_SOURCES.has(receipt.source as ParameterSource)) {
      throw new Error('Malformed run response')
    }
    parsed[name] = { ...receipt, value: receipt.value, source: receipt.source as ParameterSource }
  }
  return parsed
}

function parseDeployment(value: unknown): DeploymentProvenance {
  if (!isRecord(value)) throw new Error('Malformed run response')
  return {
    source_revision: requiredString(value, 'source_revision', 'run'),
    image_digest: requiredString(value, 'image_digest', 'run'),
  }
}

function parseLifecycleDeployment(
  status: RunStatus,
  value: unknown,
): DeploymentProvenance | null {
  if (status === 'accepted') {
    if (value !== null) throw new Error('Malformed run response')
    return null
  }
  if (status === 'recovery_required' && value === null) return null
  return parseDeployment(value)
}

function sameDeployment(left: DeploymentProvenance, right: DeploymentProvenance): boolean {
  return left.source_revision === right.source_revision && left.image_digest === right.image_digest
}

function parseFullProvenance(value: unknown, deployment: DeploymentProvenance): RunProvenance {
  if (!isRecord(value) || !isRecord(value.kernel) || !isRecord(value.engine) || !isRecord(value.runtime)) {
    throw new Error('Malformed run response')
  }
  const parsed: RunProvenance = {
    kernel: {
      module: requiredString(value.kernel, 'module', 'run'),
      callable: requiredString(value.kernel, 'callable', 'run'),
      version: requiredString(value.kernel, 'version', 'run'),
    },
    engine: {
      package: requiredString(value.engine, 'package', 'run'),
      method: requiredString(value.engine, 'method', 'run'),
      version: requiredString(value.engine, 'version', 'run'),
    },
    runtime: {
      python: requiredString(value.runtime, 'python', 'run'),
      numpy: requiredString(value.runtime, 'numpy', 'run'),
      application: requiredString(value.runtime, 'application', 'run'),
      source_revision: requiredString(value.runtime, 'source_revision', 'run'),
      image_digest: requiredString(value.runtime, 'image_digest', 'run'),
    },
  }
  if (!sameDeployment(parsed.runtime, deployment)) throw new Error('Malformed run response')
  return parsed
}

function parseDeploymentOnlyProvenance(
  value: unknown,
  deployment: DeploymentProvenance,
): DeploymentOnlyRunProvenance {
  if (!isRecord(value) || !isRecord(value.runtime) || value.kernel !== undefined || value.engine !== undefined) {
    throw new Error('Malformed run response')
  }
  const runtime = parseDeployment(value.runtime)
  if (!sameDeployment(runtime, deployment)) throw new Error('Malformed run response')
  return { runtime }
}

function assertAbsent(record: Record<string, unknown>, keys: string[]): void {
  if (keys.some((key) => record[key] !== undefined)) throw new Error('Malformed run response')
}

function completedDatasetAuthority(
  record: Record<string, unknown>,
  dataset: { dataset_version_id: string; [key: string]: unknown } | null | undefined,
  request: JsonObject | undefined,
): string | null {
  const datasetVersionId = requiredNullableString(record, 'dataset_version_id', 'run')
  if (!request) throw new Error('Malformed run response')
  const requestDatasetVersionId = requiredNullableString(request, 'dataset_version_id', 'run')
  if (datasetVersionId === null) {
    if (
      dataset !== null
      || requestDatasetVersionId !== null
      || !isRecord(request.inputs)
      || request.variables !== undefined
    ) throw new Error('Malformed run response')
    return null
  }
  if (
    dataset?.dataset_version_id !== datasetVersionId
    || requestDatasetVersionId !== datasetVersionId
    || !isRecord(request.variables)
    || request.inputs !== undefined
  ) throw new Error('Malformed run response')
  return datasetVersionId
}

function parsePersistedRunError(value: unknown): PersistedRunError | undefined {
  if (value === undefined) return undefined
  if (!isRecord(value)) throw new Error('Malformed run response')
  const code = requiredString(value, 'code', 'run')
  const message = requiredString(value, 'message', 'run')
  if (!/^[a-z][a-z0-9_]{0,99}$/.test(code) || message.length > 1000 || message.trim() !== message) {
    throw new Error('Malformed run response')
  }
  return { code, message }
}

function parseRecoveryReceipt(value: unknown): RecoveryReceipt | undefined {
  if (value === undefined) return undefined
  if (!isRecord(value)) throw new Error('Malformed run response')
  const summary = requiredString(value, 'summary', 'run')
  const explanation = requiredString(value, 'explanation', 'run')
  if (
    summary.length > 1000
    || explanation.length > 1000
    || summary.trim() !== summary
    || explanation.trim() !== explanation
  ) throw new Error('Malformed run response')
  return { summary, explanation }
}

function parseRunDetail(value: unknown): RunDetail {
  if (!isRecord(value) || !isRunStatus(value.status)) throw new Error('Malformed run response')
  if (value.schema_version !== '1.0') throw new Error('Malformed run response')
  const tool = value.tool === undefined
    ? undefined
    : isRecord(value.tool)
      ? { id: requiredString(value.tool, 'id', 'run'), version: requiredString(value.tool, 'version', 'run') }
      : (() => { throw new Error('Malformed run response') })()
  const toolId = typeof value.tool_id === 'string' ? value.tool_id : tool?.id ?? null
  const toolVersion = typeof value.tool_version === 'string' ? value.tool_version : tool?.version ?? null
  const dataset = value.dataset === null || value.dataset === undefined
    ? value.dataset as null | undefined
    : isRecord(value.dataset) && typeof value.dataset.dataset_version_id === 'string'
      ? value.dataset as { dataset_version_id: string; [key: string]: unknown }
      : (() => { throw new Error('Malformed run response') })()
  const artifacts = value.artifacts === undefined ? undefined : parseArtifactArray(value.artifacts)
  const error = parsePersistedRunError(value.error)
  const recovery = parseRecoveryReceipt(value.recovery)
  const storageReceipt = parseStorageReceipt(value.storage_receipt)
  const errorStorageReceipt = parseStorageReceipt(value.error_storage_receipt)
  const deployment = parseLifecycleDeployment(value.status, value.deployment)
  const request = value.request === undefined
    ? undefined
    : isRecord(value.request) ? value.request : (() => { throw new Error('Malformed run response') })()
  const population = value.population === undefined
    ? undefined
    : isRecord(value.population) ? value.population : (() => { throw new Error('Malformed run response') })()
  const diagnostics = value.diagnostics === undefined
    ? undefined
    : Array.isArray(value.diagnostics) ? value.diagnostics : (() => { throw new Error('Malformed run response') })()
  const warnings = value.warnings === undefined
    ? undefined
    : Array.isArray(value.warnings) ? value.warnings : (() => { throw new Error('Malformed run response') })()
  const outputs = value.outputs === undefined
    ? undefined
    : Array.isArray(value.outputs) ? value.outputs : (() => { throw new Error('Malformed run response') })()
  const figureSettings = value.figure_settings === undefined
    ? undefined
    : isRecord(value.figure_settings)
      ? Object.fromEntries(
          Object.entries(value.figure_settings).filter(([, v]) => isRecord(v)) as Array<[string, Record<string, unknown>]>,
        )
      : (() => { throw new Error('Malformed run response') })()
  const common: RunDetailBase = {
    schema_version: '1.0',
    run_id: requiredString(value, 'run_id', 'run'),
    workspace_id: requiredString(value, 'workspace_id', 'run'),
    dataset_version_id: nullableString(value, 'dataset_version_id', 'run') ?? dataset?.dataset_version_id ?? null,
    rerun_of_run_id: nullableString(value, 'rerun_of_run_id', 'run'),
    tool_id: toolId,
    tool_version: toolVersion,
    title: nullableString(value, 'title', 'run'),
    notes: nullableString(value, 'notes', 'run'),
    figure_settings: figureSettings,
    revision: typeof value.revision === 'number' && Number.isInteger(value.revision) ? value.revision : undefined,
    created_at: typeof value.created_at === 'string' ? value.created_at : null,
    started_at: nullableString(value, 'started_at', 'run'),
    completed_at: nullableString(value, 'completed_at', 'run'),
    failed_at: nullableString(value, 'failed_at', 'run'),
    tool,
    dataset,
    request,
    parameters: parseParameters(value.parameters),
    population,
    diagnostics,
    warnings,
    outputs,
    artifacts,
  }

  switch (value.status) {
    case 'completed': {
      assertAbsent(value, ['error', 'recovery', 'error_storage_receipt'])
      if (!toolId || !toolVersion || !isRecord(value.result) || !storageReceipt) {
        throw new Error('Malformed run response')
      }
      if (!deployment) throw new Error('Malformed run response')
      const datasetVersionId = completedDatasetAuthority(value, dataset, request)
      return {
        ...common,
        status: 'completed',
        tool_id: toolId,
        tool_version: toolVersion,
        dataset_version_id: datasetVersionId,
        deployment,
        provenance: parseFullProvenance(value.provenance, deployment),
        result: value.result,
        storage_receipt: storageReceipt,
      }
    }
    case 'rejected': {
      assertAbsent(value, ['result', 'recovery', 'storage_receipt'])
      if (!error || !errorStorageReceipt) throw new Error('Malformed run response')
      if (!deployment) throw new Error('Malformed run response')
      return {
        ...common,
        status: 'rejected',
        deployment,
        provenance: parseDeploymentOnlyProvenance(value.provenance, deployment),
        error,
        error_storage_receipt: errorStorageReceipt,
      }
    }
    case 'failed': {
      assertAbsent(value, ['result', 'recovery', 'storage_receipt'])
      if (!error || !errorStorageReceipt) throw new Error('Malformed run response')
      if (!deployment) throw new Error('Malformed run response')
      return {
        ...common,
        status: 'failed',
        deployment,
        provenance: parseDeploymentOnlyProvenance(value.provenance, deployment),
        error,
        error_storage_receipt: errorStorageReceipt,
      }
    }
    case 'recovery_required': {
      assertAbsent(value, ['result', 'error', 'provenance', 'storage_receipt', 'error_storage_receipt'])
      if (!recovery) throw new Error('Malformed run response')
      return { ...common, status: 'recovery_required', deployment, recovery }
    }
    case 'accepted': {
      if (deployment !== null) throw new Error('Malformed run response')
      assertAbsent(value, ['result', 'error', 'recovery', 'provenance', 'storage_receipt', 'error_storage_receipt'])
      return { ...common, status: 'accepted', deployment: null }
    }
    case 'validating':
    case 'prepared':
    case 'running':
    case 'materializing': {
      if (!deployment) throw new Error('Malformed run response')
      assertAbsent(value, ['result', 'error', 'recovery', 'provenance', 'storage_receipt', 'error_storage_receipt'])
      return { ...common, status: value.status, deployment }
    }
  }
}

export function parseRunResponse(value: unknown): RunDetail {
  return parseRunDetail(value)
}

function parseRunList(value: unknown): RunList {
  if (!isRecord(value) || !Array.isArray(value.runs)) throw new Error('Malformed run list response')
  return {
    offset: finiteNumber(value, 'offset', 'run list'),
    limit: finiteNumber(value, 'limit', 'run list'),
    runs: value.runs.map(parseRunSummary),
  }
}

function parseArtifact(value: unknown): ArtifactMetadata {
  if (!isRecord(value)) throw new Error('Malformed artifact response')
  const recordedSize = value.size_bytes ?? value.byte_size
  if (typeof recordedSize !== 'number' || !Number.isFinite(recordedSize)) {
    throw new Error('Malformed artifact response')
  }
  return {
    ...value,
    artifact_id: requiredString(value, 'artifact_id', 'artifact'),
    kind: requiredString(value, 'kind', 'artifact'),
    media_type: requiredString(value, 'media_type', 'artifact'),
    sha256: requiredString(value, 'sha256', 'artifact'),
    size_bytes: recordedSize,
  }
}

function parseArtifactArray(value: unknown): ArtifactMetadata[] {
  if (!Array.isArray(value)) throw new Error('Malformed artifact response')
  return value.map(parseArtifact)
}

function parseRunArtifacts(value: unknown): RunArtifacts {
  if (!isRecord(value)) throw new Error('Malformed artifact response')
  return {
    run_id: requiredString(value, 'run_id', 'artifact'),
    artifacts: parseArtifactArray(value.artifacts),
  }
}

export class DurableApi {
  private readonly fetchImpl: DurableFetch

  constructor(fetchImpl: DurableFetch = (url, init) => fetch(url, init)) {
    this.fetchImpl = fetchImpl
  }

  private async request<T>(path: string, init: RequestInit, parser: Parser<T>): Promise<T> {
    if (path.startsWith('/') || path.includes('://') || path.startsWith('//')) {
      throw new Error('API path must be a bounded same-origin relative path')
    }
    const response = await this.fetchImpl(path, init)
    const body = parseJson(await response.text(), response.status, response.ok)
    if (!response.ok) throw new ApiError(safeDetail(body, response.status), response.status, body)
    return parser(body)
  }

  private get<T>(path: string, parser: Parser<T>, signal?: AbortSignal): Promise<T> {
    return this.request(path, { method: 'GET', headers: { Accept: 'application/json' }, signal }, parser)
  }

  private postJson<T>(path: string, body: JsonObject, parser: Parser<T>, signal?: AbortSignal): Promise<T> {
    return this.request(path, {
      method: 'POST',
      headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal,
    }, parser)
  }

  private patchJson<T>(path: string, body: JsonObject, parser: Parser<T>, signal?: AbortSignal): Promise<T> {
    return this.request(path, {
      method: 'PATCH',
      headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal,
    }, parser)
  }

  listWorkspaces(options: { offset?: number; limit?: number; signal?: AbortSignal } = {}): Promise<WorkspaceList> {
    const offset = boundedInteger(options.offset, 0, 0, 100000, 'offset')
    const limit = boundedInteger(options.limit, 100, 1, 500, 'limit')
    return this.get(`api/v1/workspaces?offset=${offset}&limit=${limit}`, parseWorkspaceList, options.signal)
  }

  getWorkspace(workspaceId: string, signal?: AbortSignal): Promise<Workspace> {
    return this.get(`api/v1/workspaces/${encodeURIComponent(boundedId(workspaceId, 'workspace'))}`, parseWorkspace, signal)
  }

  createWorkspace(input: { name: string; description?: string }, signal?: AbortSignal): Promise<Workspace> {
    const name = input.name.trim()
    if (!name || name.length > 200) throw new Error('workspace name must be between 1 and 200 characters')
    const description = (input.description ?? '').trim()
    if (description.length > 2000) throw new Error('workspace description is too long')
    return this.postJson('api/v1/workspaces', { name, description }, parseWorkspace, signal)
  }

  listDatasets(workspaceId: string, options: { offset?: number; limit?: number; signal?: AbortSignal } = {}): Promise<DatasetList> {
    const workspace = boundedId(workspaceId, 'workspace')
    const offset = boundedInteger(options.offset, 0, 0, 100000, 'offset')
    const limit = boundedInteger(options.limit, 100, 1, 500, 'limit')
    return this.get(`api/v1/datasets?workspace_id=${encodeURIComponent(workspace)}&offset=${offset}&limit=${limit}`, parseDatasetList, options.signal)
  }

  importDataset(input: { workspaceId: string; name: string; file: File }, signal?: AbortSignal): Promise<Dataset> {
    const workspaceId = boundedId(input.workspaceId, 'workspace')
    const name = input.name.trim()
    if (!name || name.length > 200) throw new Error('dataset name must be between 1 and 200 characters')
    if (!input.file || input.file.size <= 0) throw new Error('choose a non-empty dataset file')
    const form = new FormData()
    form.set('workspace_id', workspaceId)
    form.set('name', name)
    form.set('file', input.file, input.file.name)
    return this.request('api/v1/datasets/import', {
      method: 'POST', headers: { Accept: 'application/json' }, body: form, signal,
    }, parseDataset)
  }

  getDataset(datasetVersionId: string, signal?: AbortSignal): Promise<Dataset> {
    const id = boundedId(datasetVersionId, 'dataset version')
    return this.get(`api/v1/datasets/${encodeURIComponent(id)}`, parseDataset, signal)
  }

  getDatasetPreview(datasetVersionId: string, options: DatasetPreviewOptions = {}): Promise<DatasetPreview> {
    const id = boundedId(datasetVersionId, 'dataset version')
    const offset = boundedInteger(options.offset, 0, 0, 5000000, 'offset')
    const limit = boundedInteger(options.limit, 10, 1, 500, 'limit')
    const params = new URLSearchParams({ offset: String(offset), limit: String(limit) })
    if (options.sortColumnId) {
      params.set('sort_column_id', boundedId(options.sortColumnId, 'column'))
      params.set('descending', options.descending ? 'true' : 'false')
    }
    return this.get(`api/v1/datasets/${encodeURIComponent(id)}/preview?${params.toString()}`, parseDatasetPreview, options.signal)
  }

  getDatasetProfile(datasetVersionId: string, signal?: AbortSignal): Promise<DatasetProfile> {
    const id = boundedId(datasetVersionId, 'dataset version')
    return this.get(`api/v1/datasets/${encodeURIComponent(id)}/profile`, parseDatasetProfile, signal)
  }

  transformDataset(datasetVersionId: string, spec: DatasetTransformSpec, signal?: AbortSignal): Promise<Dataset> {
    const id = boundedId(datasetVersionId, 'dataset version')
    const body = serializeTransformSpec(spec)
    return this.postJson(`api/v1/datasets/${encodeURIComponent(id)}/transform`, body, parseDataset, signal)
  }

  createRun(input: CreateRunRequest, signal?: AbortSignal): Promise<RunDetail> {
    const workspaceId = boundedId(input.workspaceId, 'workspace')
    const toolId = boundedId(input.toolId, 'tool')
    const body: JsonObject = {
      schema_version: '1.0', workspace_id: workspaceId, tool_id: toolId,
    }
    if (input.title !== undefined && input.title.trim()) body.title = input.title.trim()
    if (input.notes !== undefined && input.notes.trim()) body.notes = input.notes.trim()
    if (input.datasetVersionId !== undefined) {
      body.dataset_version_id = boundedId(input.datasetVersionId, 'dataset version')
      body.variables = input.variables
      body.parameters = input.parameters ?? {}
    } else {
      body.inputs = input.inputs
    }
    return this.postJson('api/v1/runs', body, parseRunDetail, signal)
  }

  listRuns(filters: RunFilters = {}, signal?: AbortSignal): Promise<RunList> {
    const offset = boundedInteger(filters.offset, 0, 0, 100000, 'offset')
    const limit = boundedInteger(filters.limit, 20, 1, 100, 'limit')
    const query = new URLSearchParams()
    if (filters.workspaceId) query.set('workspace_id', boundedId(filters.workspaceId, 'workspace'))
    if (filters.toolId) query.set('tool_id', boundedId(filters.toolId, 'tool'))
    if (filters.status) {
      if (!isRunStatus(filters.status)) throw new Error('invalid run status filter')
      query.set('status', filters.status)
    }
    const createdFrom = filters.createdFrom
      ? strictUtcTimestamp(filters.createdFrom, 'createdFrom')
      : undefined
    const createdTo = filters.createdTo
      ? strictUtcTimestamp(filters.createdTo, 'createdTo')
      : undefined
    if (createdFrom && createdTo && Date.parse(createdFrom) > Date.parse(createdTo)) {
      throw new Error('createdFrom must not be after createdTo')
    }
    if (createdFrom) query.set('created_from', createdFrom)
    if (createdTo) query.set('created_to', createdTo)
    query.set('offset', String(offset))
    query.set('limit', String(limit))
    return this.get(`api/v1/runs?${query.toString()}`, parseRunList, signal)
  }

  getRun(runId: string, signal?: AbortSignal): Promise<RunDetail> {
    const id = boundedId(runId, 'run')
    return this.get(`api/v1/runs/${encodeURIComponent(id)}`, parseRunDetail, signal)
  }

  updateRunMetadata(runId: string, patch: RunMetadataPatch, signal?: AbortSignal): Promise<RunDetail> {
    const id = boundedId(runId, 'run')
    const body: JsonObject = {}
    if (patch.title !== undefined) body.title = patch.title
    if (patch.notes !== undefined) body.notes = patch.notes
    if (patch.figureSettings !== undefined) body.figure_settings = patch.figureSettings
    if (patch.figureSettingsPatch !== undefined) body.figure_settings_patch = patch.figureSettingsPatch
    if (patch.expectedRevision !== undefined) body.expected_revision = patch.expectedRevision
    return this.patchJson(`api/v1/runs/${encodeURIComponent(id)}`, body, parseRunDetail, signal)
  }

  rerunRun(runId: string, signal?: AbortSignal): Promise<RunDetail> {
    const id = boundedId(runId, 'run')
    return this.request(`api/v1/runs/${encodeURIComponent(id)}/rerun`, {
      method: 'POST', headers: { Accept: 'application/json' }, signal,
    }, parseRunDetail)
  }

  listRunArtifacts(runId: string, signal?: AbortSignal): Promise<RunArtifacts> {
    const id = boundedId(runId, 'run')
    return this.get(`api/v1/runs/${encodeURIComponent(id)}/artifacts`, parseRunArtifacts, signal)
  }

  artifactUrl(artifactId: string): string {
    const id = boundedId(artifactId, 'artifact')
    return `api/v1/artifacts/${encodeURIComponent(id)}`
  }
}
