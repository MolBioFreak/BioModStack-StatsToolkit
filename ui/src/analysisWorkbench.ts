export type JsonObject = Record<string, unknown>

type SchemaProperty = {
  type?: string | string[]
  enum?: unknown[]
  items?: SchemaProperty
  minimum?: number
  maximum?: number
  exclusiveMinimum?: number
  exclusiveMaximum?: number
  minItems?: number
  maxItems?: number
  additionalProperties?: SchemaProperty | boolean
}

type RequestSchema = {
  required?: unknown
  properties?: Record<string, SchemaProperty>
}

export type GuidedField = {
  key: string
  label: string
  kind: 'select' | 'boolean' | 'number' | 'numeric-series' | 'string-series' | 'design-table' | 'record-table' | 'json' | 'text'
  required: boolean
  value: string | number
  options: string[]
  minimum?: number
  maximum?: number
  help: string
  recordValueType?: 'number' | 'string'
}

export type VisualizationMetric = {
  label: string
  value: string
  tone?: 'positive' | 'warning' | 'neutral'
  detail?: string
}

export type VisualizationPanel = {
  kind: string
  title: string
  purpose: string
  [key: string]: unknown
}

export type VisualizationModel = {
  family: string
  title: string
  subtitle: string
  metrics: VisualizationMetric[]
  panels: VisualizationPanel[]
  notes: string[]
}

export const FIELD_LABELS: Record<string, string> = {
  values: 'Measurements',
  population_mean: 'Reference mean',
  alpha: 'Significance level (α)',
  before: 'Before measurements',
  after: 'After measurements',
  group1: 'Group 1 measurements',
  group2: 'Group 2 measurements',
  x_values: 'X values',
  y_values: 'Y values',
  lower_specification: 'Lower specification limit (LSL)',
  upper_specification: 'Upper specification limit (USL)',
  target: 'Target',
  subgroup_size: 'Subgroup size',
  design_type: 'Design type',
  n_factors: 'Number of factors',
  center_points: 'Center points',
  design_rows: 'Design matrix',
  response: 'Observed response',
  groups: 'Group labels',
  subject_ids: 'Subject IDs',
  within_levels: 'Within-subject levels',
  factor_a: 'Factor A levels',
  factor_b: 'Factor B levels',
  p_values: 'P-values',
  labels: 'Labels',
  sample1: 'Sample 1',
  sample2: 'Sample 2',
  group_ids: 'Grouping IDs',
  numeric_predictors: 'Numeric predictor table',
  categorical_predictors: 'Categorical predictor table',
  random_slope_predictors: 'Random-slope predictor table',
  interactions: 'Interactions',
  columns: 'Numeric columns',
  histogram_bins: 'Histogram bins',
  shared_bins: 'Shared histogram bins',
  histogram_range: 'Histogram range',
  sample_a: 'Sample A',
  sample_b: 'Sample B',
  counts_a: 'Counts A',
  counts_b: 'Counts B',
  x: 'Feature matrix (X)',
  X: 'Feature matrix (X)',
  y: 'Binary outcome (y)',
  y_true: 'True binary labels',
  y_score: 'Predicted scores',
  scores: 'Predicted scores',
  matrix: 'Feature matrix',
  distance_matrix: 'Distance matrix',
  rows: 'Candidate objective columns',
  objectives: 'Objective directions & weights',
  times: 'Timestamps',
  max_lag: 'Maximum ACF lag',
  standardize: 'Standardize features',
  n_components: 'Number of components',
  fit_intercept: 'Fit intercept',
  p_adjust_method: 'Multiplicity adjustment',
  log_base: 'Logarithm base',
  enrichment_fractions: 'Enrichment fractions',
  top_k: 'Top-k cutoffs',
  sample_labels: 'Sample labels',
  group_labels: 'Group labels',
  pair_labels: 'Pair labels',
  score_label: 'Primary score label',
  comparison_series: 'Comparison score series',
  sampling_basis: 'Sampling basis',
  event_mode: 'Event mode',
  unit_of_independence: 'Unit of independence',
  states: 'State labels',
  event_indicators: 'Event indicator vectors',
  target_state: 'Target state',
  categories: 'State categories',
  unknown_labels: 'Unknown labels',
  group_order: 'Group order',
  contrasts: 'Planned contrasts',
  interval_method: 'Interval method',
  replica_ids: 'Replica IDs',
  segment_ids: 'Segment IDs',
  durations: 'Durations',
  weights: 'External weights',
}

export const FIELD_HELP: Record<string, string> = {
  values: 'Paste one value per line, or separate values with commas, spaces, or tabs.',
  before: 'Rows align by position with the After measurements.',
  after: 'Rows align by position with the Before measurements.',
  group1: 'Paste the first independent sample.',
  group2: 'Paste the second independent sample.',
  x_values: 'Predictor values. Row count must match Y values.',
  y_values: 'Response values. Row count must match X values.',
  alpha: 'Decision threshold between 0 and 1.',
  design_rows: 'CSV-style table with factor names in the first row.',
  response: 'Observed response in the same run order as the design matrix.',
  subgroup_size: 'Consecutive observations per subgroup.',
  groups: 'One group label per measurement, in matching row order.',
  subject_ids: 'One immutable subject identifier per measurement.',
  within_levels: 'One within-subject condition label per measurement.',
  numeric_predictors: 'CSV table with immutable predictor IDs in the header and numeric rows below.',
  categorical_predictors: 'CSV table with immutable predictor IDs in the header and categorical rows below.',
  random_slope_predictors: 'CSV table with up to four numeric random-slope predictors.',
  interactions: 'JSON array of two-item predictor ID arrays, for example [["dose","batch"]].',
  columns: 'Select one or more numeric columns to analyze together.',
  histogram_bins: 'Optional server-side histogram bin count (for example 20).',
  shared_bins: 'Share common histogram edges across all summarized columns.',
  sample_a: 'First numeric distribution sample.',
  sample_b: 'Second numeric distribution sample.',
  x: 'Numeric predictor columns forming the design matrix.',
  X: 'Numeric predictor columns forming the design matrix.',
  y: 'Binary 0/1 outcome column aligned with the feature rows.',
  scores: 'Numeric ranking or model score aligned with binary labels.',
  matrix: 'Numeric columns included in principal component analysis.',
  distance_matrix: 'Square symmetric pairwise distance matrix columns.',
  rows: 'Select numeric objective columns for Pareto front ranking.',
  objectives: 'JSON array of {"key", "direction": "min"|"max", "weight"} entries.',
  times: 'Optional time coordinate column aligned with measurements.',
  standardize: 'Scale each feature to zero mean and unit variance before PCA.',
  sample_labels: 'Optional per-sample identifiers aligned with matrix rows.',
  group_labels: 'Optional per-sample group labels for coloring and 2D spread ellipses.',
  pair_labels: 'Optional per-pair identifiers aligned with Before and After measurements.',
  score_label: 'Optional display name for the primary score vector.',
  comparison_series: 'Optional mapping of up to 12 additional score vectors aligned with binary labels.',
  sampling_basis: 'Declared sampling structure (independent, paired, nested, time_series, weighted, or unknown).',
  event_mode: 'Event representation (binary, exclusive categories, or overlapping indicators).',
  unit_of_independence: 'Declared independent statistical unit used for uncertainty intervals.',
  states: 'Observed state label per observation in row order.',
  event_indicators: 'Mapping of event names to 0/1/null indicator vectors.',
  target_state: 'Primary state evaluated in binary mode or highlighted in contrasts.',
  contrasts: 'Planned right-minus-left group contrasts.',
}

const EXPANDED_TOOL_IDS = new Set([
  'inference.one_way_anova', 'inference.factorial_anova', 'inference.repeated_measures_anova',
  'inference.adjust_p_values', 'models.multiple_ols', 'models.linear_mixed_effects',
  'inference.mann_whitney_u', 'inference.wilcoxon_signed_rank', 'inference.kruskal_wallis',
  'inference.permutation_test', 'inference.bootstrap_interval', 'models.robust_linear',
])

function titleCase(value: string): string {
  return value
    .replaceAll('_', ' ')
    .replace(/\b\w/g, (character) => character.toUpperCase())
}

function finiteNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function numberArray(value: unknown): number[] {
  return Array.isArray(value)
    ? value.filter((item): item is number => typeof item === 'number' && Number.isFinite(item))
    : []
}

function objectValue(value: unknown): JsonObject {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as JsonObject)
    : {}
}

function displayNumber(value: unknown, digits = 4): string {
  const numeric = finiteNumber(value)
  if (numeric === null) return '—'
  const magnitude = Math.abs(numeric)
  if (magnitude !== 0 && (magnitude < 0.001 || magnitude >= 10000)) {
    return numeric.toExponential(3)
  }
  return numeric.toLocaleString(undefined, { maximumFractionDigits: digits })
}

export function initialRequestForTool(toolId: string, example: JsonObject): JsonObject {
  if (EXPANDED_TOOL_IDS.has(toolId)) return JSON.parse(JSON.stringify(example)) as JsonObject
  if (toolId === 'doe.generate_design') return JSON.parse(JSON.stringify(example)) as JsonObject
  if (toolId === 'inference.one_sample_t') return { values: [], ...(finiteNumber(example.alpha) !== null ? { alpha: example.alpha } : {}) }
  if (toolId === 'inference.paired_t') return { before: [], after: [], ...(finiteNumber(example.alpha) !== null ? { alpha: example.alpha } : {}) }
  if (toolId === 'inference.welch_t') return { group1: [], group2: [], ...(finiteNumber(example.alpha) !== null ? { alpha: example.alpha } : {}) }
  if (toolId === 'models.simple_ols') return { x_values: [], y_values: [] }
  if (toolId === 'doe.fit_quadratic_response_surface') return { design_rows: [], response: [] }
  if (toolId === 'quality.process_capability') {
    return { values: [], ...(finiteNumber(example.subgroup_size) !== null ? { subgroup_size: example.subgroup_size } : {}) }
  }
  if (toolId === 'quality.individuals_limits' || toolId === 'quality.individuals_capability') return { values: [] }
  return {}
}

export function parseNumericSeries(source: string): number[] {
  const tokens = source
    .trim()
    .split(/[\s,;]+/)
    .filter(Boolean)
  if (tokens.length === 0) throw new Error('Enter at least one number')
  return tokens.map((token, index) => {
    const value = Number(token)
    if (!Number.isFinite(value)) {
      throw new Error(`Value ${index + 1} (${token}) is not a finite number`)
    }
    return value
  })
}

function parseRows(source: string): { headers: string[] | null; rows: number[][] } {
  const lines = source
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
  if (lines.length === 0) throw new Error('Imported data is empty')
  const delimiter = lines.some((line) => line.includes('\t'))
    ? /\t/
    : lines.some((line) => line.includes(','))
      ? /,/
      : /\s+/
  const split = (line: string) => line.split(delimiter).map((cell) => cell.trim())
  const first = split(lines[0])
  const hasHeader = first.some((cell) => cell === '' || !Number.isFinite(Number(cell)))
  const headers = hasHeader ? first.map((cell, index) => cell || `Column ${index + 1}`) : null
  const dataLines = hasHeader ? lines.slice(1) : lines
  if (dataLines.length === 0) throw new Error('Imported data has a header but no rows')
  const width = first.length
  const rows = dataLines.map((line, rowIndex) => {
    const cells = split(line)
    if (cells.length !== width) {
      throw new Error(`Imported row ${rowIndex + 1} has ${cells.length} columns; expected ${width}`)
    }
    return cells.map((cell, columnIndex) => {
      const value = Number(cell)
      if (!Number.isFinite(value)) {
        throw new Error(
          `Imported row ${rowIndex + 1}, column ${columnIndex + 1} is not a finite number`,
        )
      }
      return value
    })
  })
  return { headers, rows }
}

export function requestFromDelimitedText(toolId: string, source: string): JsonObject {
  if (toolId === 'doe.generate_design') {
    throw new Error('DOE design generation does not accept imported observations')
  }
  const { headers, rows } = parseRows(source)
  if (toolId === 'doe.fit_quadratic_response_surface') {
    if (rows[0].length < 2) throw new Error('Response-surface data needs factors and a response')
    const factorNames = (headers ?? rows[0].map((_, index) => `X${index + 1}`)).slice(0, -1)
    if (new Set(factorNames).size !== factorNames.length) {
      throw new Error('Factor column names must be unique')
    }
    return {
      design_rows: rows.map((row) =>
        Object.fromEntries(factorNames.map((factor, index) => [factor, row[index]])),
      ),
      response: rows.map((row) => row.at(-1) as number),
    }
  }

  const pairs: Record<string, [string, string]> = {
    'inference.paired_t': ['before', 'after'],
    'inference.welch_t': ['group1', 'group2'],
    'models.simple_ols': ['x_values', 'y_values'],
  }
  const pair = pairs[toolId]
  if (pair) {
    if (rows[0].length < 2) throw new Error('This tool requires at least two numeric columns')
    const request: JsonObject = {
      [pair[0]]: rows.map((row) => row[0]),
      [pair[1]]: rows.map((row) => row[1]),
    }
    if (toolId.startsWith('inference.')) request.alpha = 0.05
    return request
  }

  const singleSeriesTools = new Set([
    'inference.one_sample_t',
    'quality.individuals_limits',
    'quality.individuals_capability',
    'quality.process_capability',
  ])
  if (!singleSeriesTools.has(toolId)) throw new Error(`No import mapping is defined for ${toolId}`)
  return { values: rows.map((row) => row[0]) }
}

function formatDesignRows(value: unknown): string {
  if (!Array.isArray(value) || value.length === 0) return ''
  const rows = value.map(objectValue)
  const headers = Object.keys(rows[0])
  return [headers.join(','), ...rows.map((row) => headers.map((header) => row[header]).join(','))].join(
    '\n',
  )
}

function formatJson(value: unknown): string {
  return value === undefined ? '' : JSON.stringify(value, null, 2)
}

function formatStringSeries(value: unknown): string {
  return Array.isArray(value) ? value.map(String).join('\n') : ''
}

function schemaPrimaryType(rawType?: string | string[]): string | undefined {
  if (typeof rawType === 'string') return rawType
  if (Array.isArray(rawType)) return rawType.find((item) => item !== 'null')
  return undefined
}

export function buildGuidedFields(
  _toolId: string,
  schema: RequestSchema,
  request: JsonObject,
): GuidedField[] {
  const required = new Set(Array.isArray(schema.required) ? schema.required.filter(String) : [])
  return Object.entries(schema.properties ?? {}).map(([key, property]) => {
    const propType = schemaPrimaryType(property.type)
    const itemType = schemaPrimaryType(property.items?.type)
    const options = Array.isArray(property.enum) ? property.enum.map(String) : []
    let kind: GuidedField['kind'] = 'text'
    let value: GuidedField['value'] =
      typeof request[key] === 'number'
        ? (request[key] as number)
        : typeof request[key] === 'string'
          ? (request[key] as string)
          : ''
    if (options.length > 0) {
      kind = 'select'
      value = typeof request[key] === 'string' ? request[key] : (options[0] ?? '')
    } else if (propType === 'number' || propType === 'integer') {
      kind = 'number'
    } else if (propType === 'boolean') {
      kind = 'boolean'
      value = typeof request[key] === 'boolean' ? String(request[key]) : 'false'
    } else if (propType === 'array' && (itemType === 'number' || itemType === 'integer')) {
      kind = 'numeric-series'
      value = numberArray(request[key]).join('\n')
    } else if (propType === 'array' && itemType === 'string') {
      kind = 'string-series'
      value = formatStringSeries(request[key])
    } else if (propType === 'array' && itemType === 'object' && property.items?.additionalProperties !== false) {
      kind = key === 'design_rows' ? 'design-table' : 'record-table'
      value = formatDesignRows(request[key])
    } else if (propType === 'array' || propType === 'object') {
      kind = 'json'
      value = formatJson(request[key])
    }
    return {
      key,
      label: FIELD_LABELS[key] ?? titleCase(key),
      kind,
      required: required.has(key),
      value,
      options,
      minimum: property.minimum ?? property.exclusiveMinimum,
      maximum: property.maximum ?? property.exclusiveMaximum,
      help: FIELD_HELP[key] ?? '',
      recordValueType:
        property.items?.additionalProperties && typeof property.items.additionalProperties === 'object'
          ? property.items.additionalProperties.type === 'string' ? 'string' : 'number'
          : undefined,
    }
  })
}

export function updateGuidedRequest(
  current: JsonObject,
  field: GuidedField,
  source: string,
): JsonObject {
  const next = { ...current }
  if (field.kind === 'number') {
    if (source.trim() === '') {
      delete next[field.key]
      return next
    }
    const value = Number(source)
    if (!Number.isFinite(value)) throw new Error(`${field.label} must be a finite number`)
    next[field.key] = value
    return next
  }
  if (field.kind === 'numeric-series') {
    if (!field.required && source.trim() === '') {
      delete next[field.key]
      return next
    }
    next[field.key] = parseNumericSeries(source)
    return next
  }
  if (field.kind === 'string-series') {
    if (!field.required && source.trim() === '') {
      delete next[field.key]
      return next
    }
    const values = source.split(/[\n,;\t]+/).map((item) => item.trim()).filter(Boolean)
    if (values.length === 0) throw new Error(`${field.label} requires at least one value`)
    next[field.key] = values
    return next
  }
  if (field.kind === 'boolean') {
    next[field.key] = source === 'true'
    return next
  }
  if (field.kind === 'design-table' || field.kind === 'record-table') {
    if (field.kind === 'record-table' && field.recordValueType === 'string') {
      const lines = source.split(/\r?\n/).map((line) => line.trim()).filter(Boolean)
      if (lines.length < 2) throw new Error(`${field.label} needs a header and at least one row`)
      const delimiter = lines[0].includes('\t') ? '\t' : ','
      const headers = lines[0].split(delimiter).map((item) => item.trim())
      if (headers.some((item) => !item) || new Set(headers).size !== headers.length) {
        throw new Error('Predictor column names must be non-empty and unique')
      }
      next[field.key] = lines.slice(1).map((line, index) => {
        const cells = line.split(delimiter).map((item) => item.trim())
        if (cells.length !== headers.length || cells.some((item) => !item)) {
          throw new Error(`Row ${index + 1} must provide every predictor value`)
        }
        return Object.fromEntries(headers.map((header, cell) => [header, cells[cell]]))
      })
      return next
    }
    const { headers, rows } = parseRows(source)
    const factorNames = headers ?? rows[0].map((_, index) => `X${index + 1}`)
    if (new Set(factorNames).size !== factorNames.length) {
      throw new Error('Factor column names must be unique')
    }
    next[field.key] = rows.map((row) =>
      Object.fromEntries(factorNames.map((factor, index) => [factor, row[index]])),
    )
    return next
  }
  if (field.kind === 'json') {
    if (!field.required && source.trim() === '') {
      delete next[field.key]
      return next
    }
    try {
      next[field.key] = JSON.parse(source) as unknown
    } catch {
      throw new Error(`${field.label} must be valid JSON`)
    }
    return next
  }
  if (!field.required && field.kind === 'text' && source.trim() === '') {
    delete next[field.key]
    return next
  }
  next[field.key] = source
  return next
}

