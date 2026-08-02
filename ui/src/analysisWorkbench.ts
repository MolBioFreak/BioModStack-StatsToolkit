export type JsonObject = Record<string, unknown>

type SchemaProperty = {
  type?: string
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

const FIELD_LABELS: Record<string, string> = {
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
  labels: 'Comparison labels',
  sample1: 'Sample 1',
  sample2: 'Sample 2',
  group_ids: 'Grouping IDs',
  numeric_predictors: 'Numeric predictor table',
  categorical_predictors: 'Categorical predictor table',
  random_slope_predictors: 'Random-slope predictor table',
  interactions: 'Interactions',
}

const FIELD_HELP: Record<string, string> = {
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

export function buildGuidedFields(
  _toolId: string,
  schema: RequestSchema,
  request: JsonObject,
): GuidedField[] {
  const required = new Set(Array.isArray(schema.required) ? schema.required.filter(String) : [])
  return Object.entries(schema.properties ?? {}).map(([key, property]) => {
    const options = Array.isArray(property.enum) ? property.enum.map(String) : []
    let kind: GuidedField['kind'] = 'text'
    let value: GuidedField['value'] = typeof request[key] === 'number' ? (request[key] as number) : ''
    if (options.length > 0) {
      kind = 'select'
      value = typeof request[key] === 'string' ? request[key] : (options[0] ?? '')
    } else if (property.type === 'number' || property.type === 'integer') {
      kind = 'number'
    } else if (property.type === 'boolean') {
      kind = 'boolean'
      value = typeof request[key] === 'boolean' ? String(request[key]) : 'false'
    } else if (property.type === 'array' && property.items?.type === 'number') {
      kind = 'numeric-series'
      value = numberArray(request[key]).join('\n')
    } else if (property.type === 'array' && property.items?.type === 'string') {
      kind = 'string-series'
      value = formatStringSeries(request[key])
    } else if (property.type === 'array' && property.items?.type === 'object') {
      kind = key === 'design_rows' ? 'design-table' : 'record-table'
      value = formatDesignRows(request[key])
    } else if (property.type === 'array' || property.type === 'object') {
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
    next[field.key] = parseNumericSeries(source)
    return next
  }
  if (field.kind === 'string-series') {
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
    try {
      next[field.key] = JSON.parse(source) as unknown
    } catch {
      throw new Error(`${field.label} must be valid JSON`)
    }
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

function inferenceVisualization(
  toolId: string,
  request: JsonObject,
  result: JsonObject,
): VisualizationModel {
  const significant = result.significant === true
  const estimates = objectValue(result.estimates)
  const groups: Array<{ label: string; values: number[]; mean?: number }> = []
  if (toolId === 'inference.one_sample_t') {
    groups.push({ label: 'Sample', values: numberArray(request.values), mean: finiteNumber(estimates.sample_mean) ?? undefined })
  } else if (toolId === 'inference.paired_t') {
    groups.push(
      { label: 'Before', values: numberArray(request.before), mean: finiteNumber(estimates.mean_before) ?? undefined },
      { label: 'After', values: numberArray(request.after), mean: finiteNumber(estimates.mean_after) ?? undefined },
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
      title: toolId === 'inference.paired_t' ? 'Before and after means' : 'Group mean comparison',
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
    panels.push({
      kind: 'paired-lines',
      title: 'Within-pair direction and magnitude',
      purpose: 'Connects measurements from the same experimental unit so direction, consistency, and unusually large pairwise changes remain visible instead of being collapsed into group means.',
      yLabel: 'Observed measurement',
      pairs: before.map((value, index) => ({ index: index + 1, before: value, after: after[index] })),
    })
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
  return {
    family: 'regression',
    title: 'Linear model fit',
    subtitle: `ŷ = ${displayNumber(result.intercept)} + ${displayNumber(result.slope)}x`,
    metrics: [
      metric('R²', result.r_squared, 'positive'),
      metric('Adjusted R²', result.adjusted_r_squared),
      metric('Slope', result.slope),
      metric('Slope SE', result.slope_standard_error, 'neutral', 'Uncertainty of the slope estimate'),
      metric('Slope p-value', result.slope_p_value),
    ],
    panels: [
      {
        kind: 'scatter-fit',
        title: 'Observed response with fitted relationship',
        purpose: 'Checks whether the fitted linear trend follows the actual observations across the predictor range; large vertical gaps are model errors and sparse X coverage limits interpretation.',
        xLabel: 'Predictor (X)',
        yLabel: 'Observed response (Y)',
        observed: xValues.map((x, index) => ({ x, y: yValues[index] })),
        fitted: xValues.map((x, index) => ({ x, y: fitted[index] })),
      },
      {
        kind: 'residuals',
        title: 'Residuals versus fitted response',
        purpose: 'Tests model adequacy: residuals should form an unstructured cloud around zero. Curvature, funnels, or isolated residuals indicate nonlinearity, unequal variance, or influential observations.',
        xLabel: 'Fitted response',
        yLabel: 'Residual (observed − fitted)',
        points: fitted.map((x, index) => ({ x, y: residuals[index], index: index + 1 })),
        referenceLines: [{ axis: 'y', value: 0, label: 'Zero residual' }],
      },
    ],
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
    panels: [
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
    ],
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
  panels.push(
    {
      kind: 'observed-fitted',
      title: 'Observed versus fitted response',
      purpose: 'Checks overall predictive agreement. Runs near the diagonal are reproduced well; systematic offsets or isolated points reveal lack of fit that R² alone can conceal.',
      xLabel: 'Observed response',
      yLabel: 'Fitted response',
      points: response.map((observed, index) => ({ observed, fitted: fitted[index], run: index + 1 })),
    },
    {
      kind: 'residuals',
      title: 'Residuals by experimental run',
      purpose: 'Checks run-order structure and unequal error. Residuals should vary without trend around zero; sequences, curvature, or extreme runs require investigation before optimization.',
      xLabel: 'Experimental run',
      yLabel: 'Residual (observed − fitted)',
      points: residuals.map((value, index) => ({ x: index + 1, y: value, index: index + 1 })),
      referenceLines: [{ axis: 'y', value: 0, label: 'Zero residual' }],
    },
    {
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
    },
  )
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

export function buildAnalysisCsv(
  toolId: string,
  request: JsonObject,
  executionResponse: unknown,
): string {
  const result = objectValue(objectValue(executionResponse).result)
  if (toolId === 'models.simple_ols') {
    const x = numberArray(request.x_values)
    const y = numberArray(request.y_values)
    const fitted = numberArray(result.fitted)
    const residuals = numberArray(result.residuals)
    return csvTable(
      ['index', 'x', 'y', 'fitted', 'residual'],
      x.map((value, index) => [index + 1, value, y[index], fitted[index], residuals[index]]),
    )
  }
  if (toolId === 'quality.individuals_limits') {
    const values = numberArray(request.values)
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
  if (toolId === 'inference.paired_t') {
    const before = numberArray(request.before)
    const after = numberArray(request.after)
    return csvTable(
      ['pair', 'before', 'after', 'difference'],
      before.map((value, index) => [index + 1, value, after[index], after[index] - value]),
    )
  }
  if (toolId === 'inference.welch_t') {
    const group1 = numberArray(request.group1)
    const group2 = numberArray(request.group2)
    const length = Math.max(group1.length, group2.length)
    return csvTable(
      ['index', 'group1', 'group2'],
      Array.from({ length }, (_, index) => [index + 1, group1[index], group2[index]]),
    )
  }
  if (toolId === 'inference.one_sample_t') {
    return csvTable(
      ['index', 'value', 'population_mean'],
      numberArray(request.values).map((value, index) => [index + 1, value, request.population_mean]),
    )
  }
  return csvTable(['key', 'value'], Object.entries(result))
}

const LEGACY_INFERENCE_IDS = new Set([
  'inference.one_sample_t', 'inference.paired_t', 'inference.welch_t',
])

function expandedInferenceVisualization(
  toolId: string,
  request: JsonObject,
  result: JsonObject,
): VisualizationModel {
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

export function buildVisualization(
  toolId: string,
  request: JsonObject,
  executionResponse: unknown,
): VisualizationModel {
  const response = objectValue(executionResponse)
  const result = objectValue(response.result)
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
