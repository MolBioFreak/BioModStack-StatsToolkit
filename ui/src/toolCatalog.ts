import {
  buildGuidedFields,
  FIELD_HELP,
  FIELD_LABELS,
  type GuidedField,
  type JsonObject,
} from './analysisWorkbench.js'
import type { CompletedRunDetail, RunDetail } from './durableApi.js'

export type ToolPresentation = {
  label: string
  family: (typeof FAMILY_ORDER)[number]
  short: string
}

export const FAMILY_ORDER = [
  'Descriptive statistics',
  'Statistical inference',
  'Regression & Models',
  'Multivariate',
  'Ranking & Screening',
  'Time Series',
  'Quality engineering',
  'Design of experiments',
] as const

export const TOOL_PRESENTATION: Record<string, ToolPresentation> = {
  'descriptive.summary': {
    label: 'Descriptive summary',
    family: 'Descriptive statistics',
    short: 'Per-column count, missingness, mean, median, sample SD, quartiles, IQR, and optional histograms.',
  },
  'descriptive.hierarchical_summary': {
    label: 'Hierarchical stratified summary',
    family: 'Descriptive statistics',
    short: 'Two-level stratified summary over an expected (outer, inner) grid with support fractions and variance.',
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
  'inference.one_way_anova': {
    label: 'One-way ANOVA',
    family: 'Statistical inference',
    short: 'Compare three or more groups with Welch or classical ANOVA and declared post-hoc tests.',
  },
  'inference.factorial_anova': {
    label: 'Two-factor ANOVA',
    family: 'Statistical inference',
    short: 'Estimate two fixed effects and their bounded interaction.',
  },
  'inference.repeated_measures_anova': {
    label: 'Repeated-measures ANOVA',
    family: 'Statistical inference',
    short: 'Analyze one balanced within-subject factor with sphericity diagnostics.',
  },
  'inference.adjust_p_values': {
    label: 'Multiple-testing adjustment',
    family: 'Statistical inference',
    short: 'Apply Holm or Benjamini–Hochberg correction to declared comparisons.',
  },
  'inference.mann_whitney_u': {
    label: 'Mann–Whitney comparison',
    family: 'Statistical inference',
    short: 'Compare two independent samples by ranks.',
  },
  'inference.wilcoxon_signed_rank': {
    label: 'Wilcoxon paired comparison',
    family: 'Statistical inference',
    short: 'Compare paired measurements by signed ranks.',
  },
  'inference.kruskal_wallis': {
    label: 'Kruskal–Wallis comparison',
    family: 'Statistical inference',
    short: 'Compare several groups by ranks with optional Dunn–Holm follow-up.',
  },
  'inference.permutation_test': {
    label: 'Permutation test',
    family: 'Statistical inference',
    short: 'Run deterministic bounded randomization inference.',
  },
  'inference.bootstrap_interval': {
    label: 'Bootstrap interval',
    family: 'Statistical inference',
    short: 'Estimate a deterministic bounded confidence interval.',
  },
  'inference.binomial_exact': {
    label: 'Exact binomial test',
    family: 'Statistical inference',
    short: 'Exact binomial p-value, Clopper-Pearson CI, and fold enrichment.',
  },
  'inference.correlation_matrix': {
    label: 'Correlation matrix',
    family: 'Statistical inference',
    short: 'Pairwise Pearson, Spearman, or Kendall correlations with FDR adjustment.',
  },
  'inference.distribution_comparison': {
    label: 'Distribution comparison',
    family: 'Statistical inference',
    short: 'Compare continuous or discrete distributions via KS, Wasserstein, JS, and KL.',
  },
  'inference.hypergeometric_enrichment': {
    label: 'Hypergeometric enrichment',
    family: 'Statistical inference',
    short: 'Exact hypergeometric over- or under-representation enrichment test.',
  },
  'inference.two_proportion_test': {
    label: 'Two-proportion test',
    family: 'Statistical inference',
    short: 'Compare two proportions via Fisher exact or pooled-proportion z-test.',
  },
  'models.simple_ols': {
    label: 'Linear regression',
    family: 'Regression & Models',
    short: 'Fit and diagnose a simple X-to-Y linear model.',
  },
  'models.multiple_ols': {
    label: 'Multiple regression',
    family: 'Regression & Models',
    short: 'Fit typed numeric and categorical predictors with bounded interactions and HC3 inference.',
  },
  'models.linear_mixed_effects': {
    label: 'Mixed-effects regression',
    family: 'Regression & Models',
    short: 'Fit a Gaussian grouped model with random intercepts and bounded random slopes.',
  },
  'models.robust_linear': {
    label: 'Robust regression',
    family: 'Regression & Models',
    short: 'Fit an M-estimator while preserving full residual and influence diagnostics.',
  },
  'models.logistic_regression': {
    label: 'Logistic regression',
    family: 'Regression & Models',
    short: 'Binary logistic regression with odds ratios, CIs, and ROC-AUC.',
  },
  'multivariate.distance_clustering': {
    label: 'Distance clustering & MDS',
    family: 'Multivariate',
    short: 'Hierarchical or DBSCAN clustering on distance matrices with medoids, silhouette, and MDS.',
  },
  'multivariate.pca': {
    label: 'Principal component analysis',
    family: 'Multivariate',
    short: 'Sign-deterministic SVD PCA scores, loadings, and explained variance.',
  },
  'ranking.classification_metrics': {
    label: 'Classification & screening metrics',
    family: 'Ranking & Screening',
    short: 'ROC-AUC with DeLong CI, PR-AUC, Youden J, enrichment factors, and top-k recall.',
  },
  'ranking.pareto_front': {
    label: 'Pareto front ranking',
    family: 'Ranking & Screening',
    short: 'Non-dominated Pareto front sorting, crowding distance, and desirability.',
  },
  'timeseries.convergence_diagnostics': {
    label: 'Convergence diagnostics',
    family: 'Time Series',
    short: 'Autocorrelation time, Flyvbjerg-Petersen block SEM, Geweke z, changepoint, and drift.',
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
}

export function groupToolsByFamily<T extends { id: string }>(tools: readonly T[]): Array<[string, T[]]> {
  const groups = new Map<string, T[]>()
  for (const family of FAMILY_ORDER) groups.set(family, [])
  for (const tool of tools) {
    const family = TOOL_PRESENTATION[tool.id]?.family ?? 'Other'
    groups.set(family, [...(groups.get(family) ?? []), tool])
  }
  return [...groups.entries()].filter(([, familyTools]) => familyTools.length > 0)
}

function isRecord(value: unknown): value is JsonObject {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

export function canVisualizeRun(run: RunDetail | null): run is CompletedRunDetail {
  if (!run || run.status !== 'completed' || !run.tool_id) return false
  const hasInlineInputs = Boolean(run.request && isRecord(run.request.inputs))
  return hasInlineInputs || run.dataset_version_id !== null
}

export function visualizationRequestFromRun(run: RunDetail | null): JsonObject {
  if (!run?.request) return {}
  if (isRecord(run.request.inputs)) return run.request.inputs
  if (isRecord(run.request.parameters)) return run.request.parameters
  return {}
}

export type DatasetVariableRole = {
  key: string
  label: string
  mode: 'single' | 'multi'
  required: boolean
  help: string
}

export type DatasetBindingDescriptor = {
  roles: DatasetVariableRole[]
  parameterSchema: { required: string[]; properties: Record<string, Record<string, unknown>> }
  parameterFields: GuidedField[]
  initialParameters: JsonObject
}

const PARAMETER_ONLY_KEYS = new Set([
  'level_order',
  'factor_a_level_order',
  'factor_b_level_order',
  'level_orders',
  'reference_levels',
  'categorical_level_order',
  'interactions',
  'feature_names',
  'enrichment_fractions',
  'top_k',
  'histogram_range',
  'expected',
])

function primarySchemaType(rawType: unknown): string | undefined {
  if (typeof rawType === 'string') return rawType
  if (Array.isArray(rawType)) {
    return rawType.find((item): item is string => typeof item === 'string' && item !== 'null')
  }
  return undefined
}

function titleCase(value: string): string {
  return value.replaceAll('_', ' ').replace(/\b\w/g, (char) => char.toUpperCase())
}

function classifySchemaProperty(key: string, property: JsonObject): 'single' | 'multi' | 'parameter' {
  if (PARAMETER_ONLY_KEYS.has(key)) return 'parameter'
  const type = primarySchemaType(property.type)
  if (type === 'object' && isRecord(property.additionalProperties)) {
    const valueType = primarySchemaType(property.additionalProperties.type)
    if (valueType === 'array') return 'multi'
    return 'parameter'
  }
  if (type === 'array' && isRecord(property.items)) {
    const itemType = primarySchemaType(property.items.type)
    if (itemType === 'array') return 'multi'
    if (itemType === 'object') {
      return property.items.additionalProperties === false ? 'parameter' : 'multi'
    }
    if (itemType === 'number' || itemType === 'integer' || itemType === 'string') {
      return 'single'
    }
  }
  return 'parameter'
}

export function describeDatasetBinding(
  toolId: string,
  schema: Record<string, unknown>,
  exampleRequest: JsonObject = {},
): DatasetBindingDescriptor {
  const requiredList = Array.isArray(schema.required) ? schema.required.map(String) : []
  const requiredSet = new Set(requiredList)
  const properties = isRecord(schema.properties) ? schema.properties : {}
  const roles: DatasetVariableRole[] = []
  const paramProperties: Record<string, Record<string, unknown>> = {}
  const paramRequired: string[] = []
  const initialParameters: JsonObject = {}

  for (const [key, rawProperty] of Object.entries(properties)) {
    const property = isRecord(rawProperty) ? rawProperty : {}
    const classification = classifySchemaProperty(key, property)
    if (classification === 'single' || classification === 'multi') {
      roles.push({
        key,
        label: FIELD_LABELS[key] ?? titleCase(key),
        mode: classification,
        required: requiredSet.has(key),
        help: FIELD_HELP[key] ?? (
          classification === 'multi'
            ? 'Select one or more dataset columns for this variable group.'
            : 'Select one dataset column for this variable.'
        ),
      })
    } else {
      paramProperties[key] = property
      if (requiredSet.has(key)) paramRequired.push(key)
      if (exampleRequest[key] !== undefined) {
        initialParameters[key] = structuredClone(exampleRequest[key])
      } else if (Array.isArray(property.enum) && property.enum.length > 0) {
        initialParameters[key] = property.enum[0]
      } else if (primarySchemaType(property.type) === 'boolean') {
        initialParameters[key] = false
      }
    }
  }

  const parameterSchema = { required: paramRequired, properties: paramProperties }
  const parameterFields = buildGuidedFields(toolId, parameterSchema, initialParameters)
  return { roles, parameterSchema, parameterFields, initialParameters }
}

export function buildDatasetRunSpec(
  roles: readonly DatasetVariableRole[],
  bindings: Record<string, string[]>,
  parameters: JsonObject,
): { variables: Record<string, string[]>; parameters: JsonObject } {
  const variables: Record<string, string[]> = {}
  for (const role of roles) {
    const selected = [...new Set((bindings[role.key] ?? []).map((id) => id.trim()).filter(Boolean))]
    if (selected.length === 0) {
      if (role.required) {
        throw new Error(`Select at least one dataset column for ${role.label}.`)
      }
      continue
    }
    variables[role.key] = role.mode === 'single' ? [selected[0]] : selected
  }
  if (Object.keys(variables).length === 0) {
    throw new Error('Bind at least one dataset column before running a dataset-backed analysis.')
  }
  const cleanParameters: JsonObject = {}
  for (const [key, value] of Object.entries(parameters)) {
    if (value !== undefined && value !== '') cleanParameters[key] = structuredClone(value)
  }
  return { variables, parameters: cleanParameters }
}