function metric(
  label: string,
  value: unknown,
  tone: VisualizationMetric['tone'] = 'neutral',
  detail?: string,
): VisualizationMetric {
  return {
    label,
    value: typeof value === 'string' ? value : displayNumber(value),
    tone,
    ...(detail ? { detail } : {}),
  }
}

function warningsFrom(result: JsonObject): string[] {
  return Array.isArray(result.warnings) ? result.warnings.map(String) : []
}

function pairedConditions(request: JsonObject) {
  const a = String(request.before_label ?? '').trim()
  const b = String(request.after_label ?? '').trim()
  return a && b && a !== b ? { beforeLabel: a, afterLabel: b } : { beforeLabel: 'Before', afterLabel: 'After' }
}

function inferenceVisualization(
  toolId: string,
  request: JsonObject,
  result: JsonObject,
): VisualizationModel {
  const { beforeLabel, afterLabel } = pairedConditions(request)
  const significant = result.significant === true
  const estimates = objectValue(result.estimates)
  const groups: Array<{ label: string; values: number[]; mean?: number }> = []
  if (toolId === 'inference.one_sample_t') {
    groups.push({ label: 'Sample', values: numberArray(request.values), mean: finiteNumber(estimates.sample_mean) ?? undefined })
  } else if (toolId === 'inference.paired_t') {
    groups.push(
      { label: beforeLabel, values: numberArray(request.before), mean: finiteNumber(estimates.mean_before) ?? undefined },
      { label: afterLabel, values: numberArray(request.after), mean: finiteNumber(estimates.mean_after) ?? undefined },
    )
  } else {
    groups.push(
      { label: 'Group 1', values: numberArray(request.group1), mean: finiteNumber(estimates.mean_group1) ?? undefined },
      { label: 'Group 2', values: numberArray(request.group2), mean: finiteNumber(estimates.mean_group2) ?? undefined },
    )
  }
  const panels: VisualizationPanel[] = [
    {
      kind: 'distribution',
      title: 'Observed distributions and overlap',
      purpose: 'Shows every submitted measurement, group overlap, spread, and the API-reported mean; isolated points can expose outliers or skew hidden by a single p-value.',
      xLabel: 'Observed measurement',
      groups,
    },
    {
      kind: 'comparison',
      title: toolId === 'inference.paired_t' ? `${beforeLabel} and ${afterLabel} means` : 'Group mean comparison',
      purpose: 'Compares the estimated group locations and any reference mean. The current API does not return confidence intervals, so this panel must not be read as an uncertainty interval.',
      yLabel: 'Estimated mean',
      bars: groups.map((group) => ({ label: group.label, value: group.mean })),
      reference:
        toolId === 'inference.one_sample_t' ? finiteNumber(estimates.population_mean) : undefined,
    },
  ]
  if (toolId === 'inference.paired_t') {
    const before = numberArray(request.before)
    const after = numberArray(request.after)
    if (before.length > 0 && after.length > 0) {
      panels.push({
        kind: 'paired-lines', beforeLabel, afterLabel,
        title: 'Within-pair direction and magnitude',
        purpose: 'Connects measurements from the same experimental unit so direction, consistency, and unusually large pairwise changes remain visible instead of being collapsed into group means.',
        yLabel: 'Observed measurement',
        pairs: before.map((value, index) => ({ index: index + 1, before: value, after: after[index] })),
      })
    }
  }
  return {
    family: 'inference',
    title: significant ? 'Evidence of a difference' : 'No significant difference detected',
    subtitle: `Decision at α = ${displayNumber(result.alpha, 3)}. Interpret the p-value with the effect size and sample distribution.`,
    metrics: [
      metric('Decision', significant ? 'Significant' : 'Not significant', significant ? 'positive' : 'neutral'),
      metric('p-value', result.p_value),
      metric('Test statistic', result.statistic),
      metric('Effect size', result.effect_size),
    ],
    panels,
    notes: warningsFrom(result),
  }
}

function regressionVisualization(request: JsonObject, result: JsonObject): VisualizationModel {
  const xValues = numberArray(request.x_values)
  const yValues = numberArray(request.y_values)
  const fitted = numberArray(result.fitted)
  const residuals = numberArray(result.residuals)
  const panels: VisualizationPanel[] = []
  if (xValues.length > 0 && yValues.length === xValues.length) {
    panels.push({
      kind: 'scatter-fit',
      title: 'Observed response with fitted relationship',
      purpose: 'Checks whether the fitted linear trend follows the actual observations across the predictor range; large vertical gaps are model errors and sparse X coverage limits interpretation.',
      xLabel: 'Predictor (X)',
      yLabel: 'Observed response (Y)',
      observed: xValues.map((x, index) => ({ x, y: yValues[index] })),
      fitted: fitted.length === xValues.length ? xValues.map((x, index) => ({ x, y: fitted[index] })) : [],
    })
  }
  if (residuals.length > 0) {
    const hasFitted = fitted.length === residuals.length
    panels.push({
      kind: 'residuals',
      title: hasFitted ? 'Residuals versus fitted response' : 'Residuals by observation order',
      purpose: 'Tests model adequacy: residuals should form an unstructured cloud around zero. Curvature, funnels, or isolated residuals indicate nonlinearity, unequal variance, or influential observations.',
      xLabel: hasFitted ? 'Fitted response' : 'Observation',
      yLabel: 'Residual (observed − fitted)',
      points: residuals.map((y, index) => ({ x: hasFitted ? fitted[index] : index + 1, y, index: index + 1 })),
      referenceLines: [{ axis: 'y', value: 0, label: 'Zero residual' }],
    })
  }
  return {
    family: 'regression',
    title: 'Linear model fit',
    subtitle: `ŷ = ${displayNumber(result.intercept)} + ${displayNumber(result.slope)}x`,
    metrics: [
      ...(finiteNumber(result.r_squared) !== null ? [metric('R²', result.r_squared, 'positive')] : []),
      ...(finiteNumber(result.adjusted_r_squared) !== null ? [metric('Adjusted R²', result.adjusted_r_squared)] : []),
      metric('Intercept', result.intercept),
      metric('Slope', result.slope),
      ...(finiteNumber(result.slope_standard_error) !== null ? [metric('Slope SE', result.slope_standard_error, 'neutral', 'Uncertainty of the slope estimate')] : []),
      ...(finiteNumber(result.slope_p_value) !== null ? [metric('Slope p-value', result.slope_p_value)] : []),
    ],
    panels,
    notes: warningsFrom(result),
  }
}

function controlVisualization(request: JsonObject, result: JsonObject): VisualizationModel {
  const values = numberArray(request.values)
  const violationIndexes = new Set<number>()
  if (Array.isArray(result.violations)) {
    result.violations.forEach((violation) => {
      if (typeof violation === 'number') violationIndexes.add(violation)
      const index = finiteNumber(objectValue(violation).index)
      if (index !== null) violationIndexes.add(index)
    })
  }
  return {
    family: 'control',
    title: violationIndexes.size > 0 ? 'Control-limit violations detected' : 'No control-limit violations',
    subtitle: 'Individuals chart in acquisition order. Limits come from the executed statistical method.',
    metrics: [
      metric('Center line', result.center_line),
      metric('Upper limit', result.upper_limit),
      metric('Lower limit', result.lower_limit),
      metric('Sample σ', result.sample_sigma),
    ],
    panels: values.length > 0 ? [
      {
        kind: 'control-chart',
        title: 'Individuals chart in acquisition order',
        purpose: 'Separates common-cause variation from special-cause signals. Red points cross statistical control limits; these limits describe process stability and are not specification limits.',
        xLabel: 'Observation order',
        yLabel: 'Measured value',
        points: values.map((value, index) => ({
          x: index + 1,
          y: value,
          flagged:
            violationIndexes.has(index) ||
            violationIndexes.has(index + 1) ||
            (finiteNumber(result.upper_limit) !== null && value > (result.upper_limit as number)) ||
            (finiteNumber(result.lower_limit) !== null && value < (result.lower_limit as number)),
        })),
        referenceLines: [
          { axis: 'y', value: result.upper_limit, label: 'UCL' },
          { axis: 'y', value: result.center_line, label: 'Center' },
          { axis: 'y', value: result.lower_limit, label: 'LCL' },
        ],
      },
    ] : [],
    notes: warningsFrom(result),
  }
}

function capabilityVisualization(request: JsonObject, result: JsonObject): VisualizationModel {
  const capable = result.is_capable === true
  const centered = result.is_centered === true
  const values = numberArray(request.values)
  return {
    family: 'capability',
    title: capable ? 'Process meets the capability criterion' : 'Process is not capable',
    subtitle: centered ? 'The process is centered within the specification window.' : 'Centering needs attention.',
    metrics: [
      metric('Cp', result.cp, capable ? 'positive' : 'warning'),
      metric('Cpk', result.cpk, capable ? 'positive' : 'warning'),
      metric('Pp', result.pp),
      metric('Ppk', result.ppk),
      metric('Estimated PPM', result.ppm_total),
    ],
    panels: [
      {
        kind: 'capability-strip',
        title: 'Process location inside the specification window',
        purpose: 'Shows where each observation and the process mean fall relative to LSL, target, and USL. Specification limits come from requirements; capability indices summarize estimated process spread against them.',
        xLabel: 'Measured value',
        lower: request.lower_specification,
        upper: request.upper_specification,
        target: request.target ?? result.target,
        mean: result.mean,
        values,
      },
      {
        kind: 'distribution',
        title: 'Observed spread against specification limits',
        purpose: 'Displays every submitted measurement against LSL, target, and USL to reveal centering, clustering, outliers, and observed nonconformance that aggregate Cp/Cpk values can hide.',
        xLabel: 'Measured value',
        groups: [{ label: 'Measurements', values, mean: result.mean }],
        referenceLines: [
          { value: request.lower_specification, label: 'LSL' },
          { value: request.target ?? result.target, label: 'Target' },
          { value: request.upper_specification, label: 'USL' },
        ],
      },
    ],
    notes: warningsFrom(result),
  }
}

function designVisualization(request: JsonObject, result: JsonObject): VisualizationModel {
  const names = Array.isArray(result.factor_names) ? result.factor_names.map(String) : []
  const matrix = Array.isArray(result.matrix)
    ? result.matrix.map((row) => numberArray(row))
    : []
  return {
    family: 'design',
    title: `${titleCase(String(result.design_type ?? request.design_type ?? 'DOE'))} design`,
    subtitle: `${matrix.length} runs across ${names.length} factors, generated by ${String(result.method ?? 'the registered engine')}.`,
    metrics: [
      metric('Runs', matrix.length),
      metric('Factors', names.length),
      metric('Center points', request.center_points ?? result.requested_center_points ?? 0),
      metric('Generator', String(result.method ?? '—')),
    ],
    panels: [
      {
        kind: 'design-matrix',
        title: 'Exact coded run matrix',
        purpose: 'Lists the generated factor settings in run order so the design can be executed, audited, randomized externally if required, and exported without inferring values from a picture.',
        factorNames: names,
        matrix,
      },
      {
        kind: 'factor-space',
        title: names.length >= 2 ? `${names[0]} × ${names[1]} design coverage` : 'Factor-level coverage',
        purpose: 'Checks whether planned runs cover corners, edges, and center points of the selected factor space; overlapping points represent replication rather than missing runs.',
        xLabel: names[0] ?? 'Factor',
        yLabel: names[1] ?? 'Run order',
        points: matrix.map((row, index) => ({ x: row[0], y: names.length >= 2 ? row[1] : index + 1, run: index + 1 })),
      },
    ],
    notes: warningsFrom(result),
  }
}

function responseSurfaceVisualization(request: JsonObject, result: JsonObject): VisualizationModel {
  const rows = Array.isArray(request.design_rows) ? request.design_rows.map(objectValue) : []
  const response = numberArray(request.response)
  const fitted = numberArray(result.fitted)
  const residuals = numberArray(result.residuals)
  const coefficients = objectValue(result.coefficients)
  const pValues = objectValue(result.p_values)
  const factors = rows[0] ? Object.keys(rows[0]) : []
  const panels: VisualizationPanel[] = []
  if (factors.length === 2) {
    const [xFactor, yFactor] = factors
    const steps = 21
    const cells: Array<{ x: number; y: number; value: number }> = []
    for (let yIndex = 0; yIndex < steps; yIndex += 1) {
      const y = -1 + (2 * yIndex) / (steps - 1)
      for (let xIndex = 0; xIndex < steps; xIndex += 1) {
        const x = -1 + (2 * xIndex) / (steps - 1)
        const predicted =
          (finiteNumber(coefficients.Intercept) ?? 0) +
          (finiteNumber(coefficients[xFactor]) ?? 0) * x +
          (finiteNumber(coefficients[yFactor]) ?? 0) * y +
          (finiteNumber(coefficients[`${xFactor}^2`]) ?? 0) * x * x +
          (finiteNumber(coefficients[`${yFactor}^2`]) ?? 0) * y * y +
          (finiteNumber(coefficients[`${xFactor}:${yFactor}`]) ??
            finiteNumber(coefficients[`${yFactor}:${xFactor}`]) ??
            0) *
            x *
            y
        cells.push({ x, y, value: predicted })
      }
    }
    panels.push({
      kind: 'surface-map',
      title: `Predicted response over ${xFactor} × ${yFactor}`,
      purpose: 'Maps the model-predicted response across the coded design region. Color encodes predicted response, outlined circles are actual runs, and the cross marks the stationary point only when it lies inside the plotted region.',
      xLabel: `${xFactor} (coded level)`,
      yLabel: `${yFactor} (coded level)`,
      xFactor,
      yFactor,
      responseLabel: 'Predicted response',
      cells,
      observed: rows.map((row, index) => ({ x: row[xFactor], y: row[yFactor], value: response[index] })),
      stationaryPoint: result.stationary_point,
      stationaryPointStatus: result.stationary_point_status,
    })
  }
  if (response.length > 0 && fitted.length === response.length) {
    panels.push({
      kind: 'observed-fitted',
      title: 'Observed versus fitted response',
      purpose: 'Checks overall predictive agreement. Runs near the diagonal are reproduced well; systematic offsets or isolated points reveal lack of fit that R² alone can conceal.',
      xLabel: 'Observed response',
      yLabel: 'Fitted response',
      points: response.map((observed, index) => ({ observed, fitted: fitted[index], run: index + 1 })),
    })
  }
  if (residuals.length > 0) {
    panels.push({
      kind: 'residuals',
      title: 'Residuals by experimental run',
      purpose: 'Checks run-order structure and unequal error. Residuals should vary without trend around zero; sequences, curvature, or extreme runs require investigation before optimization.',
      xLabel: 'Experimental run',
      yLabel: 'Residual (observed − fitted)',
      points: residuals.map((value, index) => ({ x: index + 1, y: value, index: index + 1 })),
      referenceLines: [{ axis: 'y', value: 0, label: 'Zero residual' }],
    })
  }
  if (Object.keys(coefficients).length > 0) {
    panels.push({
      kind: 'coefficient-bars',
      title: 'Signed model effects',
      purpose: 'Shows direction and magnitude of fitted linear, quadratic, and interaction terms. Highlighting indicates p < 0.05 from the API, not practical importance or causal proof.',
      xLabel: 'Coefficient estimate',
      bars: Object.entries(coefficients).map(([label, value]) => ({
        label,
        value,
        pValue: pValues[label],
        significant: finiteNumber(pValues[label]) !== null && (pValues[label] as number) < 0.05,
      })),
    })
  }
  return {
    family: 'response-surface',
    title: 'Quadratic response-surface model',
    subtitle: `Stationary point: ${String(result.stationary_point_status ?? 'not reported')}.`,
    metrics: [
      metric('R²', result.r_squared, 'positive'),
      metric('Adjusted R²', result.adjusted_r_squared),
      metric('AIC', result.aic),
      metric('Predicted optimum', result.predicted_at_stationary_point),
    ],
    panels,
    notes: warningsFrom(result),
  }
}

function csvCell(value: unknown): string {
  if (value === null || value === undefined) return ''
  const text = typeof value === 'number' && Number.isFinite(value) ? String(value) : String(value)
  return /[",\n\r]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text
}

function csvTable(headers: string[], rows: unknown[][]): string {
  return `${[headers, ...rows].map((row) => row.map(csvCell).join(',')).join('\n')}\n`
}

function extractResult(executionResponse: unknown): JsonObject {
  const response = objectValue(executionResponse)
  const nested = response.result
  if (nested !== null && typeof nested === 'object' && !Array.isArray(nested)) {
    return nested as JsonObject
  }
  return response
}

function scalePct(val: number | null): number | null {
  if (val === null) return null
  const scaled = val * 100
  return scaled === 0 ? 0 : Number(scaled.toPrecision(12))
}

function formatPercent(value: unknown, digits = 1): string {
  const num = finiteNumber(value)
  if (num === null) return '—'
  return `${(num * 100).toFixed(digits)}%`
}

export function buildAnalysisCsv(
  toolId: string,
  request: JsonObject,
  executionResponse: unknown,
): string {
  const result = extractResult(executionResponse)
  if (toolId === 'descriptive.summary') {
    const columns = objectValue(result.columns)
    const keys = Array.isArray(result.keys) ? result.keys.map(String) : Object.keys(columns)
    return csvTable(
      ['column', 'count', 'missing_count', 'mean', 'median', 'std', 'q1', 'q3', 'iqr', 'min', 'max'],
      keys.map((key) => {
        const col = objectValue(columns[key])
        return [
          key,
          col.count,
          col.missing_count ?? col.missing,
          col.mean,
          col.median,
          col.std,
          col.q1,
          col.q3,
          col.iqr,
          col.min,
          col.max,
        ]
      }),
    )
  }
  if (toolId === 'descriptive.state_occupancy') {
    const samplingBasis = String(result.sampling_basis ?? '')
    const eventMode = String(result.event_mode ?? '')
    const unitOfIndep = String(result.unit_of_independence ?? '')
    const groups = Array.isArray(result.groups) ? result.groups.map(objectValue) : []
    const contrasts = Array.isArray(result.contrasts) ? result.contrasts.map(objectValue) : []
    const rows: unknown[][] = []
    for (const grp of groups) {
      const groupName = String(grp.group ?? '')
      const support = objectValue(grp.support)
      const weighting = grp.weighting && typeof grp.weighting === 'object' ? objectValue(grp.weighting) : null
      const concentrationCount = weighting ? finiteNumber(weighting.concentration_count) : null
      const states = Array.isArray(grp.states) ? grp.states.map(objectValue) : []
      for (const st of states) {
        const frac = finiteNumber(st.fraction)
        const interval = objectValue(st.interval)
        const ciLow = finiteNumber(interval.low)
        const ciHigh = finiteNumber(interval.high)
        rows.push([
          'occupancy',
          groupName,
          String(st.state ?? ''),
          '',
          '',
          samplingBasis,
          eventMode,
          String(interval.independent_unit ?? support.independent_unit ?? unitOfIndep),
          frac,
          scalePct(frac),
          '%',
          ciLow,
          ciHigh,
          scalePct(ciLow),
          scalePct(ciHigh),
          finiteNumber(interval.coverage) ?? finiteNumber(result.coverage),
          interval.method ?? '',
          interval.scope ?? '',
          finiteNumber(interval.unit_count) ?? finiteNumber(support.independent_unit_count),
          finiteNumber(st.positive_count),
          finiteNumber(st.negative_count),
          finiteNumber(st.eligible_count),
          finiteNumber(st.excluded_count),
          finiteNumber(st.numerator_mass),
          finiteNumber(st.denominator_mass),
          concentrationCount,
          st.unavailable_reason ?? '',
          interval.unavailable_reason ?? '',
        ])
      }
    }
    for (const contrast of contrasts) {
      const diff = finiteNumber(contrast.difference)
      const interval = objectValue(contrast.interval)
      const ciLow = finiteNumber(interval.low)
      const ciHigh = finiteNumber(interval.high)
      rows.push([
        'contrast',
        String(contrast.label ?? `${String(contrast.right_group ?? '')} - ${String(contrast.left_group ?? '')}`),
        String(contrast.state ?? ''),
        String(contrast.left_group ?? ''),
        String(contrast.right_group ?? ''),
        samplingBasis,
        eventMode,
        String(interval.independent_unit ?? unitOfIndep),
        diff,
        scalePct(diff),
        'pp',
        ciLow,
        ciHigh,
        scalePct(ciLow),
        scalePct(ciHigh),
        finiteNumber(interval.coverage) ?? finiteNumber(result.coverage),
        interval.method ?? '',
        interval.scope ?? 'contrast',
        finiteNumber(interval.unit_count),
        null,
        null,
        null,
        null,
        null,
        null,
        null,
        contrast.unavailable_reason ?? '',
        interval.unavailable_reason ?? '',
      ])
    }
    return csvTable(
      [
        'record_type',
        'group_or_contrast',
        'state',
        'left_group',
        'right_group',
        'sampling_basis',
        'event_mode',
        'unit_of_independence',
        'fraction_or_difference',
        'value_pct_or_pp',
        'unit',
        'ci_low',
        'ci_high',
        'ci_low_pct_or_pp',
        'ci_high_pct_or_pp',
        'coverage',
        'interval_method',
        'interval_scope',
        'independent_unit_count',
        'positive_count',
        'negative_count',
        'eligible_count',
        'excluded_count',
        'numerator_mass',
        'denominator_mass',
        'concentration_count',
        'unavailable_reason',
        'interval_unavailable_reason',
      ],
      rows,
    )
  }
  if (toolId === 'descriptive.hierarchical_summary') {
    const seriesResults = objectValue(result.series_results)
    const seriesKeys = Array.isArray(result.series_keys) ? result.series_keys.map(String) : []
    if (seriesKeys.length > 0) {
      const rows: unknown[][] = []
      for (const sKey of seriesKeys) {
        const sRes = objectValue(seriesResults[sKey])
        const strata = objectValue(sRes.strata)
        for (const [stratumKey, rawStratum] of Object.entries(strata)) {
          const stratum = objectValue(rawStratum)
          const range = Array.isArray(stratum.range) ? stratum.range : []
          rows.push([sKey, stratumKey, stratum.valid_count, stratum.expected_count, stratum.mean, stratum.median, stratum.variance, range[0], range[1]])
        }
      }
      return csvTable(['series', 'stratum', 'valid_count', 'expected_count', 'mean', 'median', 'variance', 'min', 'max'], rows)
    }
    const strata = objectValue(result.strata)
    const outerKeys = Array.isArray(result.outer_keys) ? result.outer_keys.map(String) : Object.keys(strata)
    return csvTable(
      ['stratum', 'valid_count', 'expected_count', 'mean', 'median', 'variance', 'min', 'max'],
      outerKeys.map((key) => {
        const stratum = objectValue(strata[key])
        const range = Array.isArray(stratum.range) ? stratum.range : []
        return [key, stratum.valid_count, stratum.expected_count, stratum.mean, stratum.median, stratum.variance, range[0], range[1]]
      }),
    )
  }
  if (toolId === 'inference.correlation_matrix') {
    const pairs = Array.isArray(result.pairs) ? result.pairs.map(objectValue) : []
    return csvTable(
      ['var_a', 'var_b', 'statistic', 'p_value', 'adjusted_p_value', 'ci_low', 'ci_high', 'significant'],
      pairs.map((pair) => [
        pair.var_a, pair.var_b, pair.statistic, pair.p_value, pair.adjusted_p_value, pair.ci_low, pair.ci_high, pair.significant,
      ]),
    )
  }
  if (toolId === 'inference.distribution_comparison') {
    const edges = numberArray(result.histogram_edges)
    const histA = numberArray(result.histogram_a)
    const histB = numberArray(result.histogram_b)
    if (edges.length >= 2 && histA.length === edges.length - 1 && histB.length === edges.length - 1) {
      return csvTable(
        ['bin_start', 'bin_end', 'count_a', 'count_b'],
        histA.map((countA, index) => [edges[index], edges[index + 1], countA, histB[index]]),
      )
    }
    return csvTable(
      ['metric', 'value'],
      [
        ['mode', result.mode],
        ['ks_statistic', result.ks_statistic],
        ['ks_p_value', result.ks_p_value],
        ['wasserstein_distance', result.wasserstein_distance],
        ['energy_distance', result.energy_distance],
        ['js_divergence', result.js_divergence],
        ['js_distance', result.js_distance],
        ['kl_a_to_b', result.kl_a_to_b],
        ['total_variation_distance', result.total_variation_distance],
      ].filter(([, value]) => value !== undefined),
    )
  }
  if (
    toolId === 'inference.binomial_exact'
    || toolId === 'inference.hypergeometric_enrichment'
    || toolId === 'inference.two_proportion_test'
  ) {
    return csvTable(
      ['metric', 'value'],
      Object.entries(result).filter(([, value]) => typeof value !== 'object' || value === null),
    )
  }
  if (toolId === 'models.logistic_regression') {
    const coefficients = Array.isArray(result.coefficients) ? result.coefficients.map(objectValue) : []
    return csvTable(
      ['name', 'estimate', 'std_error', 'z_statistic', 'p_value', 'ci_low', 'ci_high', 'odds_ratio', 'or_ci_low', 'or_ci_high'],
      coefficients.map((row) => [
        row.name, row.estimate, row.std_error, row.z_statistic, row.p_value, row.ci_low, row.ci_high, row.odds_ratio, row.or_ci_low, row.or_ci_high,
      ]),
    )
  }
  if (toolId === 'multivariate.distance_clustering') {
    const labels = Array.isArray(result.labels) ? result.labels : []
    const coords = Array.isArray(result.mds_coordinates) ? result.mds_coordinates : []
    const clusters = Array.isArray(result.clusters) ? result.clusters.map(objectValue) : []
    const medoids = new Set(clusters.map((cluster) => finiteNumber(cluster.medoid_index)).filter((v): v is number => v !== null))
    return csvTable(
      ['item_index', 'cluster_label', 'is_medoid', 'mds_1', 'mds_2'],
      labels.map((label, index) => {
        const point = Array.isArray(coords[index]) ? numberArray(coords[index]) : []
        return [index, label, medoids.has(index), point[0], point[1]]
      }),
    )
  }
  if (toolId === 'multivariate.pca') {
    const ev = numberArray(result.explained_variance)
    const evr = numberArray(result.explained_variance_ratio)
    const cum = numberArray(result.cumulative_explained_variance_ratio)
    const sv = numberArray(result.singular_values)
    return csvTable(
      ['component', 'explained_variance', 'explained_variance_ratio', 'cumulative_explained_variance_ratio', 'singular_value'],
      evr.map((ratio, index) => [`PC${index + 1}`, ev[index], ratio, cum[index], sv[index]]),
    )
  }
  if (toolId === 'ranking.classification_metrics') {
    const ef = Array.isArray(result.enrichment_factors) ? result.enrichment_factors.map(objectValue) : []
    if (ef.length > 0) {
      return csvTable(
        ['fraction', 'top_n', 'hits', 'enrichment_factor', 'recall'],
        ef.map((row) => [row.fraction, row.top_n, row.hits, row.ef, row.recall]),
      )
    }
    const topK = Array.isArray(result.top_k_metrics) ? result.top_k_metrics.map(objectValue) : []
    if (topK.length > 0) {
      return csvTable(
        ['k', 'effective_k', 'hits', 'precision', 'recall'],
        topK.map((row) => [row.k, row.effective_k, row.hits, row.precision, row.recall]),
      )
    }
    return csvTable(['metric', 'value'], [
      ['roc_auc', result.roc_auc],
      ['roc_auc_ci_low', result.roc_auc_ci_low],
      ['roc_auc_ci_high', result.roc_auc_ci_high],
      ['pr_auc', result.pr_auc],
      ['youden_j', result.youden_j],
      ['youden_threshold', result.youden_threshold],
    ])
  }
  if (toolId === 'ranking.pareto_front') {
    const plotPoints = Array.isArray(result.plot_points) ? result.plot_points.map(objectValue) : []
    if (plotPoints.length > 0 && !Array.isArray(result.is_pareto_front)) {
      const keys = Object.keys(plotPoints[0])
      return csvTable(keys, plotPoints.map((row) => keys.map((key) => row[key])))
    }
    const isFront = Array.isArray(result.is_pareto_front) ? result.is_pareto_front : []
    const ranks = Array.isArray(result.front_ranks) ? result.front_ranks : []
    const crowding = Array.isArray(result.crowding_distances) ? result.crowding_distances : []
    const desirability = Array.isArray(result.desirability_scores) ? result.desirability_scores : []
    const limit = Math.min(isFront.length, 5000)
    return csvTable(
      ['row_index', 'is_pareto_front', 'front_rank', 'crowding_distance', 'desirability_score'],
      Array.from({ length: limit }, (_, index) => [index, isFront[index], ranks[index], crowding[index], desirability[index]]),
    )
  }
  if (toolId === 'timeseries.convergence_diagnostics') {
    const blockCurve = Array.isArray(result.block_curve) ? result.block_curve.map(objectValue) : []
    if (blockCurve.length > 0) {
      return csvTable(
        ['block_size', 'n_blocks', 'block_sem', 'sem_error'],
        blockCurve.map((row) => [row.block_size, row.n_blocks, row.block_sem, row.sem_error]),
      )
    }
    const acf = numberArray(result.acf_lags)
    return csvTable(['lag', 'acf'], acf.map((value, index) => [index, value]))
  }
  if (toolId === 'models.simple_ols') {
    const x = numberArray(request.x_values)
    const y = numberArray(request.y_values)
    const fitted = numberArray(result.fitted)
    const residuals = numberArray(result.residuals)
    if (x.length > 0) {
      return csvTable(
        ['index', 'x', 'y', 'fitted', 'residual'],
        x.map((value, index) => [index + 1, value, y[index], fitted[index], residuals[index]]),
      )
    }
    return csvTable(['key', 'value'], Object.entries(result))
  }
  if (toolId === 'quality.individuals_limits') {
    const values = numberArray(request.values)
    if (values.length === 0) return csvTable(['key', 'value'], Object.entries(result))
    const violations = new Set<number>()
    if (Array.isArray(result.violations)) {
      result.violations.forEach((violation) => {
        if (typeof violation === 'number') violations.add(violation)
        const index = finiteNumber(objectValue(violation).index)
        if (index !== null) violations.add(index)
      })
    }
    return csvTable(
      ['index', 'value', 'center_line', 'upper_limit', 'lower_limit', 'flagged'],
      values.map((value, index) => [
        index + 1,
        value,
        result.center_line,
        result.upper_limit,
        result.lower_limit,
        violations.has(index) ||
          violations.has(index + 1) ||
          (finiteNumber(result.upper_limit) !== null && value > (result.upper_limit as number)) ||
          (finiteNumber(result.lower_limit) !== null && value < (result.lower_limit as number)),
      ]),
    )
  }
  if (toolId.endsWith('_capability')) {
    const values = numberArray(request.values)
    if (values.length === 0) return csvTable(['key', 'value'], Object.entries(result))
    return csvTable(
      ['index', 'value', 'mean', 'lower_specification', 'target', 'upper_specification'],
      values.map((value, index) => [
        index + 1,
        value,
        result.mean,
        request.lower_specification,
        request.target ?? result.target,
        request.upper_specification,
      ]),
    )
  }
  if (toolId === 'doe.generate_design') {
    const names = Array.isArray(result.factor_names) ? result.factor_names.map(String) : []
    const matrix = Array.isArray(result.matrix) ? result.matrix.map((row) => numberArray(row)) : []
    return csvTable(['run', ...names], matrix.map((row, index) => [index + 1, ...row]))
  }
  if (toolId === 'doe.fit_quadratic_response_surface') {
    const designRows = Array.isArray(request.design_rows) ? request.design_rows.map(objectValue) : []
    if (designRows.length === 0) return csvTable(['key', 'value'], Object.entries(result))
    const factors = designRows[0] ? Object.keys(designRows[0]) : []
    const response = numberArray(request.response)
    const fitted = numberArray(result.fitted)
    const residuals = numberArray(result.residuals)
    return csvTable(
      ['run', ...factors, 'response', 'fitted', 'residual'],
      designRows.map((row, index) => [
        index + 1,
        ...factors.map((factor) => row[factor]),
        response[index],
        fitted[index],
        residuals[index],
      ]),
    )
  }
  if (toolId === 'inference.factorial_anova') {
    const table = Array.isArray(result.anova_table) ? result.anova_table.map(objectValue) : []
    if (table.length > 0) {
      return csvTable(
        ['term', 'degrees_of_freedom', 'sum_of_squares', 'mean_square', 'f_statistic', 'p_value', 'partial_eta_squared', 'reject'],
        table.map((row) => [
          row.term,
          row.degrees_of_freedom,
          row.sum_of_squares,
          row.mean_square,
          row.f_statistic,
          row.p_value,
          row.partial_eta_squared,
          row.reject,
        ]),
      )
    }
  }
  if (toolId === 'inference.wilcoxon_signed_rank') {
    const plotPairs = Array.isArray(result.plot_pairs) ? result.plot_pairs.map(objectValue) : []
    if (plotPairs.length > 0) {
      return csvTable(
        ['label', 'before', 'after', 'delta_after_minus_before'],
        plotPairs.map((pair) => [pair.label, pair.before, pair.after, pair.delta]),
      )
    }
    const before = numberArray(request.before)
    const after = numberArray(request.after)
    if (before.length > 0 && before.length === after.length) {
      return csvTable(
        ['pair', 'before', 'after', 'delta_after_minus_before'],
        before.map((value, index) => [index + 1, value, after[index], after[index] - value]),
      )
    }
  }
  if (toolId === 'inference.paired_t') {
    const before = numberArray(request.before)
    const after = numberArray(request.after)
    if (before.length === 0) return csvTable(['key', 'value'], Object.entries(result))
    return csvTable(
      ['pair', 'before', 'after', 'difference'],
      before.map((value, index) => [index + 1, value, after[index], after[index] - value]),
    )
  }
  if (toolId === 'inference.welch_t') {
    const group1 = numberArray(request.group1)
    const group2 = numberArray(request.group2)
    const length = Math.max(group1.length, group2.length)
    if (length === 0) return csvTable(['key', 'value'], Object.entries(result))
    return csvTable(
      ['index', 'group1', 'group2'],
      Array.from({ length }, (_, index) => [index + 1, group1[index], group2[index]]),
    )
  }
  if (toolId === 'inference.one_sample_t') {
    const values = numberArray(request.values)
    if (values.length === 0) return csvTable(['key', 'value'], Object.entries(result))
    return csvTable(
      ['index', 'value', 'population_mean'],
      values.map((value, index) => [index + 1, value, request.population_mean]),
    )
  }
  return csvTable(['key', 'value'], Object.entries(result))
}

const LEGACY_INFERENCE_IDS = new Set([
  'inference.one_sample_t', 'inference.paired_t', 'inference.welch_t',
])

function factorialTermLabel(term: string): string {
  if (term === 'factor_a') return 'Factor A'
  if (term === 'factor_b') return 'Factor B'
  if (term === 'factor_a:factor_b') return 'Factor A × Factor B'
  if (term === 'residual') return 'Residual'
  return titleCase(term)
}

function factorialAnovaVisualization(result: JsonObject): VisualizationModel {
  const anovaTable = Array.isArray(result.anova_table) ? result.anova_table.map(objectValue) : []
  const cellSummaries = Array.isArray(result.cell_summaries) ? result.cell_summaries.map(objectValue) : []
  const marginalSummaries = Array.isArray(result.marginal_summaries) ? result.marginal_summaries.map(objectValue) : []
  const cells = cellSummaries
    .map((cell) => ({
      factorA: String(cell.factor_a_level ?? ''),
      factorB: String(cell.factor_b_level ?? ''),
      n: finiteNumber(cell.n) ?? 0,
      mean: finiteNumber(cell.mean),
      std: finiteNumber(cell.std),
      se: finiteNumber(cell.se),
    }))
    .filter(
      (cell): cell is {
        factorA: string
        factorB: string
        n: number
        mean: number
        std: number | null
        se: number | null
      } => cell.factorA.length > 0 && cell.factorB.length > 0 && cell.mean !== null,
    )
  const marginals = marginalSummaries
    .map((item) => ({
      factor: String(item.factor ?? ''),
      level: String(item.level ?? ''),
      n: finiteNumber(item.n) ?? 0,
      mean: finiteNumber(item.mean),
      std: finiteNumber(item.std),
      se: finiteNumber(item.se),
    }))
    .filter(
      (item): item is {
        factor: string
        level: string
        n: number
        mean: number
        std: number | null
        se: number | null
      } => item.factor.length > 0 && item.level.length > 0 && item.mean !== null,
    )
  const factorALevels = Array.isArray(result.factor_a_levels) && result.factor_a_levels.length > 0
    ? result.factor_a_levels.map(String)
    : [...new Set(cells.map((cell) => cell.factorA))]
  const factorBLevels = Array.isArray(result.factor_b_levels) && result.factor_b_levels.length > 0
    ? result.factor_b_levels.map(String)
    : [...new Set(cells.map((cell) => cell.factorB))]

  const panels: VisualizationPanel[] = []
  if (cells.length > 0 && factorALevels.length > 0 && factorBLevels.length > 0) {
    panels.push({
      kind: 'factorial-heatmap',
      title: 'Cell means heatmap (Factor A × Factor B)',
      purpose: 'Visualizes observed cell means annotated with sample SD and replicate counts across every Factor A by Factor B combination to highlight main shifts and non-additive cell structure.',
      xLabel: 'Factor B',
      yLabel: 'Factor A',
      factorALevels,
      factorBLevels,
      cells,
    })
    panels.push({
      kind: 'interaction-plot',
      title: 'Interaction profile (Factor A across Factor B)',
      purpose: 'Traces cell mean profiles for each Factor A level across Factor B levels with ± SE error bars; diverging or crossing trajectories indicate interaction between factors.',
      xLabel: 'Factor B',
      yLabel: 'Cell mean (± SE)',
      factorALevels,
      factorBLevels,
      cells,
      marginals,
    })
  }
  if (anovaTable.length > 0) {
    panels.push({
      kind: 'summary-table',
      title: 'Two-factor ANOVA decomposition',
      purpose: 'Reports exact degrees of freedom, sums of squares, mean squares, F statistics, p-values, partial η², and significance calls for main effects, interaction, and residual error.',
      columns: ['Term', 'df', 'Sum of squares', 'Mean square', 'F', 'p-value', 'Partial η²', 'Significant'],
      rows: anovaTable.map((row) => [
        factorialTermLabel(String(row.term ?? '')),
        finiteNumber(row.degrees_of_freedom),
        finiteNumber(row.sum_of_squares),
        finiteNumber(row.mean_square),
        finiteNumber(row.f_statistic),
        finiteNumber(row.p_value),
        finiteNumber(row.partial_eta_squared),
        typeof row.reject === 'boolean' ? (row.reject ? 'Yes' : 'No') : '—',
      ]),
    })
  }

  const effectRows = anovaTable.filter((row) => String(row.term ?? '') !== 'residual')
  const interactionRow = effectRows.find((row) => String(row.term ?? '') === 'factor_a:factor_b')
  const anySignificant = effectRows.some((row) => row.reject === true)
  const interactionSignificant = interactionRow?.reject === true
  const metrics: VisualizationMetric[] = effectRows.map((row) => {
    const term = String(row.term ?? '')
    const label = term === 'factor_a:factor_b' ? 'Interaction F' : `${factorialTermLabel(term)} F`
    const pVal = finiteNumber(row.p_value)
    const eta = finiteNumber(row.partial_eta_squared)
    const detailParts: string[] = []
    if (pVal !== null) detailParts.push(`p = ${displayNumber(pVal, 4)}`)
    if (eta !== null) detailParts.push(`ηp² = ${displayNumber(eta, 3)}`)
    return metric(
      label,
      row.f_statistic,
      row.reject === true ? 'positive' : 'neutral',
      detailParts.length > 0 ? detailParts.join(' · ') : undefined,
    )
  })
  const residualDf = finiteNumber(result.residual_degrees_of_freedom)
  if (finiteNumber(result.n_analyzed) !== null || residualDf !== null) {
    metrics.push(
      metric(
        'Observations',
        result.n_analyzed ?? '—',
        'neutral',
        residualDf !== null ? `Residual df = ${displayNumber(residualDf, 0)}` : undefined,
      ),
    )
  }

  const ssLabel = String(result.sum_of_squares ?? 'type_2').replaceAll('_', ' ')
  return {
    family: 'statistical inference',
    title: interactionSignificant
      ? 'Significant factorial interaction detected'
      : anySignificant
        ? 'Significant factorial effect detected'
        : 'No significant factorial effect detected',
    subtitle: `${factorALevels.length} × ${factorBLevels.length} design · ${ssLabel} SS · α = ${displayNumber(result.alpha ?? 0.05, 3)} · ${String(result.n_analyzed ?? '—')} observations`,
    metrics,
    panels,
    notes: warningsFrom(result),
  }
}

function wilcoxonSignedRankVisualization(
  request: JsonObject,
  result: JsonObject,
): VisualizationModel {
  const { beforeLabel, afterLabel } = pairedConditions(request)
  const named = beforeLabel !== 'Before' || afterLabel !== 'After'
  const significant = result.significant === true
  const pValue = finiteNumber(result.p_value)
  const alpha = finiteNumber(result.alpha) ?? 0.05
  const signConvention = named && result.sign_convention === 'before minus after' ? `${beforeLabel} − ${afterLabel}` : typeof result.sign_convention === 'string' && result.sign_convention.trim()
    ? result.sign_convention.trim()
    : 'before minus after'
  const deltaConvention = named && (!result.plot_pairs_delta_convention || result.plot_pairs_delta_convention === 'after minus before') ? `${afterLabel} − ${beforeLabel}` : typeof result.plot_pairs_delta_convention === 'string' && result.plot_pairs_delta_convention.trim()
    ? result.plot_pairs_delta_convention.trim()
    : 'after minus before'

  const rawPlotPairs = Array.isArray(result.plot_pairs) ? result.plot_pairs.map(objectValue) : []
  let pairs: Array<{ index: number; label: string; before: number; after: number; delta: number }> = rawPlotPairs
    .map((pair, idx) => {
      const before = finiteNumber(pair.before)
      const after = finiteNumber(pair.after)
      if (before === null || after === null) return null
      const delta = finiteNumber(pair.delta) ?? (after - before)
      const label = typeof pair.label === 'string' && pair.label.trim() ? pair.label.trim() : `Pair ${idx + 1}`
      return { index: idx + 1, label, before, after, delta }
    })
    .filter((pair): pair is { index: number; label: string; before: number; after: number; delta: number } => pair !== null)

  if (pairs.length === 0) {
    const before = numberArray(request.before)
    const after = numberArray(request.after)
    const reqLabels = Array.isArray(request.pair_labels) ? request.pair_labels.map(String) : []
    const pairCount = Math.min(before.length, after.length)
    pairs = Array.from({ length: pairCount }, (_, idx) => ({
      index: idx + 1,
      label: reqLabels[idx]?.trim() ? reqLabels[idx].trim() : `Pair ${idx + 1}`,
      before: before[idx],
      after: after[idx],
      delta: after[idx] - before[idx],
    }))
  }

  const panels: VisualizationPanel[] = []
  if (pairs.length > 0) {
    panels.push({
      kind: 'paired-lines', beforeLabel, afterLabel,
      title: `Within-pair trajectories: ${beforeLabel} to ${afterLabel}`,
      purpose: 'Connects matched observations for each pair so individual shift direction, consistency, and extreme pairs remain visible alongside the signed-rank test.',
      yLabel: 'Observed measurement',
      p_value: pValue,
      alpha,
      pairs,
    })
    panels.push({
      kind: 'paired-delta', beforeLabel, afterLabel,
      title: `Sorted paired shifts (${afterLabel} − ${beforeLabel})`,
      purpose: 'Orders individual paired differences around zero so net shift direction, asymmetry, and extreme paired changes are directly comparable.',
      xLabel: 'Pair',
      yLabel: `Delta (${afterLabel} − ${beforeLabel})`,
      deltaConvention,
      pairs,
    })
  }

  const notes = warningsFrom(result)
  const matchedPairs = finiteNumber(result.matched_pair_count)
  if (matchedPairs !== null && pairs.length > 0 && matchedPairs > pairs.length) {
    notes.push(`Pair plots display ${pairs.length} evenly sampled pairs out of ${matchedPairs} total matched pairs.`)
  }

  return {
    family: 'statistical inference',
    title: significant ? 'Significant paired shift detected' : 'No significant paired shift detected',
    subtitle: `${String(result.method ?? 'scipy_wilcoxon_signed_rank')} (${String(result.method_used ?? 'auto')}) · α = ${displayNumber(alpha, 3)} · ${String(result.matched_pair_count ?? pairs.length)} matched pairs`,
    metrics: [
      ...(finiteNumber(result.statistic) !== null ? [metric('Statistic', result.statistic)] : []),
      ...(pValue !== null ? [metric('p-value', pValue, significant ? 'positive' : 'neutral')] : []),
      ...(finiteNumber(result.median_paired_difference) !== null ? [metric('Median paired diff', result.median_paired_difference, 'neutral', signConvention)] : []),
      ...(finiteNumber(result.rank_biserial_correlation) !== null ? [metric('Rank-biserial r', result.rank_biserial_correlation)] : []),
      ...(matchedPairs !== null ? [metric('Matched pairs', matchedPairs)] : []),
    ],
    panels,
    notes,
  }
}

function expandedInferenceVisualization(
  toolId: string,
  request: JsonObject,
  result: JsonObject,
): VisualizationModel {
  if (toolId === 'inference.factorial_anova') {
    return factorialAnovaVisualization(result)
  }
  if (toolId === 'inference.wilcoxon_signed_rank') {
    return wilcoxonSignedRankVisualization(request, result)
  }
  const significant = result.significant === true
  const pValue = finiteNumber(result.corrected_p_value) ?? finiteNumber(result.p_value)
  const statistic = finiteNumber(result.observed_statistic) ?? finiteNumber(result.statistic)
  const effect = finiteNumber(result.eta_squared)
    ?? finiteNumber(result.partial_eta_squared)
    ?? finiteNumber(result.epsilon_squared)
    ?? finiteNumber(result.cliffs_delta)
    ?? finiteNumber(result.rank_biserial_correlation)
    ?? finiteNumber(result.point_estimate)
  const panels: VisualizationPanel[] = []
  const values = numberArray(request.values)
  const labels = Array.isArray(request.groups) ? request.groups.map(String) : []
  if (values.length > 0 && labels.length === values.length) {
    const levels = [...new Set(labels)]
    panels.push({
      kind: 'distribution',
      title: 'Observed measurements by declared group',
      purpose: 'Shows every submitted row in its immutable group assignment so overlap, spread, and isolated observations remain visible.',
      xLabel: 'Observed measurement',
      groups: levels.map((level) => ({
        label: level,
        values: values.filter((_, index) => labels[index] === level),
      })),
    })
  } else {
    const sample1 = numberArray(request.sample1).length > 0 ? numberArray(request.sample1) : numberArray(request.group1)
    const sample2 = numberArray(request.sample2).length > 0 ? numberArray(request.sample2) : numberArray(request.group2)
    if (sample1.length > 0) panels.push({
      kind: 'distribution', title: 'Submitted sample distributions',
      purpose: 'Shows the observations used by the rank or resampling method; no synthetic density or omitted rows are introduced.',
      xLabel: 'Observed measurement',
      groups: [{ label: 'Sample 1', values: sample1 }, ...(sample2.length ? [{ label: 'Sample 2', values: sample2 }] : [])],
    })
  }
  const originalP = numberArray(result.original_p_values)
  const adjustedP = numberArray(result.adjusted_p_values)
  if (originalP.length && originalP.length === adjustedP.length) panels.push({
    kind: 'comparison', title: 'Original and adjusted p-values',
    purpose: 'Displays the family-wise or false-discovery adjustment returned by the kernel; values are not recomputed in the browser.',
    yLabel: 'p-value',
    bars: adjustedP.map((value, index) => ({ label: String((result.labels as unknown[] | undefined)?.[index] ?? index + 1), value })),
  })
  return {
    family: 'statistical inference',
    title: significant ? 'Statistical evidence detected' : 'Analysis completed',
    subtitle: `${String(result.method ?? toolId)} · ${String(result.n_analyzed ?? result.family_size ?? 'bounded')} observations/comparisons`,
    metrics: [
      ...(pValue !== null ? [metric('p-value', pValue)] : []),
      ...(statistic !== null ? [metric('Statistic', statistic)] : []),
      ...(effect !== null ? [metric('Effect / estimate', effect)] : []),
      ...(finiteNumber(result.resample_count) !== null ? [metric('Resamples', result.resample_count)] : []),
    ],
    panels,
    notes: warningsFrom(result),
  }
}

function expandedModelVisualization(request: JsonObject, result: JsonObject): VisualizationModel {
  const fitted = numberArray(result.fitted)
  const residuals = numberArray(result.residuals).length
    ? numberArray(result.residuals)
    : numberArray(result.conditional_residuals)
  const response = numberArray(request.response)
  const coefficientRows = Array.isArray(result.coefficients)
    ? result.coefficients.map(objectValue)
    : Array.isArray(result.fixed_effects) ? result.fixed_effects.map(objectValue) : []
  const panels: VisualizationPanel[] = []
  if (coefficientRows.length) panels.push({
    kind: 'coefficient-bars', title: 'Model coefficient estimates',
    purpose: 'Shows signed estimates returned by the governed model fit; significance styling uses only reported p-values.',
    bars: coefficientRows.map((row, index) => ({
      label: String(row.term ?? row.name ?? `term ${index + 1}`),
      value: row.estimate ?? row.coefficient,
      significant: finiteNumber(row.p_value) !== null && (row.p_value as number) < Number(result.alpha ?? 0.05),
    })),
  })
  if (response.length && fitted.length === response.length) panels.push({
    kind: 'observed-fitted', title: 'Observed versus fitted',
    purpose: 'Compares every observed response with its fitted value; the identity line marks exact agreement.',
    xLabel: 'Observed', yLabel: 'Fitted',
    points: response.map((observed, index) => ({ observed, fitted: fitted[index] })),
  })
  if (residuals.length) panels.push({
    kind: 'residuals', title: 'Residual sequence',
    purpose: 'Preserves row-order residual structure so drift, clusters, and isolated lack of fit are visible.',
    xLabel: 'Observation', yLabel: 'Residual',
    points: residuals.map((value, index) => ({ x: index + 1, y: value })),
    referenceLines: [{ axis: 'y', value: 0, label: 'Zero residual' }],
  })
  return {
    family: 'regression', title: 'Governed model fit',
    subtitle: `${String(result.method ?? 'model')} · ${String(result.n_analyzed ?? result.n ?? 'bounded')} observations`,
    metrics: [
      ...(finiteNumber(result.r_squared) !== null ? [metric('R²', result.r_squared)] : []),
      ...(finiteNumber(result.adjusted_r_squared) !== null ? [metric('Adjusted R²', result.adjusted_r_squared)] : []),
      ...(finiteNumber(result.marginal_r_squared) !== null ? [metric('Marginal R²', result.marginal_r_squared)] : []),
      ...(finiteNumber(result.conditional_r_squared) !== null ? [metric('Conditional R²', result.conditional_r_squared)] : []),
      ...(finiteNumber(result.rmse) !== null ? [metric('RMSE', result.rmse)] : []),
      ...(typeof result.converged === 'boolean' ? [metric('Converged', result.converged ? 'Yes' : 'No', result.converged ? 'positive' : 'warning')] : []),
    ], panels, notes: warningsFrom(result),
  }
}

function descriptiveSummaryVisualization(result: JsonObject): VisualizationModel {
  const columns = objectValue(result.columns)
  const keys = Array.isArray(result.keys) ? result.keys.map(String) : Object.keys(columns)
  let totalValid = 0
  let totalMissing = 0
  const histograms: Array<{
    label: string
    edges: number[]
    counts: number[]
    mean: number | null
    median: number | null
  }> = []
  const rows: Array<Array<string | number | boolean | null>> = []
  for (const key of keys) {
    const col = objectValue(columns[key])
    const count = finiteNumber(col.count) ?? 0
    const missing = finiteNumber(col.missing_count) ?? finiteNumber(col.missing) ?? 0
    totalValid += count
    totalMissing += missing
    rows.push([
      key,
      count,
      missing,
      finiteNumber(col.mean),
      finiteNumber(col.median),
      finiteNumber(col.std),
      finiteNumber(col.q1),
      finiteNumber(col.q3),
      finiteNumber(col.iqr),
      finiteNumber(col.min),
      finiteNumber(col.max),
    ])
    const hist = objectValue(col.histogram)
    const edges = numberArray(hist.edges)
    const counts = numberArray(hist.counts)
    if (edges.length >= 2 && counts.length === edges.length - 1 && histograms.length < 12) {
      histograms.push({
        label: key,
        edges,
        counts,
        mean: finiteNumber(col.mean),
        median: finiteNumber(col.median),
      })
    }
  }
  const panels: VisualizationPanel[] = []
  if (histograms.length > 0) {
    panels.push({
      kind: 'histogram-grid',
      title: 'Server-computed column histograms',
      purpose: 'Displays server-binned histograms for each summarized column so skew, tails, and multimodality are visible without shipping raw observations to the browser.',
      histograms,
    })
  }
  if (rows.length > 0) {
    panels.push({
      kind: 'summary-table',
      title: 'Summary statistics and quartiles',
      purpose: 'Reports exact server-computed n, missingness, mean, median, sample SD, quartiles (Q1, Q3), IQR, min, and max across all summarized columns.',
      columns: ['Column', 'n', 'Missing', 'Mean', 'Median', 'SD', 'Q1', 'Q3', 'IQR', 'Min', 'Max'],
      rows,
    })
  }
  const notes = warningsFrom(result)
  if (keys.length > 12 && histograms.length === 12) {
    notes.push(`Showing histograms for the first 12 of ${keys.length} columns; all ${keys.length} columns appear in the summary table.`)
  }
  return {
    family: 'descriptive statistics',
    title: 'Descriptive summary',
    subtitle: `${keys.length} column(s) · SD ${String(result.sd_convention ?? 'sample_ddof_1')} · quartiles ${String(result.quantile_method ?? 'type_7_linear')}`,
    metrics: [
      metric('Columns', keys.length),
      metric('Valid values', totalValid),
      metric('Missing', totalMissing, totalMissing > 0 ? 'warning' : 'neutral'),
      ...(finiteNumber(result.histogram_bins) !== null ? [metric('Histogram bins', result.histogram_bins)] : []),
    ],
    panels,
    notes,
  }
}

function hierarchicalSummaryVisualization(result: JsonObject): VisualizationModel {
  const valueMode = String(result.value_mode ?? 'numeric')
  const seriesKeys = Array.isArray(result.series_keys) ? result.series_keys.map(String) : []
  const seriesResults = objectValue(result.series_results)
  const items: Array<{
    label: string
    estimate: number
    low: number | null
    high: number | null
    badge: string
    significant?: boolean
  }> = []
  const tableRows: Array<Array<string | number | boolean | null>> = []
  const panels: VisualizationPanel[] = []

  if (seriesKeys.length > 0) {
    for (const sKey of seriesKeys) {
      const sRes = objectValue(seriesResults[sKey])
      const strata = objectValue(sRes.strata)
      for (const [stratumKey, rawStratum] of Object.entries(strata)) {
        const stratum = objectValue(rawStratum)
        const mean = finiteNumber(stratum.mean)
        const range = Array.isArray(stratum.range) ? numberArray(stratum.range) : []
        const validCount = finiteNumber(stratum.valid_count) ?? 0
        const expectedCount = finiteNumber(stratum.expected_count) ?? 0
        if (mean !== null && items.length < 30) {
          items.push({
            label: `${sKey} · ${stratumKey}`,
            estimate: mean,
            low: range[0] ?? mean,
            high: range[1] ?? mean,
            badge: `${validCount}/${expectedCount}`,
          })
        }
        tableRows.push([
          sKey,
          stratumKey,
          `${validCount}/${expectedCount}`,
          mean,
          finiteNumber(stratum.median),
          finiteNumber(stratum.variance),
          range[0] ?? null,
          range[1] ?? null,
        ])
      }
    }
    if (items.length > 0) {
      panels.push({
        kind: 'range-intervals',
        title: 'Stratified mean and observed range across series',
        purpose: 'Compares each series-stratum mean against its observed min-to-max spread and replicate coverage across the declared hierarchical grid.',
        xLabel: valueMode === 'boolean_fraction' ? 'Observed fraction' : 'Stratum value',
        items,
      })
    }
    if (tableRows.length > 0) {
      panels.push({
        kind: 'summary-table',
        title: 'Hierarchical stratum breakdown',
        purpose: 'Audits valid versus expected coordinates, stratum mean, median, variance, and observed range for every series and stratum.',
        columns: ['Series', 'Stratum', 'Valid / Expected', 'Mean', 'Median', 'Variance', 'Min', 'Max'],
        rows: tableRows,
      })
    }
    return {
      family: 'descriptive statistics',
      title: 'Hierarchical stratified summary',
      subtitle: `${seriesKeys.length} series · ${String(result.expected_outer_count ?? '—')} outer strata · ${valueMode.replaceAll('_', ' ')}`,
      metrics: [
        metric('Series', seriesKeys.length),
        metric('Expected strata', result.expected_outer_count),
        metric('Expected coordinates', result.expected_coordinate_count),
        metric('Value mode', valueMode.replaceAll('_', ' ')),
      ],
      panels,
      notes: warningsFrom(result),
    }
  }

  const strata = objectValue(result.strata)
  const outerKeys = Array.isArray(result.outer_keys) ? result.outer_keys.map(String) : Object.keys(strata)
  for (const key of outerKeys) {
    const stratum = objectValue(strata[key])
    const mean = finiteNumber(stratum.mean)
    const range = Array.isArray(stratum.range) ? numberArray(stratum.range) : []
    const validCount = finiteNumber(stratum.valid_count) ?? 0
    const expectedCount = finiteNumber(stratum.expected_count) ?? 0
    if (mean !== null) {
      items.push({
        label: key,
        estimate: mean,
        low: range[0] ?? mean,
        high: range[1] ?? mean,
        badge: `${validCount}/${expectedCount}`,
      })
    }
    tableRows.push([
      key,
      `${validCount}/${expectedCount}`,
      mean,
      finiteNumber(stratum.median),
      finiteNumber(stratum.variance),
      range[0] ?? null,
      range[1] ?? null,
    ])
  }
  if (items.length > 0) {
    panels.push({
      kind: 'range-intervals',
      title: 'Stratified mean and observed spread',
      purpose: 'Shows each stratum mean and min-to-max range relative to the overall hierarchical mean so stratum shifts and sparse support stand out.',
      xLabel: valueMode === 'boolean_fraction' ? 'Observed fraction' : 'Stratum value',
      reference: finiteNumber(result.mean) ?? undefined,
      referenceLabel: 'Overall mean',
      items,
    })
  }
  if (tableRows.length > 0) {
    panels.push({
      kind: 'summary-table',
      title: 'Stratum support and variance table',
      purpose: 'Lists exact valid versus expected counts, mean, median, within-stratum variance, and observed min/max bounds for every outer stratum.',
      columns: ['Stratum', 'Valid / Expected', 'Mean', 'Median', 'Variance', 'Min', 'Max'],
      rows: tableRows,
    })
  }
  const outerSupport = finiteNumber(result.outer_support_fraction)
  const coordSupport = finiteNumber(result.coordinate_support_fraction)
  return {
    family: 'descriptive statistics',
    title: 'Hierarchical stratified summary',
    subtitle: `${outerKeys.length} outer strata · ${valueMode.replaceAll('_', ' ')}`,
    metrics: [
      metric('Overall mean', result.mean),
      metric(
        'Outer support',
        formatPercent(outerSupport),
        outerSupport !== null && outerSupport >= 1 ? 'positive' : 'warning',
        `${String(result.valid_outer_count ?? '—')}/${String(result.expected_outer_count ?? '—')} strata`,
      ),
      metric(
        'Coordinate support',
        formatPercent(coordSupport),
        coordSupport !== null && coordSupport >= 1 ? 'positive' : 'warning',
        `${String(result.valid_coordinate_count ?? '—')}/${String(result.expected_coordinate_count ?? '—')} cells`,
      ),
      metric('Between variance', result.between_variance),
      ...(finiteNumber(result.stratum_mean_median) !== null ? [metric('Stratum median', result.stratum_mean_median)] : []),
      ...(finiteNumber(result.stratum_mean_iqr) !== null ? [metric('Stratum IQR', result.stratum_mean_iqr)] : []),
    ],
    panels,
    notes: warningsFrom(result),
  }
}

function correlationMatrixVisualization(result: JsonObject): VisualizationModel {
  const keys = Array.isArray(result.keys) ? result.keys.map(String) : []
  const matrix = Array.isArray(result.correlation_matrix)
    ? result.correlation_matrix.map((row) => (Array.isArray(row) ? row.map((v) => finiteNumber(v)) : []))
    : []
  const rawPMatrix = Array.isArray(result.adjusted_p_value_matrix)
    ? result.adjusted_p_value_matrix
    : Array.isArray(result.p_value_matrix) ? result.p_value_matrix : []
  const pMatrix = rawPMatrix.map((row) => (Array.isArray(row) ? row.map((v) => finiteNumber(v)) : []))
  const alpha = finiteNumber(result.alpha) ?? 0.05
  const pairs = Array.isArray(result.pairs) ? result.pairs.map(objectValue) : []
  const sortedPairs = [...pairs].sort((a, b) => Math.abs(finiteNumber(b.statistic) ?? 0) - Math.abs(finiteNumber(a.statistic) ?? 0))
  const significantCount = pairs.filter((pair) => pair.significant === true).length
  const strongest = sortedPairs[0]
  const panels: VisualizationPanel[] = []
  if (keys.length > 0 && matrix.length > 0) {
    panels.push({
      kind: 'correlation-heatmap',
      title: 'Pairwise correlation heatmap',
      purpose: 'Color-codes signed correlation coefficients from -1 to +1 with significance markers after multiplicity adjustment so strongly linked or collinear variables stand out.',
      keys,
      matrix,
      pMatrix,
      alpha,
    })
  }
  if (sortedPairs.length > 0) {
    panels.push({
      kind: 'summary-table',
      title: 'Top correlated pairs',
      purpose: 'Ranks pairwise associations by |r| with raw and adjusted p-values, Fisher-z confidence intervals, and significance calls.',
      columns: ['Variable A', 'Variable B', 'r', 'p-value', 'Adjusted p', 'CI low', 'CI high', 'Significant'],
      rows: sortedPairs.slice(0, 50).map((pair) => [
        String(pair.var_a ?? '—'),
        String(pair.var_b ?? '—'),
        finiteNumber(pair.statistic),
        finiteNumber(pair.p_value),
        finiteNumber(pair.adjusted_p_value),
        finiteNumber(pair.ci_low),
        finiteNumber(pair.ci_high),
        pair.significant === true ? 'Yes' : 'No',
      ]),
    })
  }
  return {
    family: 'statistical inference',
    title: 'Correlation matrix',
    subtitle: `${titleCase(String(result.method ?? 'pearson'))} · ${keys.length} variables · n = ${String(result.n ?? '—')} · ${String(result.p_adjust_method ?? 'none').replaceAll('_', ' ')}`,
    metrics: [
      metric('Variables', keys.length),
      metric('Observations (n)', result.n),
      metric('Significant pairs', `${significantCount} / ${pairs.length}`, significantCount > 0 ? 'positive' : 'neutral'),
      ...(strongest ? [metric(
        'Strongest pair',
        strongest.statistic,
        strongest.significant === true ? 'positive' : 'neutral',
        `${String(strongest.var_a)} vs ${String(strongest.var_b)}`,
      )] : []),
    ],
    panels,
    notes: warningsFrom(result),
  }
}

function distributionComparisonVisualization(request: JsonObject, result: JsonObject): VisualizationModel {
  const mode = String(result.mode ?? 'continuous')
  const alpha = finiteNumber(result.alpha) ?? 0.05
  const ksP = finiteNumber(result.ks_p_value)
  const edges = numberArray(result.histogram_edges)
  const histA = numberArray(result.histogram_a)
  const histB = numberArray(result.histogram_b)
  const panels: VisualizationPanel[] = []
  if (edges.length >= 2 && histA.length === edges.length - 1 && histB.length === edges.length - 1) {
    panels.push({
      kind: 'dual-histogram',
      title: 'Overlaid distribution histograms (Sample A vs Sample B)',
      purpose: 'Overlays server-computed histogram counts for Sample A and Sample B on shared edges so location shifts, spread changes, and tail divergence are directly comparable.',
      edges,
      countsA: histA,
      countsB: histB,
      labelA: 'Sample A',
      labelB: 'Sample B',
      xLabel: 'Observed value',
      yLabel: 'Count',
    })
  } else if (mode === 'discrete') {
    const countsA = numberArray(request.counts_a)
    const countsB = numberArray(request.counts_b)
    if (countsA.length > 0 && countsA.length === countsB.length) {
      panels.push({
        kind: 'dual-histogram',
        title: 'Discrete frequency comparison (A vs B)',
        purpose: 'Compares observed discrete category counts across both distributions alongside divergence metrics.',
        edges: Array.from({ length: countsA.length + 1 }, (_, index) => index + 0.5),
        countsA,
        countsB,
        labelA: 'Counts A',
        labelB: 'Counts B',
        xLabel: 'Category',
        yLabel: 'Count',
      })
    }
  }
  const divergenceRows: Array<Array<string | number | boolean | null>> = [
    ...(finiteNumber(result.ks_statistic) !== null ? [['KS statistic', finiteNumber(result.ks_statistic), ksP !== null ? `p = ${displayNumber(ksP)}` : 'Max empirical CDF gap']] : []),
    ...(finiteNumber(result.wasserstein_distance) !== null ? [['Wasserstein distance', finiteNumber(result.wasserstein_distance), 'Earth-mover transport distance']] : []),
    ...(finiteNumber(result.energy_distance) !== null ? [['Energy distance', finiteNumber(result.energy_distance), 'Multiscale location/shape distance']] : []),
    ...(finiteNumber(result.js_divergence) !== null ? [['Jensen–Shannon divergence', finiteNumber(result.js_divergence), `Bounded symmetric (${String(result.log_base ?? 'bits')})`]] : []),
    ...(finiteNumber(result.js_distance) !== null ? [['Jensen–Shannon distance', finiteNumber(result.js_distance), 'Square root of JS divergence']] : []),
    ...(finiteNumber(result.kl_a_to_b) !== null ? [['KL divergence (A → B)', finiteNumber(result.kl_a_to_b), `Directed relative entropy (${String(result.log_base ?? 'bits')})`]] : []),
    ...(finiteNumber(result.total_variation_distance) !== null ? [['Total variation distance', finiteNumber(result.total_variation_distance), 'Half L1 probability difference']] : []),
  ]
  if (divergenceRows.length > 0) {
    panels.push({
      kind: 'summary-table',
      title: 'Distribution divergence metrics',
      purpose: 'Summarizes complementary statistical distance and information-theoretic divergence metrics computed server-side between the two distributions.',
      columns: ['Metric', 'Value', 'Interpretation'],
      rows: divergenceRows,
    })
  }
  return {
    family: 'statistical inference',
    title: ksP !== null && ksP < alpha ? 'Distributions differ significantly' : 'Distribution comparison',
    subtitle: `${titleCase(mode)} mode · log base ${String(result.log_base ?? 'bits')} · α = ${displayNumber(alpha, 3)}`,
    metrics: [
      ...(finiteNumber(result.ks_statistic) !== null ? [metric('KS statistic', result.ks_statistic, ksP !== null && ksP < alpha ? 'positive' : 'neutral', ksP !== null ? `p = ${displayNumber(ksP)}` : undefined)] : []),
      ...(finiteNumber(result.wasserstein_distance) !== null ? [metric('Wasserstein', result.wasserstein_distance)] : []),
      ...(finiteNumber(result.js_divergence) !== null ? [metric('JS divergence', result.js_divergence, 'neutral', finiteNumber(result.js_distance) !== null ? `dist ${displayNumber(result.js_distance)}` : undefined)] : []),
      ...(finiteNumber(result.kl_a_to_b) !== null ? [metric('KL (A → B)', result.kl_a_to_b)] : []),
      ...(finiteNumber(result.total_variation_distance) !== null ? [metric('Total variation', result.total_variation_distance)] : []),
    ],
    panels,
    notes: warningsFrom(result),
  }
}

function binomialExactVisualization(result: JsonObject): VisualizationModel {
  const significant = result.significant === true
  const successes = finiteNumber(result.successes) ?? 0
  const trials = finiteNumber(result.trials) ?? 0
  const observed = finiteNumber(result.observed_proportion)
  const nullProb = finiteNumber(result.null_probability)
  const expectedCount = nullProb !== null ? trials * nullProb : null
  const panels: VisualizationPanel[] = []
  if (observed !== null) {
    panels.push({
      kind: 'range-intervals',
      title: 'Observed proportion with Clopper–Pearson CI vs null',
      purpose: 'Plots the exact Clopper–Pearson confidence interval around the observed proportion against the null reference probability to assess direction and precision.',
      xLabel: 'Success proportion',
      reference: nullProb ?? undefined,
      referenceLabel: nullProb !== null ? `Null p₀ = ${displayNumber(nullProb, 3)}` : undefined,
      items: [{
        label: 'Observed proportion',
        estimate: observed,
        low: finiteNumber(result.ci_low),
        high: finiteNumber(result.ci_high),
        badge: `${successes}/${trials}`,
        significant,
      }],
    })
  }
  if (expectedCount !== null) {
    panels.push({
      kind: 'bar-chart',
      title: 'Observed vs expected successes',
      purpose: 'Contrasts observed success counts against expected counts under the null probability so practical effect size accompanies the exact p-value.',
      yLabel: 'Count',
      bars: [
        { label: 'Observed', value: successes, tone: significant ? 'accent' : 'neutral' },
        { label: 'Expected', value: expectedCount, tone: 'secondary' },
      ],
    })
  }
  return {
    family: 'statistical inference',
    title: significant ? 'Significant departure from null proportion' : 'No significant departure from null proportion',
    subtitle: `Exact binomial (${String(result.alternative ?? 'two-sided')}) · α = ${displayNumber(result.alpha, 3)}`,
    metrics: [
      metric('Decision', significant ? 'Significant' : 'Not significant', significant ? 'positive' : 'neutral'),
      metric('Exact p-value', result.p_value),
      metric('Observed proportion', observed, 'neutral', `${successes}/${trials}`),
      metric('Fold enrichment', result.fold_enrichment, significant ? 'positive' : 'neutral'),
      metric('Clopper–Pearson CI', `[${displayNumber(result.ci_low, 3)}, ${displayNumber(result.ci_high, 3)}]`),
    ],
    panels,
    notes: warningsFrom(result),
  }
}

function hypergeometricEnrichmentVisualization(result: JsonObject): VisualizationModel {
  const significant = result.significant === true
  const observed = finiteNumber(result.observed_successes) ?? 0
  const expected = finiteNumber(result.expected_successes) ?? 0
  const popSize = finiteNumber(result.population_size) ?? 0
  const popSucc = finiteNumber(result.population_successes) ?? 0
  const sampleSize = finiteNumber(result.sample_size) ?? 0
  const bgRate = popSize > 0 ? popSucc / popSize : null
  const sampleRate = sampleSize > 0 ? observed / sampleSize : null
  const panels: VisualizationPanel[] = [
    {
      kind: 'bar-chart',
      title: 'Observed vs expected successes',
      purpose: 'Compares observed hit count in the drawn sample against the hypergeometric null expectation to judge enrichment magnitude directly.',
      yLabel: 'Success count',
      bars: [
        { label: 'Observed', value: observed, tone: significant ? 'accent' : 'neutral', detail: sampleRate !== null ? formatPercent(sampleRate) : undefined },
        { label: 'Expected', value: expected, tone: 'secondary', detail: bgRate !== null ? formatPercent(bgRate) : undefined },
      ],
    },
    {
      kind: 'summary-table',
      title: 'Enrichment contingency summary',
      purpose: 'Documents exact sample and background hit counts, rates, fold enrichment, odds ratio, and exact hypergeometric p-value.',
      columns: ['Quantity', 'Value'],
      rows: [
        ['Sample successes / sample size', `${observed} / ${sampleSize} (${formatPercent(sampleRate)})`],
        ['Population successes / population size', `${popSucc} / ${popSize} (${formatPercent(bgRate)})`],
        ['Expected sample successes', expected],
        ['Fold enrichment', finiteNumber(result.fold_enrichment)],
        ['Odds ratio', finiteNumber(result.odds_ratio)],
        ['Exact p-value', finiteNumber(result.p_value)],
      ],
    },
  ]
  return {
    family: 'statistical inference',
    title: significant ? 'Significant enrichment detected' : 'No significant enrichment detected',
    subtitle: `Hypergeometric (${String(result.alternative ?? 'greater')}) · α = ${displayNumber(result.alpha, 3)}`,
    metrics: [
      metric('Decision', significant ? 'Significant' : 'Not significant', significant ? 'positive' : 'neutral'),
      metric('Exact p-value', result.p_value),
      metric('Fold enrichment', result.fold_enrichment, significant ? 'positive' : 'neutral'),
      metric('Odds ratio', result.odds_ratio),
      metric('Observed / Expected', `${displayNumber(observed, 2)} / ${displayNumber(expected, 2)}`),
    ],
    panels,
    notes: warningsFrom(result),
  }
}

function twoProportionTestVisualization(result: JsonObject): VisualizationModel {
  const significant = result.significant === true
  const propA = finiteNumber(result.proportion_a)
  const propB = finiteNumber(result.proportion_b)
  const diff = finiteNumber(result.proportion_difference)
  const panels: VisualizationPanel[] = []
  if (propA !== null && propB !== null) {
    panels.push({
      kind: 'bar-chart',
      title: 'Observed proportions (Group A vs Group B)',
      purpose: 'Compares group success proportions directly on a shared scale alongside raw success/trial counts.',
      yLabel: 'Proportion',
      bars: [
        { label: 'Group A', value: propA, tone: 'accent', detail: `${String(result.successes_a ?? '—')}/${String(result.trials_a ?? '—')}` },
        { label: 'Group B', value: propB, tone: 'secondary', detail: `${String(result.successes_b ?? '—')}/${String(result.trials_b ?? '—')}` },
      ],
    })
  }
  if (diff !== null) {
    panels.push({
      kind: 'range-intervals',
      title: 'Proportion difference confidence interval',
      purpose: 'Displays the estimated difference (Group A − Group B) and its confidence interval relative to zero so uncertainty and direction are explicit.',
      xLabel: 'Proportion difference (A − B)',
      reference: 0,
      referenceLabel: 'Zero difference',
      items: [{
        label: 'Δ (A − B)',
        estimate: diff,
        low: finiteNumber(result.ci_low),
        high: finiteNumber(result.ci_high),
        significant,
      }],
    })
  }
  return {
    family: 'statistical inference',
    title: significant ? 'Significant difference between proportions' : 'No significant difference between proportions',
    subtitle: `${String(result.method ?? 'two_proportion').replaceAll('_', ' ')} (${String(result.alternative ?? 'two-sided')}) · α = ${displayNumber(result.alpha, 3)}`,
    metrics: [
      metric('Decision', significant ? 'Significant' : 'Not significant', significant ? 'positive' : 'neutral'),
      metric('p-value', result.p_value),
      metric('Difference (A − B)', diff, significant ? 'positive' : 'neutral', `[${displayNumber(result.ci_low, 3)}, ${displayNumber(result.ci_high, 3)}]`),
      metric('Odds ratio', result.odds_ratio),
      ...(finiteNumber(result.z_statistic) !== null ? [metric('z-statistic', result.z_statistic)] : []),
    ],
    panels,
    notes: warningsFrom(result),
  }
}

function logisticRegressionVisualization(result: JsonObject): VisualizationModel {
  const alpha = finiteNumber(result.alpha) ?? 0.05
  const coefficients = Array.isArray(result.coefficients) ? result.coefficients.map(objectValue) : []
  const converged = result.converged === true
  const rocAuc = finiteNumber(result.roc_auc)
  const llrP = finiteNumber(result.llr_p_value)
  const panels: VisualizationPanel[] = []
  if (coefficients.length > 0) {
    panels.push({
      kind: 'range-intervals',
      title: 'Coefficient forest plot (log-odds with CI)',
      purpose: 'Displays each predictor log-odds coefficient and confidence interval against zero (odds ratio = 1) to evaluate effect direction, magnitude, and significance.',
      xLabel: 'Log-odds coefficient (β)',
      reference: 0,
      referenceLabel: 'Null (β = 0, OR = 1)',
      items: coefficients.map((row, index) => {
        const p = finiteNumber(row.p_value)
        const orVal = finiteNumber(row.odds_ratio)
        return {
          label: String(row.name ?? row.term ?? `term_${index}`),
          estimate: finiteNumber(row.estimate) ?? 0,
          low: finiteNumber(row.ci_low),
          high: finiteNumber(row.ci_high),
          significant: p !== null && p < alpha,
          badge: orVal !== null ? `OR ${displayNumber(orVal, 3)}` : undefined,
        }
      }),
    })
    panels.push({
      kind: 'summary-table',
      title: 'Logistic regression coefficients and odds ratios',
      purpose: 'Reports exact log-odds estimates, standard errors, Wald z-statistics, p-values, odds ratios, and odds-ratio confidence intervals.',
      columns: ['Term', 'β', 'SE', 'z', 'p-value', 'Odds ratio', 'OR CI low', 'OR CI high'],
      rows: coefficients.map((row, index) => [
        String(row.name ?? row.term ?? `term_${index}`),
        finiteNumber(row.estimate),
        finiteNumber(row.std_error),
        finiteNumber(row.z_statistic),
        finiteNumber(row.p_value),
        finiteNumber(row.odds_ratio),
        finiteNumber(row.or_ci_low),
        finiteNumber(row.or_ci_high),
      ]),
    })
  }
  return {
    family: 'regression & models',
    title: 'Logistic regression fit',
    subtitle: `n = ${String(result.n ?? '—')} · ${String(result.n_features ?? '—')} feature(s) · ${converged ? 'converged' : 'did not converge'}`,
    metrics: [
      metric('ROC-AUC', rocAuc, rocAuc !== null && rocAuc >= 0.7 ? 'positive' : 'neutral'),
      metric('McFadden R²', result.mcfadden_r_squared),
      metric('LLR p-value', llrP, llrP !== null && llrP < alpha ? 'positive' : 'neutral'),
      metric('AIC', result.aic),
      metric('BIC', result.bic),
      metric('Converged', converged ? 'Yes' : 'No', converged ? 'positive' : 'warning'),
    ],
    panels,
    notes: warningsFrom(result),
  }
}

function distanceClusteringVisualization(result: JsonObject): VisualizationModel {
  const labels = Array.isArray(result.labels) ? result.labels.map((v) => finiteNumber(v) ?? -1) : []
  const clusters = Array.isArray(result.clusters) ? result.clusters.map(objectValue) : []
  const medoidSet = new Set(
    clusters.map((cluster) => finiteNumber(cluster.medoid_index)).filter((v): v is number => v !== null),
  )
  const coords = Array.isArray(result.mds_coordinates) ? result.mds_coordinates.map((row) => numberArray(row)) : []
  const mdsVar = numberArray(result.mds_explained_variance_ratio)
  const var12 = (mdsVar[0] ?? 0) + (mdsVar[1] ?? 0)
  const silhouette = finiteNumber(result.silhouette_mean)
  const noiseCount = finiteNumber(result.noise_count) ?? 0
  const panels: VisualizationPanel[] = []
  if (coords.length > 0) {
    const stride = Math.max(1, Math.ceil(coords.length / 1000))
    const points: Array<{ x: number; y: number; group: string; isMedoid: boolean; label: string }> = []
    for (let index = 0; index < coords.length; index += stride) {
      const coord = coords[index]
      if (coord.length === 0) continue
      const clusterLabel = labels[index] ?? -1
      points.push({
        x: coord[0],
        y: coord.length >= 2 ? coord[1] : index + 1,
        group: clusterLabel < 0 ? 'Noise' : `Cluster ${clusterLabel}`,
        isMedoid: medoidSet.has(index),
        label: `Item ${index}`,
      })
    }
    // Ensure every medoid is included even when stride > 1
    if (stride > 1) {
      for (const mIdx of medoidSet) {
        if (mIdx % stride !== 0 && coords[mIdx] && coords[mIdx].length > 0) {
          const clusterLabel = labels[mIdx] ?? -1
          points.push({
            x: coords[mIdx][0],
            y: coords[mIdx].length >= 2 ? coords[mIdx][1] : mIdx + 1,
            group: clusterLabel < 0 ? 'Noise' : `Cluster ${clusterLabel}`,
            isMedoid: true,
            label: `Item ${mIdx} (medoid)`,
          })
        }
      }
    }
    panels.push({
      kind: 'cluster-scatter',
      title: '2D MDS embedding colored by cluster',
      purpose: 'Projects pairwise distances into two classical MDS coordinates colored by cluster assignment with highlighted medoids to evaluate cluster separation and cohesion.',
      xLabel: mdsVar[0] !== undefined ? `MDS 1 (${formatPercent(mdsVar[0])})` : 'MDS 1',
      yLabel: coords[0].length >= 2 ? (mdsVar[1] !== undefined ? `MDS 2 (${formatPercent(mdsVar[1])})` : 'MDS 2') : 'Item index',
      points,
    })
  }
  if (clusters.length > 0) {
    panels.push({
      kind: 'summary-table',
      title: 'Cluster medoids and intra-cluster distances',
      purpose: 'Summarizes size, representative medoid index, and mean pairwise distance within every discovered cluster.',
      columns: ['Cluster', 'Size', 'Medoid index', 'Mean intra-distance'],
      rows: clusters.map((cluster) => [
        `Cluster ${String(cluster.cluster_id ?? '—')}`,
        finiteNumber(cluster.size),
        finiteNumber(cluster.medoid_index),
        finiteNumber(cluster.mean_intra_distance),
      ]),
    })
  }
  return {
    family: 'multivariate',
    title: 'Distance clustering & MDS',
    subtitle: `${titleCase(String(result.method ?? 'clustering'))}${result.linkage ? ` (${String(result.linkage)})` : ''} · ${String(result.n_clusters ?? clusters.length)} cluster(s) across ${String(result.n_items ?? labels.length)} items`,
    metrics: [
      metric('Clusters', result.n_clusters ?? clusters.length),
      metric('Items', result.n_items ?? labels.length),
      metric('Silhouette mean', silhouette, silhouette !== null && silhouette >= 0.5 ? 'positive' : 'neutral'),
      metric('Noise items', noiseCount, noiseCount > 0 ? 'warning' : 'neutral'),
      ...(mdsVar.length > 0 ? [metric('MDS 1+2 variance', formatPercent(var12))] : []),
    ],
    panels,
    notes: warningsFrom(result),
  }
}

function pcaVisualization(result: JsonObject): VisualizationModel {
  const evr = numberArray(result.explained_variance_ratio)
  const cum = numberArray(result.cumulative_explained_variance_ratio)
  const sv = numberArray(result.singular_values)
  const featureNames = Array.isArray(result.feature_names) ? result.feature_names.map(String) : []
  const loadings = Array.isArray(result.loadings) ? result.loadings.map((row) => numberArray(row)) : []
  const sampleLabels = Array.isArray(result.sample_labels) ? result.sample_labels.map(String) : []
  const groupLabels = Array.isArray(result.group_labels) ? result.group_labels.map(String) : []
  const plotSampleIndices = Array.isArray(result.plot_sample_indices) ? numberArray(result.plot_sample_indices) : []
  const rawGroupSummaries = Array.isArray(result.group_summaries) ? result.group_summaries.map(objectValue) : []
  const nSamples = finiteNumber(result.n_samples) ?? 0
  const nFeatures = finiteNumber(result.n_features) ?? featureNames.length
  const nComponents = finiteNumber(result.n_components) ?? evr.length
  const hasPlotScores = Array.isArray(result.plot_scores) && result.plot_scores.length > 0
  const rawScores = hasPlotScores
    ? (result.plot_scores as unknown[])
    : Array.isArray(result.scores) ? (result.scores as unknown[]) : []
  const panels: VisualizationPanel[] = []
  const notes = warningsFrom(result)

  const resolveIndexedLabel = (labels: string[], plotIdx: number, origIdx: number, fallback: string): string => {
    if (labels.length === 0) return fallback
    if (hasPlotScores && labels.length === rawScores.length && nSamples !== rawScores.length) {
      const candidate = labels[plotIdx]?.trim()
      return candidate || fallback
    }
    if (origIdx >= 0 && origIdx < labels.length) {
      const candidate = labels[origIdx]?.trim()
      return candidate || fallback
    }
    if (plotIdx >= 0 && plotIdx < labels.length) {
      const candidate = labels[plotIdx]?.trim()
      return candidate || fallback
    }
    return fallback
  }

  const loadingVectors = nComponents >= 2 && loadings.length >= 2 && loadings[0].length > 0 && loadings[1].length === loadings[0].length
    ? loadings[0]
        .map((dx, idx) => ({
          label: featureNames[idx] ?? `feature_${idx}`,
          dx,
          dy: loadings[1][idx],
          mag: Math.hypot(dx, loadings[1][idx]),
        }))
        .filter((vec) => Number.isFinite(vec.dx) && Number.isFinite(vec.dy) && vec.mag > 0)
        .sort((a, b) => b.mag - a.mag)
        .slice(0, 12)
        .map(({ label, dx, dy }) => ({ label, dx, dy }))
    : []

  const groupEllipses = nComponents >= 2
    ? rawGroupSummaries
        .map((summary) => {
          const group = typeof summary.group === 'string' && summary.group.trim() ? summary.group.trim() : ''
          const cx = finiteNumber(summary.centroid_pc1)
          const cy = finiteNumber(summary.centroid_pc2)
          const rx = finiteNumber(summary.rx)
          const ry = finiteNumber(summary.ry)
          const angleDeg = finiteNumber(summary.angle_deg)
          const count = finiteNumber(summary.count) ?? 0
          if (!group || cx === null || cy === null || rx === null || ry === null || angleDeg === null) return null
          if (rx <= 0 && ry <= 0) return null
          return { group, cx, cy, rx, ry, angleDeg, count }
        })
        .filter((item): item is { group: string; cx: number; cy: number; rx: number; ry: number; angleDeg: number; count: number } => item !== null)
    : []

  if (rawScores.length > 0) {
    const maxPoints = 1000
    const stride = Math.max(1, Math.ceil(rawScores.length / maxPoints))
    const points: Array<{ x: number; y: number; group: string; label: string }> = []
    for (let index = 0; index < rawScores.length; index += stride) {
      const entry = rawScores[index]
      let pc1: number | null = null
      let pc2: number | null = null
      if (Array.isArray(entry)) {
        pc1 = finiteNumber(entry[0])
        pc2 = entry.length >= 2 ? finiteNumber(entry[1]) : index + 1
      } else if (entry !== null && typeof entry === 'object') {
        const obj = objectValue(entry)
        pc1 = finiteNumber(obj.pc1 ?? obj.x ?? obj.PC1)
        pc2 = finiteNumber(obj.pc2 ?? obj.y ?? obj.PC2) ?? index + 1
      }
      if (pc1 !== null && pc2 !== null) {
        const origIdx = hasPlotScores && plotSampleIndices.length === rawScores.length
          ? plotSampleIndices[index]
          : index
        const sampleLabel = resolveIndexedLabel(sampleLabels, index, origIdx, `Sample ${origIdx + 1}`)
        const groupLabel = resolveIndexedLabel(groupLabels, index, origIdx, 'Samples')
        points.push({ x: pc1, y: pc2, group: groupLabel, label: sampleLabel })
      }
    }
    if (hasPlotScores || rawScores.length > maxPoints) {
      notes.push(`PCA score scatter displays ${points.length} sampled points out of ${nSamples || rawScores.length} total samples.`)
    }
    if (points.length > 0) {
      panels.push({
        kind: 'cluster-scatter',
        title: nComponents >= 2
          ? (loadingVectors.length > 0 ? 'PC1 vs PC2 score biplot' : 'PC1 vs PC2 score scatter')
          : 'PC1 score profile',
        purpose: 'Projects observations onto leading principal components colored by group with scaled feature loading vectors and spread ellipses to expose separation, gradients, and dominant feature axes.',
        xLabel: evr[0] !== undefined ? `PC1 (${formatPercent(evr[0])})` : 'PC1',
        yLabel: nComponents >= 2 ? (evr[1] !== undefined ? `PC2 (${formatPercent(evr[1])})` : 'PC2') : 'Sample index',
        points,
        ...(loadingVectors.length > 0 ? { loadingVectors } : {}),
        ...(groupEllipses.length > 0 ? { groupEllipses } : {}),
      })
    }
  }

  if (evr.length > 0) {
    panels.push({
      kind: 'scree-chart',
      title: 'Explained and cumulative variance (scree)',
      purpose: 'Shows variance captured by each principal component alongside cumulative variance to evaluate effective dimensionality.',
      components: evr.map((ratio, index) => ({
        label: `PC${index + 1}`,
        ratio,
        cumulative: cum[index] ?? ratio,
        singularValue: sv[index] ?? null,
      })),
    })
  }

  if (loadings.length > 0 && loadings[0].length > 0) {
    const pc1Loadings = loadings[0]
    const pc2Loadings = loadings[1] ?? []
    const hasPc2 = pc2Loadings.length === pc1Loadings.length
    const rankedFeatures = pc1Loadings.map((v1, index) => ({
      name: featureNames[index] ?? `feature_${index}`,
      pc1: v1,
      pc2: hasPc2 ? pc2Loadings[index] : null,
      magnitude: Math.max(Math.abs(v1), hasPc2 ? Math.abs(pc2Loadings[index]) : 0),
    })).sort((a, b) => b.magnitude - a.magnitude).slice(0, 20)
    panels.push({
      kind: 'summary-table',
      title: 'Top feature loadings',
      purpose: 'Lists the highest-magnitude feature loadings on leading principal components so the physical meaning of each axis is transparent.',
      columns: hasPc2 ? ['Feature', 'PC1 loading', 'PC2 loading', 'Max |loading|'] : ['Feature', 'PC1 loading', '|PC1|'],
      rows: rankedFeatures.map((item) => (
        hasPc2 ? [item.name, item.pc1, item.pc2, item.magnitude] : [item.name, item.pc1, item.magnitude]
      )),
    })
  }

  const lastCum = cum.length > 0 ? cum[cum.length - 1] : null
  return {
    family: 'multivariate',
    title: 'Principal component analysis',
    subtitle: `${nSamples} samples × ${nFeatures} features · ${nComponents} component(s) · ${result.standardize ? 'standardized' : 'unstandardized'}`,
    metrics: [
      metric('PC1 variance', formatPercent(evr[0]), 'positive'),
      ...(evr[1] !== undefined ? [metric('PC2 variance', formatPercent(evr[1]))] : []),
      metric('Cumulative variance', formatPercent(lastCum)),
      metric('Components', nComponents),
      metric('Samples', nSamples),
    ],
    panels,
    notes,
  }
}

function classificationMetricsVisualization(result: JsonObject): VisualizationModel {
  const rocAuc = finiteNumber(result.roc_auc)
  const rocLow = finiteNumber(result.roc_auc_ci_low)
  const rocHigh = finiteNumber(result.roc_auc_ci_high)
  const prAuc = finiteNumber(result.pr_auc)
  const baseRate = finiteNumber(result.base_rate)
  const scoreLabel = typeof result.score_label === 'string' && result.score_label.trim()
    ? result.score_label.trim()
    : null
  const primaryName = scoreLabel ?? 'Primary score'

  const mapRocPoints = (raw: JsonObject[]) =>
    raw
      .map((pt) => ({
        x: finiteNumber(pt.fpr),
        y: finiteNumber(pt.tpr),
        threshold: finiteNumber(pt.threshold),
      }))
      .filter((pt): pt is { x: number; y: number; threshold: number | null } => pt.x !== null && pt.y !== null)

  const mapPrPoints = (raw: JsonObject[]) =>
    raw
      .map((pt) => ({
        x: finiteNumber(pt.recall),
        y: finiteNumber(pt.precision),
        threshold: finiteNumber(pt.threshold),
      }))
      .filter((pt): pt is { x: number; y: number; threshold: number | null } => pt.x !== null && pt.y !== null)

  const rawRoc = Array.isArray(result.roc_curve) ? result.roc_curve.map(objectValue) : []
  const rawPr = Array.isArray(result.pr_curve) ? result.pr_curve.map(objectValue) : []
  const rocPoints = mapRocPoints(rawRoc)
  const prPoints = mapPrPoints(rawPr)
  const comparisonResults = Array.isArray(result.comparison_results)
    ? result.comparison_results.map(objectValue)
    : []
  const hasComparisons = comparisonResults.length > 0
  const panels: VisualizationPanel[] = []

  const primaryRocLabel = hasComparisons || scoreLabel
    ? `${primaryName}${rocAuc !== null ? ` (AUC ${displayNumber(rocAuc, 3)})` : ''}`
    : (rocAuc !== null ? `ROC-AUC ${displayNumber(rocAuc, 3)}` : 'ROC curve')
  const primaryPrLabel = hasComparisons || scoreLabel
    ? `${primaryName}${prAuc !== null ? ` (PR-AUC ${displayNumber(prAuc, 3)})` : ''}`
    : (prAuc !== null ? `PR-AUC ${displayNumber(prAuc, 3)}` : 'PR curve')

  const rocSeries = hasComparisons
    ? [
        ...(rocPoints.length >= 2 ? [{ label: primaryName, aucLabel: primaryRocLabel, points: rocPoints }] : []),
        ...comparisonResults.map((comp, idx) => {
          const compLabel = typeof comp.label === 'string' && comp.label.trim() ? comp.label.trim() : `Series ${idx + 1}`
          const compAuc = finiteNumber(comp.roc_auc)
          const compPoints = mapRocPoints(Array.isArray(comp.roc_curve) ? comp.roc_curve.map(objectValue) : [])
          return {
            label: compLabel,
            aucLabel: `${compLabel}${compAuc !== null ? ` (AUC ${displayNumber(compAuc, 3)})` : ''}`,
            points: compPoints,
          }
        }).filter((entry) => entry.points.length >= 2),
      ]
    : []

  const prSeries = hasComparisons
    ? [
        ...(prPoints.length >= 2 ? [{ label: primaryName, aucLabel: primaryPrLabel, points: prPoints }] : []),
        ...comparisonResults.map((comp, idx) => {
          const compLabel = typeof comp.label === 'string' && comp.label.trim() ? comp.label.trim() : `Series ${idx + 1}`
          const compPr = finiteNumber(comp.pr_auc)
          const compPoints = mapPrPoints(Array.isArray(comp.pr_curve) ? comp.pr_curve.map(objectValue) : [])
          return {
            label: compLabel,
            aucLabel: `${compLabel}${compPr !== null ? ` (PR-AUC ${displayNumber(compPr, 3)})` : ''}`,
            points: compPoints,
          }
        }).filter((entry) => entry.points.length >= 2),
      ]
    : []

  if (rocPoints.length >= 2 || rocSeries.length > 0) {
    panels.push({
      kind: 'roc-curve',
      title: hasComparisons ? 'ROC curve comparison' : 'ROC curve',
      purpose: 'Plots true positive rate against false positive rate from server-sampled thresholds against the chance diagonal to diagnose global ranking discrimination.',
      xLabel: 'False positive rate (FPR)',
      yLabel: 'True positive rate (TPR)',
      points: rocPoints,
      aucLabel: primaryRocLabel,
      ...(rocSeries.length > 0 ? { series: rocSeries } : {}),
    })
  }
  if (prPoints.length >= 2 || prSeries.length > 0) {
    panels.push({
      kind: 'pr-curve',
      title: hasComparisons ? 'Precision–recall curve comparison' : 'Precision–recall curve',
      purpose: 'Tracks positive predictive precision across recall levels relative to the base rate so minority-class screening performance is clear.',
      xLabel: 'Recall',
      yLabel: 'Precision',
      points: prPoints,
      baseRate,
      aucLabel: primaryPrLabel,
      ...(prSeries.length > 0 ? { series: prSeries } : {}),
    })
  }
  if (hasComparisons) {
    const rankedEntries = [
      {
        label: primaryName,
        rocAuc,
        ciLow: rocLow,
        ciHigh: rocHigh,
        prAuc,
        youdenJ: finiteNumber(result.youden_j),
        youdenThreshold: finiteNumber(result.youden_threshold),
      },
      ...comparisonResults.map((comp, idx) => ({
        label: typeof comp.label === 'string' && comp.label.trim() ? comp.label.trim() : `Series ${idx + 1}`,
        rocAuc: finiteNumber(comp.roc_auc),
        ciLow: finiteNumber(comp.roc_auc_ci_low),
        ciHigh: finiteNumber(comp.roc_auc_ci_high),
        prAuc: finiteNumber(comp.pr_auc),
        youdenJ: finiteNumber(comp.youden_j),
        youdenThreshold: finiteNumber(comp.youden_threshold),
      })),
    ].sort((a, b) => (b.rocAuc ?? -1) - (a.rocAuc ?? -1) || (b.prAuc ?? -1) - (a.prAuc ?? -1))

    panels.push({
      kind: 'summary-table',
      title: 'Ranked score series comparison',
      purpose: 'Ranks the primary and comparison score vectors by DeLong ROC-AUC with 95% confidence intervals, PR-AUC, and Youden J operating thresholds on identical labels.',
      columns: ['Rank', 'Score series', 'ROC-AUC', 'DeLong 95% CI', 'PR-AUC', 'Youden J', 'Youden threshold'],
      rows: rankedEntries.map((entry, idx) => [
        idx + 1,
        entry.label,
        entry.rocAuc,
        entry.ciLow !== null && entry.ciHigh !== null
          ? `[${displayNumber(entry.ciLow, 3)}, ${displayNumber(entry.ciHigh, 3)}]`
          : '—',
        entry.prAuc,
        entry.youdenJ,
        entry.youdenThreshold,
      ]),
    })
  }
  if (rocPoints.length < 2 && prPoints.length < 2 && (rocAuc !== null || prAuc !== null)) {
    panels.push({
      kind: 'range-intervals',
      title: 'Discrimination summary (ROC-AUC & PR-AUC)',
      purpose: 'Displays server-computed ROC-AUC with its DeLong confidence interval and PR-AUC against the 0.5 chance baseline when full curve arrays are omitted.',
      xLabel: 'Area under curve',
      reference: 0.5,
      referenceLabel: 'Chance (0.5)',
      items: [
        ...(rocAuc !== null ? [{
          label: 'ROC-AUC (DeLong CI)',
          estimate: rocAuc,
          low: rocLow,
          high: rocHigh,
          significant: rocLow !== null ? rocLow > 0.5 : rocAuc > 0.5,
        }] : []),
        ...(prAuc !== null ? [{
          label: 'PR-AUC',
          estimate: prAuc,
          low: null,
          high: null,
          badge: baseRate !== null ? `base ${formatPercent(baseRate)}` : undefined,
        }] : []),
      ],
    })
  }

  const ef = Array.isArray(result.enrichment_factors) ? result.enrichment_factors.map(objectValue) : []
  if (ef.length > 0) {
    panels.push({
      kind: 'summary-table',
      title: 'Enrichment factors by screening fraction',
      purpose: 'Quantifies hit enrichment over random selection at each library budget fraction to guide experimental follow-up depth.',
      columns: ['Fraction', 'Top N', 'Hits', 'Enrichment factor', 'Recall'],
      rows: ef.map((row) => [
        formatPercent(row.fraction),
        finiteNumber(row.top_n),
        finiteNumber(row.hits),
        finiteNumber(row.ef),
        formatPercent(row.recall),
      ]),
    })
  }
  const topK = Array.isArray(result.top_k_metrics) ? result.top_k_metrics.map(objectValue) : []
  if (topK.length > 0) {
    panels.push({
      kind: 'summary-table',
      title: 'Top-k precision and recall',
      purpose: 'Reports exact hit counts, precision, and recall among the top-k highest-scoring candidates.',
      columns: ['k', 'Effective k', 'Hits', 'Precision', 'Recall'],
      rows: topK.map((row) => [
        finiteNumber(row.k),
        finiteNumber(row.effective_k),
        finiteNumber(row.hits),
        formatPercent(row.precision),
        formatPercent(row.recall),
      ]),
    })
  }

  return {
    family: 'ranking & screening',
    title: 'Classification & screening metrics',
    subtitle: `n = ${String(result.n ?? '—')} (${String(result.n_positive ?? '—')} positives, base rate ${formatPercent(baseRate)})`,
    metrics: [
      metric(
        'ROC-AUC',
        rocAuc,
        rocAuc !== null && rocAuc >= 0.7 ? 'positive' : 'neutral',
        rocLow !== null && rocHigh !== null ? `DeLong CI [${displayNumber(rocLow, 3)}, ${displayNumber(rocHigh, 3)}]` : undefined,
      ),
      metric('PR-AUC', prAuc, 'neutral', baseRate !== null ? `Base rate ${formatPercent(baseRate)}` : undefined),
      metric('Youden J', result.youden_j, 'neutral', finiteNumber(result.youden_threshold) !== null ? `Threshold ${displayNumber(result.youden_threshold, 3)}` : undefined),
      metric('Positives / Total', `${String(result.n_positive ?? '—')} / ${String(result.n ?? '—')}`),
    ],
    panels,
    notes: warningsFrom(result),
  }
}

const PARETO_META_KEYS = new Set([
  'index', 'row_index', 'is_pareto_front', 'front_rank', 'rank',
  'crowding_distance', 'desirability', 'desirability_score',
])

function paretoFrontVisualization(request: JsonObject, result: JsonObject): VisualizationModel {
  const nRows = finiteNumber(result.n_rows) ?? 0
  const paretoCount = finiteNumber(result.pareto_count) ?? 0
  const objectives = Array.isArray(request.objectives) ? request.objectives.map(objectValue) : []
  let xKey = typeof objectives[0]?.key === 'string' ? objectives[0].key : ''
  let yKey = typeof objectives[1]?.key === 'string' ? objectives[1].key : ''
  const xDir = typeof objectives[0]?.direction === 'string' ? objectives[0].direction : ''
  const yDir = typeof objectives[1]?.direction === 'string' ? objectives[1].direction : ''

  const frontierPoints: Array<{ x: number; y: number; index?: number }> = []
  const dominatedPoints: Array<{ x: number; y: number; index?: number }> = []
  const plotPoints = Array.isArray(result.plot_points) ? result.plot_points.map(objectValue) : []

  if (plotPoints.length > 0) {
    for (let idx = 0; idx < plotPoints.length; idx += 1) {
      const pt = plotPoints[idx]
      let x: number | null = null
      let y: number | null = null
      if (Array.isArray(pt.coords) && pt.coords.length >= 2) {
        x = finiteNumber(pt.coords[0])
        y = finiteNumber(pt.coords[1])
      } else if (pt.objectives !== null && typeof pt.objectives === 'object' && !Array.isArray(pt.objectives)) {
        const obj = objectValue(pt.objectives)
        const objKeys = Object.keys(obj)
        if (!xKey && objKeys[0]) xKey = objKeys[0]
        if (!yKey && objKeys[1]) yKey = objKeys[1]
        x = finiteNumber(obj[xKey])
        y = finiteNumber(obj[yKey])
      } else if (pt.values !== null && typeof pt.values === 'object' && !Array.isArray(pt.values)) {
        const vals = objectValue(pt.values)
        const valKeys = Object.keys(vals)
        if (!xKey && valKeys[0]) xKey = valKeys[0]
        if (!yKey && valKeys[1]) yKey = valKeys[1]
        x = finiteNumber(vals[xKey])
        y = finiteNumber(vals[yKey])
      } else {
        if (!xKey || !yKey) {
          const numericKeys = Object.keys(pt).filter((k) => !PARETO_META_KEYS.has(k) && finiteNumber(pt[k]) !== null)
          if (!xKey && numericKeys[0]) xKey = numericKeys[0]
          if (!yKey && numericKeys[1]) yKey = numericKeys[1]
        }
        x = finiteNumber(pt[xKey])
        y = finiteNumber(pt[yKey])
      }
      if (x === null || y === null) continue
      const rowIdx = finiteNumber(pt.index ?? pt.row_index) ?? idx
      const onFront = pt.is_pareto_front === true || finiteNumber(pt.front_rank ?? pt.rank) === 1
      if (onFront) frontierPoints.push({ x, y, index: rowIdx })
      else dominatedPoints.push({ x, y, index: rowIdx })
    }
  } else if (Array.isArray(request.rows) && request.rows.length > 0) {
    const rows = request.rows.map(objectValue)
    const isFront = Array.isArray(result.is_pareto_front) ? result.is_pareto_front : []
    if (!xKey || !yKey) {
      const rowKeys = Object.keys(rows[0]).filter((k) => finiteNumber(rows[0][k]) !== null)
      if (!xKey && rowKeys[0]) xKey = rowKeys[0]
      if (!yKey && rowKeys[1]) yKey = rowKeys[1]
    }
    if (xKey && yKey) {
      const maxTotal = 500
      const stride = Math.max(1, Math.ceil(rows.length / maxTotal))
      for (let idx = 0; idx < rows.length; idx += 1) {
        const onFront = isFront[idx] === true
        if (!onFront && idx % stride !== 0) continue
        const x = finiteNumber(rows[idx][xKey])
        const y = finiteNumber(rows[idx][yKey])
        if (x === null || y === null) continue
        if (onFront && frontierPoints.length < maxTotal) frontierPoints.push({ x, y, index: idx })
        else if (!onFront && dominatedPoints.length < maxTotal) dominatedPoints.push({ x, y, index: idx })
      }
    }
  }

  const panels: VisualizationPanel[] = []
  if (frontierPoints.length > 0 || dominatedPoints.length > 0) {
    panels.push({
      kind: 'pareto-scatter',
      title: '2D objective space and Pareto frontier',
      purpose: 'Highlights non-dominated Pareto-optimal candidates along the frontier against dominated alternatives so multi-objective tradeoffs are immediately visible.',
      xLabel: `${xKey || 'Objective 1'}${xDir ? ` (${xDir})` : ''}`,
      yLabel: `${yKey || 'Objective 2'}${yDir ? ` (${yDir})` : ''}`,
      frontierPoints,
      dominatedPoints,
    })
  }

  const paretoIndices = Array.isArray(result.pareto_indices) ? numberArray(result.pareto_indices) : []
  const isFrontArr = Array.isArray(result.is_pareto_front) ? result.is_pareto_front : []
  const ranks = Array.isArray(result.front_ranks) ? result.front_ranks : []
  const crowding = Array.isArray(result.crowding_distances) ? result.crowding_distances : []
  const desirability = Array.isArray(result.desirability_scores) ? result.desirability_scores : []
  let maxDesirability: number | null = null
  for (const score of desirability) {
    const num = finiteNumber(score)
    if (num !== null && (maxDesirability === null || num > maxDesirability)) maxDesirability = num
  }

  const candidateRows: Array<Array<string | number | boolean | null>> = []
  if (isFrontArr.length > 0) {
    const frontIdxList = paretoIndices.length > 0
      ? paretoIndices
      : isFrontArr.map((flag, i) => (flag === true ? i : -1)).filter((i) => i >= 0)
    const nonFrontIdxList: number[] = []
    for (let i = 0; i < isFrontArr.length && frontIdxList.length + nonFrontIdxList.length < 30; i += 1) {
      if (isFrontArr[i] !== true) nonFrontIdxList.push(i)
    }
    for (const idx of [...frontIdxList.slice(0, 25), ...nonFrontIdxList].slice(0, 30)) {
      candidateRows.push([
        idx,
        isFrontArr[idx] === true ? 'Pareto front' : 'Dominated',
        finiteNumber(ranks[idx]),
        crowding[idx] === null ? '∞ (boundary)' : finiteNumber(crowding[idx]),
        finiteNumber(desirability[idx]),
      ])
    }
  } else if (plotPoints.length > 0) {
    for (let idx = 0; idx < Math.min(plotPoints.length, 30); idx += 1) {
      const pt = plotPoints[idx]
      candidateRows.push([
        finiteNumber(pt.index ?? pt.row_index) ?? idx,
        pt.is_pareto_front === true ? 'Pareto front' : 'Dominated',
        finiteNumber(pt.front_rank ?? pt.rank),
        finiteNumber(pt.crowding_distance),
        finiteNumber(pt.desirability ?? pt.desirability_score),
      ])
    }
  }
  if (candidateRows.length > 0) {
    panels.push({
      kind: 'summary-table',
      title: 'Frontier candidates and desirability',
      purpose: 'Lists non-dominated and top-ranked candidates with front rank, crowding distance, and composite desirability score.',
      columns: ['Row index', 'Status', 'Front rank', 'Crowding distance', 'Desirability'],
      rows: candidateRows,
    })
  }

  return {
    family: 'ranking & screening',
    title: 'Pareto front ranking',
    subtitle: `${paretoCount} Pareto-optimal candidate(s) out of ${nRows} (${nRows > 0 ? formatPercent(paretoCount / nRows) : '—'})`,
    metrics: [
      metric('Pareto optimal', paretoCount, 'positive'),
      metric('Total candidates', nRows),
      metric('Frontier fraction', nRows > 0 ? formatPercent(paretoCount / nRows) : '—'),
      ...(maxDesirability !== null ? [metric('Max desirability', maxDesirability)] : []),
    ],
    panels,
    notes: warningsFrom(result),
  }
}

function convergenceDiagnosticsVisualization(result: JsonObject): VisualizationModel {
  const converged = result.converged === true
  const alpha = finiteNumber(result.alpha) ?? 0.05
  const n = finiteNumber(result.n) ?? 0
  const blockCurve = Array.isArray(result.block_curve) ? result.block_curve.map(objectValue) : []
  const acfLags = numberArray(result.acf_lags)
  const gewekeP = finiteNumber(result.geweke_p_value)
  const driftP = finiteNumber(result.drift_p_value)
  const panels: VisualizationPanel[] = []

  if (blockCurve.length > 0) {
    panels.push({
      kind: 'block-sem',
      title: 'Flyvbjerg–Petersen block-SEM curve',
      purpose: 'Tracks blocked standard error of the mean across increasing block sizes with error bars; a plateau indicates converged correlated error estimates.',
      xLabel: 'Block size',
      yLabel: 'Block SEM',
      points: blockCurve.map((row) => ({
        x: finiteNumber(row.block_size) ?? 1,
        y: finiteNumber(row.block_sem) ?? 0,
        err: finiteNumber(row.sem_error) ?? 0,
        nBlocks: finiteNumber(row.n_blocks) ?? 0,
      })),
      naiveSem: finiteNumber(result.naive_sem),
    })
  }
  if (acfLags.length > 0) {
    panels.push({
      kind: 'acf-bars',
      title: 'Autocorrelation function (ACF) by lag',
      purpose: 'Displays lag autocorrelations against ±1.96/√n bounds to diagnose serial dependence and mixing speed.',
      xLabel: 'Lag',
      yLabel: 'Autocorrelation',
      lags: acfLags.map((value, lag) => ({ lag, value })),
      bound: n > 0 ? 1.96 / Math.sqrt(n) : null,
    })
  }
  panels.push({
    kind: 'summary-table',
    title: 'Convergence, Geweke, changepoint, and drift summary',
    purpose: 'Consolidates autocorrelation time, effective sample size, Geweke stationarity test, changepoint split, and linear drift diagnostics.',
    columns: ['Diagnostic', 'Value', 'Detail'],
    rows: [
      ['Series mean ± SD', `${displayNumber(result.mean)} ± ${displayNumber(result.std)}`, `n = ${n}`],
      ['Block SEM / Naive SEM', finiteNumber(result.block_sem), `Naive SEM = ${displayNumber(result.naive_sem)}`],
      ['Integrated autocorrelation (τ_int)', finiteNumber(result.tau_int), `Inefficiency g = ${displayNumber(result.statistical_inefficiency, 2)}`],
      ['Effective sample size (ESS)', finiteNumber(result.effective_sample_size), n > 0 && finiteNumber(result.effective_sample_size) !== null ? formatPercent((result.effective_sample_size as number) / n) : '—'],
      ['Geweke z-score', finiteNumber(result.geweke_z), `p = ${displayNumber(gewekeP)}`],
      ['Changepoint (index / time)', finiteNumber(result.changepoint_time ?? result.changepoint_index), `Pre ${displayNumber(result.pre_mean)} → Post ${displayNumber(result.post_mean)}`],
      ['Equilibrated after index', finiteNumber(result.equilibrated_after_index), 'Recommended burn-in cutoff'],
      ['Linear drift slope', finiteNumber(result.drift_slope), `R² = ${displayNumber(result.drift_r_squared)}, p = ${displayNumber(driftP)}`],
    ],
  })
  return {
    family: 'time series',
    title: converged ? 'Series satisfies convergence diagnostics' : 'Convergence not established',
    subtitle: `n = ${n} · ESS = ${displayNumber(result.effective_sample_size, 1)} · τ_int = ${displayNumber(result.tau_int, 2)} · α = ${displayNumber(alpha, 3)}`,
    metrics: [
      metric('Converged', converged ? 'Yes' : 'No', converged ? 'positive' : 'warning'),
      metric('ESS', result.effective_sample_size, 'neutral', `g = ${displayNumber(result.statistical_inefficiency, 2)}`),
      metric('Block SEM', result.block_sem, 'neutral', `Naive ${displayNumber(result.naive_sem)}`),
      metric('Geweke z', result.geweke_z, gewekeP !== null && gewekeP < alpha ? 'warning' : 'positive', `p = ${displayNumber(gewekeP)}`),
      metric('Drift slope', result.drift_slope, driftP !== null && driftP < alpha ? 'warning' : 'neutral', `p = ${displayNumber(driftP)}`),
      metric('Changepoint', result.changepoint_time ?? result.changepoint_index, 'neutral', `idx ${String(result.changepoint_index ?? '—')}`),
    ],
    panels,
    notes: warningsFrom(result),
  }
}

function formatScaledPercentValue(scaled: number): string {
  const rounded2 = Math.round(scaled * 100) / 100
  if (Math.abs(scaled - rounded2) < 1e-6) return rounded2.toFixed(2)
  return Number(scaled.toFixed(4)).toString()
}

function formatOccupancyPercent(fraction: unknown): string {
  const num = finiteNumber(fraction)
  if (num === null) return '—'
  return `${formatScaledPercentValue(num * 100)}%`
}

function formatSignedPercentagePoints(difference: unknown): string {
  const num = finiteNumber(difference)
  if (num === null) return '—'
  const scaled = num * 100
  const sign = scaled > 0 ? '+' : scaled < 0 ? '-' : ''
  return `${sign}${formatScaledPercentValue(Math.abs(scaled))} pp`
}

function formatRecordCounts(record: JsonObject): string {
  const entries = Object.entries(record).filter(([, v]) => finiteNumber(v) !== null)
  if (entries.length === 0) return 'none'
  return entries.map(([k, v]) => `${k}: ${displayNumber(v, 4)}`).join(', ')
}

function stateOccupancyVisualization(result: JsonObject): VisualizationModel {
  const samplingBasis = String(result.sampling_basis ?? 'unknown')
  const eventMode = String(result.event_mode ?? 'binary')
  const unitOfIndep = String(result.unit_of_independence ?? 'unknown')
  const targetState = typeof result.target_state === 'string' && result.target_state ? result.target_state : null
  const categories = Array.isArray(result.categories) ? result.categories.map(String) : []
  const alpha = finiteNumber(result.alpha) ?? 0.05
  const coverage = finiteNumber(result.coverage) ?? (1 - alpha)
  const timeUnit = typeof result.time_unit === 'string' && result.time_unit ? result.time_unit : null
  const reconciliation = objectValue(result.reconciliation)
  const groups = Array.isArray(result.groups) ? result.groups.map(objectValue) : []
  const contrasts = Array.isArray(result.contrasts) ? result.contrasts.map(objectValue) : []
  const diagnostics = Array.isArray(result.diagnostics) ? result.diagnostics.map(String).filter(Boolean) : []
  const singleDefaultGroup = groups.length === 1 && String(groups[0]?.group ?? '') === 'all'

  const occupancyItems: Array<Record<string, unknown>> = []
  const occupancyRows: unknown[][] = []
  let headlineState: { group: string; state: string; fraction: number; ciLow: number | null; ciHigh: number | null; method: string; unavail: string | null } | null = null

  for (const grp of groups) {
    const grpName = String(grp.group ?? 'all')
    const support = objectValue(grp.support)
    const weighting = grp.weighting && typeof grp.weighting === 'object' ? objectValue(grp.weighting) : null
    const states = Array.isArray(grp.states) ? grp.states.map(objectValue) : []
    for (const st of states) {
      const stateName = String(st.state ?? 'state')
      const frac = finiteNumber(st.fraction)
      const interval = objectValue(st.interval)
      const ciLow = finiteNumber(interval.low)
      const ciHigh = finiteNumber(interval.high)
      const method = typeof interval.method === 'string' && interval.method ? interval.method : 'none'
      const scope = typeof interval.scope === 'string' && interval.scope ? interval.scope : ''
      const unavail = typeof st.unavailable_reason === 'string' && st.unavailable_reason ? st.unavailable_reason : null
      const intervalUnavail = typeof interval.unavailable_reason === 'string' && interval.unavailable_reason ? interval.unavailable_reason : null
      const posCount = finiteNumber(st.positive_count)
      const eligCount = finiteNumber(st.eligible_count)
      const numMass = finiteNumber(st.numerator_mass)
      const denMass = finiteNumber(st.denominator_mass)
      const isMeasuredZero = st.is_measured_zero === true

      const countText = posCount !== null && eligCount !== null ? `${posCount}/${eligCount}` : '—'
      const massParts: string[] = []
      if (numMass !== null && denMass !== null) {
        massParts.push(`${displayNumber(numMass, 4)} / ${displayNumber(denMass, 4)}${timeUnit ? ` ${timeUnit}` : ''}`)
      }
      if (weighting && finiteNumber(weighting.concentration_count) !== null) {
        massParts.push(`n_eff_w=${displayNumber(weighting.concentration_count, 3)}`)
      }
      const pointSupport = typeof support.point_estimate_support === 'string' && support.point_estimate_support ? support.point_estimate_support : ''
      const supportDetail = massParts.length > 0 ? massParts.join(' · ') : (pointSupport || '—')

      const methodScope = scope ? `${method} (${scope})` : method
      const ciText = ciLow !== null && ciHigh !== null
        ? `[${formatOccupancyPercent(ciLow)}, ${formatOccupancyPercent(ciHigh)}]`
        : intervalUnavail
          ? `Unavailable (${intervalUnavail})`
          : '—'
      const occText = frac !== null
        ? formatOccupancyPercent(frac)
        : unavail
          ? `Unavailable (${unavail})`
          : '—'
      const statusParts: string[] = []
      if (unavail) statusParts.push(`unavailable: ${unavail}`)
      else if (isMeasuredZero) statusParts.push('measured zero')
      if (intervalUnavail && !unavail) statusParts.push(`CI: ${intervalUnavail}`)
      if (finiteNumber(st.equal_replica_fraction) !== null && finiteNumber(st.pooled_time_fraction) !== null) {
        statusParts.push(`eq-rep ${formatOccupancyPercent(st.equal_replica_fraction)} · pooled ${formatOccupancyPercent(st.pooled_time_fraction)}`)
      }

      occupancyRows.push([
        grpName,
        stateName,
        occText,
        ciText,
        methodScope,
        countText,
        supportDetail,
        statusParts.length > 0 ? statusParts.join(' · ') : 'ok',
      ])

      if (frac !== null) {
        const itemLabel = singleDefaultGroup ? stateName : `${grpName} · ${stateName}`
        const badgeParts = [countText]
        if (ciLow !== null && ciHigh !== null) {
          badgeParts.push(methodScope)
        } else if (intervalUnavail) {
          badgeParts.push(`interval unavailable: ${intervalUnavail}`)
        }
        occupancyItems.push({
          label: itemLabel,
          estimate: frac * 100,
          low: scalePct(ciLow),
          high: scalePct(ciHigh),
          badge: badgeParts.join(' · '),
          unavailableReason: ciLow === null || ciHigh === null ? (intervalUnavail ?? undefined) : undefined,
          significant: false,
        })
        if (
          headlineState === null
          || (targetState !== null && stateName === targetState && headlineState.state !== targetState)
        ) {
          headlineState = { group: grpName, state: stateName, fraction: frac, ciLow, ciHigh, method, unavail: intervalUnavail }
        }
      }
    }
  }

  const contrastItems: Array<Record<string, unknown>> = []
  const contrastRows: unknown[][] = []
  let headlineContrast: { label: string; difference: number; ciLow: number | null; ciHigh: number | null; unavail: string | null } | null = null

  for (const contrast of contrasts) {
    const leftGroup = String(contrast.left_group ?? '')
    const rightGroup = String(contrast.right_group ?? '')
    const stateName = String(contrast.state ?? targetState ?? '')
    const rawLabel = typeof contrast.label === 'string' && contrast.label ? contrast.label : `${rightGroup} − ${leftGroup}`
    const diff = finiteNumber(contrast.difference)
    const leftFrac = finiteNumber(contrast.left_fraction)
    const rightFrac = finiteNumber(contrast.right_fraction)
    const interval = objectValue(contrast.interval)
    const ciLow = finiteNumber(interval.low)
    const ciHigh = finiteNumber(interval.high)
    const method = typeof interval.method === 'string' && interval.method ? interval.method : 'none'
    const unitCount = finiteNumber(interval.unit_count)
    const indepUnit = String(interval.independent_unit ?? unitOfIndep)
    const unavail = typeof contrast.unavailable_reason === 'string' && contrast.unavailable_reason ? contrast.unavailable_reason : null
    const intervalUnavail = typeof interval.unavailable_reason === 'string' && interval.unavailable_reason ? interval.unavailable_reason : null

    const diffText = diff !== null
      ? formatSignedPercentagePoints(diff)
      : unavail
        ? `Unavailable (${unavail})`
        : '—'
    const ciText = ciLow !== null && ciHigh !== null
      ? `[${formatSignedPercentagePoints(ciLow)}, ${formatSignedPercentagePoints(ciHigh)}]`
      : intervalUnavail
        ? `Unavailable (${intervalUnavail})`
        : '—'
    const methodDetail = unitCount !== null ? `${method} (${unitCount} ${indepUnit})` : `${method} (${indepUnit})`
    const statusParts: string[] = []
    if (unavail) statusParts.push(`unavailable: ${unavail}`)
    if (intervalUnavail && !unavail) statusParts.push(`CI: ${intervalUnavail}`)
    const fam = contrast.confirmatory_family && typeof contrast.confirmatory_family === 'object' ? objectValue(contrast.confirmatory_family) : null
    if (fam && typeof fam.adjustment === 'string' && fam.adjustment !== 'none') {
      statusParts.push(`family ${String(fam.name ?? '')}: ${fam.adjustment}`)
    }

    contrastRows.push([
      rawLabel,
      stateName || '—',
      `${leftGroup} → ${rightGroup}`,
      formatOccupancyPercent(leftFrac),
      formatOccupancyPercent(rightFrac),
      diffText,
      ciText,
      methodDetail,
      statusParts.length > 0 ? statusParts.join(' · ') : 'ok',
    ])

    if (diff !== null) {
      const axisLabel = stateName ? `${rawLabel} (${stateName})` : rawLabel
      const badgeParts = [`${rightGroup} − ${leftGroup}`]
      if (ciLow !== null && ciHigh !== null) {
        badgeParts.push(method)
      } else if (intervalUnavail) {
        badgeParts.push(`interval unavailable: ${intervalUnavail}`)
      }
      contrastItems.push({
        label: axisLabel,
        estimate: diff * 100,
        low: scalePct(ciLow),
        high: scalePct(ciHigh),
        badge: badgeParts.join(' · '),
        unavailableReason: ciLow === null || ciHigh === null ? (intervalUnavail ?? undefined) : undefined,
        significant: false,
      })
      if (headlineContrast === null) {
        headlineContrast = { label: rawLabel, difference: diff, ciLow, ciHigh, unavail: intervalUnavail }
      }
    }
  }

  const panels: VisualizationPanel[] = []
  if (occupancyItems.length > 0) {
    panels.push({
      kind: 'range-intervals',
      title: 'Saved state occupancy (0–100% with CI)',
      purpose: 'Plots persisted group-by-state occupancy percentages on a 0–100% axis with saved confidence intervals directly from the Toolkit run without recomputation.',
      xLabel: 'State occupancy (%)',
      yLabel: singleDefaultGroup ? 'State' : 'Group · State',
      xRange: [0, 100],
      unitSuffix: '%',
      items: occupancyItems,
    })
  }
  if (contrastItems.length > 0) {
    panels.push({
      kind: 'range-intervals',
      title: 'Signed occupancy contrasts (right − left, pp)',
      purpose: 'Plots persisted right-minus-left signed percentage-point contrasts centered on zero with saved confidence intervals directly from the Toolkit run.',
      xLabel: 'Contrast Δ (right − left, pp)',
      yLabel: 'Contrast',
      reference: 0,
      referenceLabel: 'Zero difference (0 pp)',
      zeroCentered: true,
      maxAbsRange: 100,
      unitSuffix: ' pp',
      items: contrastItems,
    })
  }
  if (occupancyRows.length > 0) {
    panels.push({
      kind: 'summary-table',
      title: 'State occupancy table',
      purpose: 'Provides the accessible tabular view of saved occupancy percentages, confidence intervals, counts/mass, sampling support, and unavailability reasons.',
      columns: ['Group', 'State', 'Occupancy (%)', 'CI (%)', 'Method / Scope', 'Counts (pos/elig)', 'Support / Mass', 'Status / Note'],
      rows: occupancyRows,
    })
  }
  if (contrastRows.length > 0) {
    panels.push({
      kind: 'summary-table',
      title: 'Signed contrasts table (right − left)',
      purpose: 'Provides the accessible tabular view of saved right-minus-left percentage-point contrasts, intervals, independent units, and adjustment status.',
      columns: ['Contrast', 'State', 'Left → Right', 'Left (%)', 'Right (%)', 'Difference (pp)', 'CI (pp)', 'Method / Units', 'Status / Note'],
      rows: contrastRows,
    })
  }

  const eligibleCount = finiteNumber(reconciliation.eligible_count) ?? finiteNumber(result.eligible_count) ?? 0
  const excludedCount = finiteNumber(reconciliation.excluded_count) ?? finiteNumber(result.excluded_count) ?? 0
  const selectedUnique = finiteNumber(reconciliation.selected_unique_count) ?? finiteNumber(result.selected_unique_count) ?? (eligibleCount + excludedCount)
  const returnedCount = finiteNumber(reconciliation.returned_count) ?? finiteNumber(result.returned_count) ?? selectedUnique
  const requestedCount = finiteNumber(reconciliation.requested_count) ?? finiteNumber(result.requested_count)
  const dupCount = finiteNumber(reconciliation.duplicate_observation_count) ?? finiteNumber(result.duplicate_observation_count) ?? 0
  const exclByReason = objectValue(reconciliation.excluded_by_reason)
  const flagCounts = objectValue(reconciliation.additional_flag_counts)
  const eligDur = finiteNumber(reconciliation.eligible_duration)
  const exclDur = finiteNumber(reconciliation.excluded_duration)
  const gapDur = finiteNumber(reconciliation.unbridged_gap_duration)

  const recRows: unknown[][] = [
    ['Sampling basis / event mode', `${samplingBasis} / ${eventMode}`, `Independent unit: ${unitOfIndep}`],
    ['Requested / returned / selected unique', `${requestedCount !== null ? requestedCount : '—'} / ${returnedCount} / ${selectedUnique}`, dupCount > 0 ? `${dupCount} duplicate observation(s) deduplicated` : 'no duplicates removed'],
    ['Eligible / excluded observations', `${eligibleCount} / ${excludedCount}`, `Excluded by reason: ${formatRecordCounts(exclByReason)}`],
  ]
  if (eligDur !== null || exclDur !== null) {
    recRows.push([
      `Covered duration${timeUnit ? ` (${timeUnit})` : ''}`,
      `eligible ${displayNumber(eligDur, 4)} · excluded ${displayNumber(exclDur, 4)}`,
      `unbridged gap: ${displayNumber(gapDur, 4)} · gaps=${displayNumber(reconciliation.gap_count, 0)}, restarts=${displayNumber(reconciliation.restart_break_count, 0)}, overlaps=${displayNumber(reconciliation.overlapping_interval_count, 0)}`,
    ])
  }
  if (Object.keys(flagCounts).length > 0) {
    recRows.push(['Additional flags', formatRecordCounts(flagCounts), 'Non-excluding observation annotations'])
  }
  panels.push({
    kind: 'summary-table',
    title: 'Denominator reconciliation & provenance',
    purpose: 'Documents exact observation and duration reconciliation, exclusions, and declared sampling assumptions from the persisted Toolkit run.',
    columns: ['Field', 'Value', 'Detail'],
    rows: recRows,
  })

  const metrics: VisualizationMetric[] = [
    metric('Eligible / Selected', `${eligibleCount} / ${selectedUnique}`, eligibleCount > 0 ? 'neutral' : 'warning', `${excludedCount} excluded`),
    metric('Sampling basis', samplingBasis.replaceAll('_', ' '), 'neutral', `unit: ${unitOfIndep}`),
  ]
  if (headlineState !== null) {
    const ciDetail = headlineState.ciLow !== null && headlineState.ciHigh !== null
      ? `[${formatOccupancyPercent(headlineState.ciLow)}, ${formatOccupancyPercent(headlineState.ciHigh)}] (${headlineState.method})`
      : headlineState.unavail
        ? `CI unavailable: ${headlineState.unavail}`
        : headlineState.method
    metrics.push(
      metric(
        singleDefaultGroup ? `Occupancy (${headlineState.state})` : `${headlineState.group} · ${headlineState.state}`,
        formatOccupancyPercent(headlineState.fraction),
        'neutral',
        ciDetail,
      ),
    )
  }
  if (headlineContrast !== null) {
    const cDetail = headlineContrast.ciLow !== null && headlineContrast.ciHigh !== null
      ? `[${formatSignedPercentagePoints(headlineContrast.ciLow)}, ${formatSignedPercentagePoints(headlineContrast.ciHigh)}]`
      : headlineContrast.unavail
        ? `CI unavailable: ${headlineContrast.unavail}`
        : 'point estimate only'
    metrics.push(
      metric(
        `Contrast (${headlineContrast.label})`,
        formatSignedPercentagePoints(headlineContrast.difference),
        'neutral',
        cDetail,
      ),
    )
  }
  metrics.push(
    metric('Interval coverage', formatOccupancyPercent(coverage), 'neutral', `α = ${displayNumber(alpha, 3)}`),
  )

  const notes = [...new Set([...warningsFrom(result), ...diagnostics])]

  return {
    family: 'descriptive statistics',
    title: `State occupancy (${samplingBasis.replaceAll('_', ' ')} · ${eventMode})`,
    subtitle: `${groups.length} group(s) · ${categories.length || occupancyRows.length} state(s) · unit: ${unitOfIndep} · coverage ${formatOccupancyPercent(coverage)}`,
    metrics,
    panels,
    notes,
  }
}

export function buildVisualization(
  toolId: string,
  request: JsonObject,
  executionResponse: unknown,
): VisualizationModel {
  const result = extractResult(executionResponse)
  if (toolId === 'descriptive.summary') return descriptiveSummaryVisualization(result)
  if (toolId === 'descriptive.state_occupancy') return stateOccupancyVisualization(result)
  if (toolId === 'descriptive.hierarchical_summary') return hierarchicalSummaryVisualization(result)
  if (toolId === 'inference.correlation_matrix') return correlationMatrixVisualization(result)
  if (toolId === 'inference.distribution_comparison') return distributionComparisonVisualization(request, result)
  if (toolId === 'inference.binomial_exact') return binomialExactVisualization(result)
  if (toolId === 'inference.hypergeometric_enrichment') return hypergeometricEnrichmentVisualization(result)
  if (toolId === 'inference.two_proportion_test') return twoProportionTestVisualization(result)
  if (toolId === 'models.logistic_regression') return logisticRegressionVisualization(result)
  if (toolId === 'multivariate.distance_clustering') return distanceClusteringVisualization(result)
  if (toolId === 'multivariate.pca') return pcaVisualization(result)
  if (toolId === 'ranking.classification_metrics') return classificationMetricsVisualization(result)
  if (toolId === 'ranking.pareto_front') return paretoFrontVisualization(request, result)
  if (toolId === 'timeseries.convergence_diagnostics') return convergenceDiagnosticsVisualization(result)
  if (toolId.startsWith('inference.') && !LEGACY_INFERENCE_IDS.has(toolId)) {
    return expandedInferenceVisualization(toolId, request, result)
  }
  if (toolId.startsWith('inference.')) return inferenceVisualization(toolId, request, result)
  if (toolId === 'models.multiple_ols' || toolId === 'models.linear_mixed_effects' || toolId === 'models.robust_linear') {
    return expandedModelVisualization(request, result)
  }
  if (toolId === 'models.simple_ols') return regressionVisualization(request, result)
  if (toolId === 'quality.individuals_limits') return controlVisualization(request, result)
  if (toolId.endsWith('_capability')) return capabilityVisualization(request, result)
  if (toolId === 'doe.generate_design') return designVisualization(request, result)
  if (toolId === 'doe.fit_quadratic_response_surface') {
    return responseSurfaceVisualization(request, result)
  }
  return {
    family: 'generic',
    title: 'Analysis completed',
    subtitle: 'The registered tool returned a structured result.',
    metrics: [],
    panels: [],
    notes: warningsFrom(result),
  }
}
