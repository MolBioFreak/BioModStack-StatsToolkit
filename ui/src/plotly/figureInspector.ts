import type { Annotations, Shape } from 'plotly.js'
import type { VisualizationPanel } from '../analysisWorkbench.js'

export type ScaleMode = 'linear' | 'log'
export type PaletteId = 'okabe-ito' | 'viridis' | 'cividis' | 'plasma' | 'rdbu' | 'portland'
export type GroupStyle = 'box-beeswarm' | 'violin-box' | 'bar-error'
export type ErrorBarMode = 'sd' | 'sem' | 'ci95'
export type SurfaceMode = 'contour' | 'surface3d'
export type HeatmapOrderMode = 'original' | 'clustered'
export type ExportDpiScale = 1 | 2 | 3

export type PaletteSpec = {
  id: PaletteId
  label: string
  kind: 'qualitative' | 'sequential' | 'diverging'
  colors: readonly string[]
  colorscale: ReadonlyArray<readonly [number, string]>
  divergingColorscale?: ReadonlyArray<readonly [number, string]>
}

export type FigureInspectorState = {
  title: string
  subtitle: string
  caption: string
  xLabel: string
  yLabel: string
  xScale: ScaleMode
  yScale: ScaleMode
  binCount: number | null
  palette: PaletteId
  groupStyle: GroupStyle
  errorBarMode: ErrorBarMode
  showSignificanceBrackets: boolean
  surfaceMode: SurfaceMode
  heatmapOrder: HeatmapOrderMode
  fontSize: number
  exportDpi: ExportDpiScale
}

export type FigureModelContext = {
  pValue?: number | null
  alpha?: number
  modelTitle?: string
  modelSubtitle?: string
}

export type InspectorCapabilities = {
  supportsXScale: boolean
  supportsYScale: boolean
  supportsBins: boolean
  supportsGroupStyle: boolean
  supportsErrorBarMode: boolean
  supportsSignificanceBrackets: boolean
  supportsSurfaceMode: boolean
  supportsHeatmapOrder: boolean
}

export type GroupSummaryStats = {
  n: number
  mean: number | null
  sd: number
  sem: number
  ci95: number
  error: number
  min: number | null
  max: number | null
  q1: number | null
  median: number | null
  q3: number | null
}

export type SignificanceComparison = {
  groupA: string
  groupB: string
  pValue: number
  alpha: number
  label?: string
}

export type SignificanceBracketsResult = {
  shapes: Partial<Shape>[]
  annotations: Partial<Annotations>[]
  extendedMax: number
}

export const PALETTE_IDS: readonly PaletteId[] = [
  'okabe-ito',
  'viridis',
  'cividis',
  'plasma',
  'rdbu',
  'portland',
]

export const PALETTES: Record<PaletteId, PaletteSpec> = {
  'okabe-ito': {
    id: 'okabe-ito',
    label: 'Okabe-Ito (Colorblind-safe)',
    kind: 'qualitative',
    colors: ['#0072B2', '#E69F00', '#009E73', '#D55E00', '#CC79A7', '#56B4E9', '#F0E442', '#332288'],
    colorscale: [
      [0.0, '#00224e'],
      [0.25, '#0072B2'],
      [0.5, '#009E73'],
      [0.75, '#E69F00'],
      [1.0, '#F0E442'],
    ],
    divergingColorscale: [
      [0.0, '#D55E00'],
      [0.25, '#E69F00'],
      [0.5, '#F4F6F8'],
      [0.75, '#56B4E9'],
      [1.0, '#0072B2'],
    ],
  },
  viridis: {
    id: 'viridis',
    label: 'Viridis',
    kind: 'sequential',
    colors: ['#440154', '#3B528B', '#21918C', '#5EC962', '#FDE725', '#2C728E', '#8FD744', '#472D7B'],
    colorscale: [
      [0.0, '#440154'],
      [0.14, '#482475'],
      [0.29, '#414487'],
      [0.43, '#2A788E'],
      [0.57, '#22A884'],
      [0.71, '#44BF70'],
      [0.86, '#7AD151'],
      [1.0, '#FDE725'],
    ],
  },
  cividis: {
    id: 'cividis',
    label: 'Cividis (CVD-optimized)',
    kind: 'sequential',
    colors: ['#00224E', '#2A406C', '#585E6F', '#7F7D75', '#ABA071', '#D9C65F', '#FEE838', '#42506E'],
    colorscale: [
      [0.0, '#00224E'],
      [0.2, '#223D6C'],
      [0.4, '#545B6E'],
      [0.6, '#7F7D75'],
      [0.8, '#B7AA6C'],
      [1.0, '#FEE838'],
    ],
  },
  plasma: {
    id: 'plasma',
    label: 'Plasma',
    kind: 'sequential',
    colors: ['#0D0887', '#5302A3', '#8B0AA5', '#B83289', '#DB5C68', '#F48849', '#FEBC2A', '#F0F921'],
    colorscale: [
      [0.0, '#0D0887'],
      [0.17, '#5302A3'],
      [0.33, '#8B0AA5'],
      [0.5, '#B83289'],
      [0.67, '#DB5C68'],
      [0.83, '#F48849'],
      [1.0, '#F0F921'],
    ],
  },
  rdbu: {
    id: 'rdbu',
    label: 'RdBu (Diverging)',
    kind: 'diverging',
    colors: ['#2166AC', '#B2182B', '#67A9CF', '#EF8A62', '#4393C3', '#D6604D', '#92C5DE', '#F4A582'],
    colorscale: [
      [0.0, '#B2182B'],
      [0.17, '#D6604D'],
      [0.33, '#F4A582'],
      [0.5, '#F7F7F7'],
      [0.67, '#92C5DE'],
      [0.83, '#4393C3'],
      [1.0, '#2166AC'],
    ],
    divergingColorscale: [
      [0.0, '#B2182B'],
      [0.17, '#D6604D'],
      [0.33, '#F4A582'],
      [0.5, '#F7F7F7'],
      [0.67, '#92C5DE'],
      [0.83, '#4393C3'],
      [1.0, '#2166AC'],
    ],
  },
  portland: {
    id: 'portland',
    label: 'Portland',
    kind: 'diverging',
    colors: ['#0C3383', '#0A88BA', '#F2D338', '#F28F38', '#D91E1E', '#3A6EA5', '#E0A800', '#C44536'],
    colorscale: [
      [0.0, '#0C3383'],
      [0.25, '#0A88BA'],
      [0.5, '#F2D338'],
      [0.75, '#F28F38'],
      [1.0, '#D91E1E'],
    ],
    divergingColorscale: [
      [0.0, '#0C3383'],
      [0.25, '#0A88BA'],
      [0.5, '#F2D338'],
      [0.75, '#F28F38'],
      [1.0, '#D91E1E'],
    ],
  },
}

export const GROUP_STYLES: ReadonlyArray<{ value: GroupStyle; label: string }> = [
  { value: 'box-beeswarm', label: 'Box + Beeswarm' },
  { value: 'violin-box', label: 'Violin + Box' },
  { value: 'bar-error', label: 'Bar + Error' },
]

export const ERROR_BAR_MODES: ReadonlyArray<{ value: ErrorBarMode; label: string }> = [
  { value: 'sd', label: 'SD' },
  { value: 'sem', label: 'SEM' },
  { value: 'ci95', label: '95% CI' },
]

export const SURFACE_MODES: ReadonlyArray<{ value: SurfaceMode; label: string }> = [
  { value: 'contour', label: '2D Contour' },
  { value: 'surface3d', label: '3D Surface' },
]

export const HEATMAP_ORDER_MODES: ReadonlyArray<{ value: HeatmapOrderMode; label: string }> = [
  { value: 'original', label: 'Original order' },
  { value: 'clustered', label: 'Clustered (seriated)' },
]

export const EXPORT_DPI_OPTIONS: ReadonlyArray<{ value: ExportDpiScale; label: string; dpi: number }> = [
  { value: 1, label: '100 DPI (1x)', dpi: 100 },
  { value: 2, label: '200 DPI (2x)', dpi: 200 },
  { value: 3, label: '300 DPI (3x)', dpi: 300 },
]

export const ALERT_COLOR = '#D55E00'
export const MUTED_COLOR = '#94A3B8'
export const REFERENCE_COLOR = '#E69F00'

// Two-tailed 95% Student-t critical values for df = 1..30 (exact to 4 decimal places)
const T_CRIT_95_TABLE: readonly number[] = [
  0, 12.7062, 4.3027, 3.1824, 2.7764, 2.5706, 2.4469, 2.3646, 2.306, 2.2622, 2.2281,
  2.201, 2.1788, 2.1604, 2.1448, 2.1314, 2.1199, 2.1098, 2.1009, 2.093, 2.086,
  2.0796, 2.0739, 2.0687, 2.0639, 2.0595, 2.0555, 2.0518, 2.0484, 2.0452, 2.0423,
]

export function tCritical95(df: number): number {
  if (!Number.isFinite(df) || df <= 0) return 1.95996
  const rounded = Math.round(df)
  if (rounded >= 1 && rounded <= 30) return T_CRIT_95_TABLE[rounded]
  const z = 1.959964
  const z3 = z * z * z
  const z5 = z3 * z * z
  return z + (z3 + z) / (4 * df) + (5 * z5 + 16 * z3 + 3 * z) / (96 * df * df)
}

export function getPalette(id: PaletteId): PaletteSpec {
  return PALETTES[id] ?? PALETTES['okabe-ito']
}

export function paletteColor(paletteId: PaletteId, index: number): string {
  const palette = getPalette(paletteId)
  const safeIdx = ((Math.trunc(index) % palette.colors.length) + palette.colors.length) % palette.colors.length
  return palette.colors[safeIdx]
}

export function paletteColorscale(paletteId: PaletteId, diverging = false): Array<[number, string]> {
  const palette = getPalette(paletteId)
  const source = diverging && palette.divergingColorscale ? palette.divergingColorscale : palette.colorscale
  return source.map(([stop, hex]) => [stop, hex])
}

export function dpiScaleToLabel(scale: ExportDpiScale): string {
  const match = EXPORT_DPI_OPTIONS.find((item) => item.value === scale)
  return match ? match.label : '300 DPI (3x)'
}

export function sanitizeExportFilename(title: string, fallback = 'bms-stats-figure'): string {
  const cleaned = title
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 64)
  return cleaned || fallback
}

export function getInspectorCapabilities(panelKind: string): InspectorCapabilities {
  const categoricalX = new Set([
    'distribution',
    'comparison',
    'paired-lines',
    'paired-delta',
    'factorial-heatmap',
    'interaction-plot',
    'design-matrix',
    'correlation-heatmap',
    'bar-chart',
    'scree-chart',
    'histogram-grid',
  ])
  const categoricalY = new Set([
    'design-matrix',
    'factorial-heatmap',
    'correlation-heatmap',
    'coefficient-bars',
    'range-intervals',
    'capability-strip',
    'histogram-grid',
  ])
  return {
    supportsXScale: !categoricalX.has(panelKind),
    supportsYScale: !categoricalY.has(panelKind),
    supportsBins: panelKind === 'histogram-grid' || panelKind === 'dual-histogram',
    supportsGroupStyle: panelKind === 'distribution' || panelKind === 'comparison',
    supportsErrorBarMode: panelKind === 'distribution' || panelKind === 'comparison',
    supportsSignificanceBrackets: panelKind === 'distribution' || panelKind === 'comparison' || panelKind === 'paired-lines',
    supportsSurfaceMode: panelKind === 'surface-map',
    supportsHeatmapOrder: panelKind === 'correlation-heatmap',
  }
}

function stringField(panel: VisualizationPanel, key: string): string {
  const value = panel[key]
  return typeof value === 'string' && value.trim().length > 0 ? value.trim() : ''
}

function inferDefaultXLabel(panel: VisualizationPanel): string {
  if (panel.kind === 'distribution') return 'Group'
  if (panel.kind === 'comparison') return 'Condition'
  if (panel.kind === 'paired-lines') return 'Condition'
  if (panel.kind === 'paired-delta') return stringField(panel, 'xLabel') || 'Pair'
  if (panel.kind === 'factorial-heatmap') return stringField(panel, 'xLabel') || 'Factor B'
  if (panel.kind === 'interaction-plot') return stringField(panel, 'xLabel') || 'Factor B'
  if (panel.kind === 'design-matrix') return 'Factor'
  if (panel.kind === 'correlation-heatmap') return 'Variable'
  if (panel.kind === 'scree-chart') return 'Principal component'
  if (panel.kind === 'bar-chart') return stringField(panel, 'xLabel') || 'Category'
  if (panel.kind === 'coefficient-bars') return stringField(panel, 'xLabel') || 'Coefficient estimate'
  if (panel.kind === 'range-intervals') return stringField(panel, 'xLabel') || 'Estimate'
  if (panel.kind === 'capability-strip') return stringField(panel, 'xLabel') || 'Measured value'
  if (panel.kind === 'acf-bars') return stringField(panel, 'xLabel') || 'Lag'
  if (panel.kind === 'roc-curve') return stringField(panel, 'xLabel') || 'False positive rate (FPR)'
  if (panel.kind === 'pr-curve') return stringField(panel, 'xLabel') || 'Recall'
  if (panel.kind === 'block-sem') return stringField(panel, 'xLabel') || 'Block size'
  if (panel.kind === 'dual-histogram') return stringField(panel, 'xLabel') || 'Value'
  if (panel.kind === 'pareto-scatter') return stringField(panel, 'xLabel') || 'Objective 1'
  if (panel.kind === 'cluster-scatter') return stringField(panel, 'xLabel') || 'Axis 1'
  if (panel.kind === 'observed-fitted') return stringField(panel, 'xLabel') || 'Observed'
  return stringField(panel, 'xLabel') || 'X'
}

function inferDefaultYLabel(panel: VisualizationPanel): string {
  if (panel.kind === 'distribution') return stringField(panel, 'yLabel') || stringField(panel, 'xLabel') || 'Observed measurement'
  if (panel.kind === 'comparison') return stringField(panel, 'yLabel') || 'Estimated mean'
  if (panel.kind === 'paired-lines') return stringField(panel, 'yLabel') || 'Observed measurement'
  if (panel.kind === 'paired-delta') return stringField(panel, 'yLabel') || 'Delta (after − before)'
  if (panel.kind === 'factorial-heatmap') return stringField(panel, 'yLabel') || 'Factor A'
  if (panel.kind === 'interaction-plot') return stringField(panel, 'yLabel') || 'Cell mean (± SE)'
  if (panel.kind === 'design-matrix') return 'Run'
  if (panel.kind === 'correlation-heatmap') return 'Variable'
  if (panel.kind === 'coefficient-bars') return 'Term'
  if (panel.kind === 'range-intervals') return 'Item'
  if (panel.kind === 'capability-strip') return 'Distribution'
  if (panel.kind === 'scree-chart') return 'Variance explained'
  if (panel.kind === 'acf-bars') return stringField(panel, 'yLabel') || 'Autocorrelation'
  if (panel.kind === 'roc-curve') return stringField(panel, 'yLabel') || 'True positive rate (TPR)'
  if (panel.kind === 'pr-curve') return stringField(panel, 'yLabel') || 'Precision'
  if (panel.kind === 'block-sem') return stringField(panel, 'yLabel') || 'Block SEM'
  if (panel.kind === 'dual-histogram') return stringField(panel, 'yLabel') || 'Count'
  if (panel.kind === 'histogram-grid') return stringField(panel, 'yLabel') || 'Count'
  if (panel.kind === 'bar-chart') return stringField(panel, 'yLabel') || 'Value'
  if (panel.kind === 'pareto-scatter') return stringField(panel, 'yLabel') || 'Objective 2'
  if (panel.kind === 'cluster-scatter') return stringField(panel, 'yLabel') || 'Axis 2'
  if (panel.kind === 'observed-fitted') return stringField(panel, 'yLabel') || 'Fitted'
  return stringField(panel, 'yLabel') || 'Y'
}

export function defaultInspectorState(
  panel: VisualizationPanel,
  _context?: FigureModelContext,
): FigureInspectorState {
  const defaultPalette: PaletteId =
    panel.kind === 'correlation-heatmap'
      ? 'rdbu'
      : panel.kind === 'surface-map' || panel.kind === 'factorial-heatmap'
        ? 'viridis'
        : 'okabe-ito'
  return {
    title: stringField(panel, 'title') || 'Statistical figure',
    subtitle: '',
    caption: '',
    xLabel: inferDefaultXLabel(panel),
    yLabel: inferDefaultYLabel(panel),
    xScale: 'linear',
    yScale: 'linear',
    binCount: null,
    palette: defaultPalette,
    groupStyle: 'box-beeswarm',
    errorBarMode: 'ci95',
    showSignificanceBrackets: true,
    surfaceMode: 'contour',
    heatmapOrder: 'original',
    fontSize: 12,
    exportDpi: 3,
  }
}

export function mergeInspectorState(
  base: FigureInspectorState,
  patch?: Partial<FigureInspectorState>,
): FigureInspectorState {
  if (!patch) return { ...base }
  const clampedFontSize = typeof patch.fontSize === 'number' && Number.isFinite(patch.fontSize)
    ? Math.max(8, Math.min(24, Math.round(patch.fontSize)))
    : base.fontSize
  const sanitizedBinCount = patch.binCount === null
    ? null
    : typeof patch.binCount === 'number' && Number.isFinite(patch.binCount) && patch.binCount >= 2
      ? Math.min(200, Math.round(patch.binCount))
      : patch.binCount === undefined
        ? base.binCount
        : null
  const exportDpi: ExportDpiScale =
    patch.exportDpi === 1 || patch.exportDpi === 2 || patch.exportDpi === 3
      ? patch.exportDpi
      : base.exportDpi
  const palette: PaletteId =
    patch.palette && patch.palette in PALETTES ? patch.palette : base.palette
  return {
    ...base,
    ...patch,
    palette,
    fontSize: clampedFontSize,
    binCount: sanitizedBinCount,
    exportDpi,
  }
}

export function figurePanelKey(panel: VisualizationPanel, index: number): string {
  return `${index}:${panel.kind}`
}

export function diffInspectorState(
  current: FigureInspectorState,
  baseline: FigureInspectorState,
): Partial<FigureInspectorState> {
  const diff: Partial<FigureInspectorState> = {}
  const keys = Object.keys(baseline) as Array<keyof FigureInspectorState>
  for (const key of keys) {
    if (current[key] !== baseline[key]) {
      ;(diff as Record<string, unknown>)[key] = current[key]
    }
  }
  return diff
}

export function isInspectorModified(
  current: FigureInspectorState,
  baseline: FigureInspectorState,
): boolean {
  return (
    current.title !== baseline.title ||
    current.subtitle !== baseline.subtitle ||
    current.caption !== baseline.caption ||
    current.xLabel !== baseline.xLabel ||
    current.yLabel !== baseline.yLabel ||
    current.xScale !== baseline.xScale ||
    current.yScale !== baseline.yScale ||
    current.binCount !== baseline.binCount ||
    current.palette !== baseline.palette ||
    current.groupStyle !== baseline.groupStyle ||
    current.errorBarMode !== baseline.errorBarMode ||
    current.showSignificanceBrackets !== baseline.showSignificanceBrackets ||
    current.surfaceMode !== baseline.surfaceMode ||
    current.heatmapOrder !== baseline.heatmapOrder ||
    current.fontSize !== baseline.fontSize ||
    current.exportDpi !== baseline.exportDpi
  )
}

function quantileType7(sorted: number[], p: number): number | null {
  if (sorted.length === 0) return null
  const pos = (sorted.length - 1) * p
  const lo = Math.floor(pos)
  const hi = Math.ceil(pos)
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (pos - lo)
}

export function computeGroupSummary(
  rawValues: readonly number[],
  errorBarMode: ErrorBarMode,
): GroupSummaryStats {
  const values = rawValues.filter((v) => typeof v === 'number' && Number.isFinite(v))
  const n = values.length
  if (n === 0) {
    return {
      n: 0,
      mean: null,
      sd: 0,
      sem: 0,
      ci95: 0,
      error: 0,
      min: null,
      max: null,
      q1: null,
      median: null,
      q3: null,
    }
  }
  let sum = 0
  for (const v of values) sum += v
  const mean = sum / n
  let sqDiff = 0
  for (const v of values) {
    const d = v - mean
    sqDiff += d * d
  }
  const sd = n > 1 ? Math.sqrt(sqDiff / (n - 1)) : 0
  const sem = n > 0 ? sd / Math.sqrt(n) : 0
  const ci95 = n > 1 ? tCritical95(n - 1) * sem : 0
  const error = errorBarMode === 'sd' ? sd : errorBarMode === 'sem' ? sem : ci95
  const sorted = [...values].sort((a, b) => a - b)
  return {
    n,
    mean,
    sd,
    sem,
    ci95,
    error,
    min: sorted[0],
    max: sorted[sorted.length - 1],
    q1: quantileType7(sorted, 0.25),
    median: quantileType7(sorted, 0.5),
    q3: quantileType7(sorted, 0.75),
  }
}

export function formatPValue(p: number): string {
  if (!Number.isFinite(p)) return 'p = —'
  if (p < 0) return 'p = 0'
  if (p < 0.0001) return 'p < 0.0001'
  if (p < 0.001) return `p = ${p.toExponential(2)}`
  if (p < 0.01) return `p = ${p.toFixed(4)}`
  if (p < 0.1) return `p = ${p.toFixed(3)}`
  return `p = ${p.toFixed(2)}`
}

export function significanceStars(p: number, alpha = 0.05): string {
  if (!Number.isFinite(p)) return 'ns'
  if (p < 0.0001) return '****'
  if (p < 0.001) return '***'
  if (p < 0.01) return '**'
  if (p < alpha) return '*'
  return 'ns'
}

function finiteNum(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function asRecord(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}
}

function resolveCategoryName(raw: unknown, categories: readonly string[]): string | null {
  if (typeof raw === 'string' && raw.trim().length > 0) {
    if (categories.includes(raw)) return raw
    const trimmed = raw.trim()
    if (categories.includes(trimmed)) return trimmed
    return trimmed
  }
  if (typeof raw === 'number' && Number.isInteger(raw) && raw >= 0 && raw < categories.length) {
    return categories[raw]
  }
  return null
}

export function parseMetricPValue(
  metrics: ReadonlyArray<{ label: string; value: string }> | undefined,
): number | null {
  if (!Array.isArray(metrics)) return null
  for (const item of metrics) {
    if (!/^(exact[ ]+)?p[- ]?value$/i.test(item.label.trim())) continue
    const raw = item.value.replace(/,/g, '').trim()
    if (!raw || raw === '—') continue
    const parsed = Number(raw)
    if (Number.isFinite(parsed) && parsed >= 0 && parsed <= 1) return parsed
  }
  return null
}

export function parseSubtitleAlpha(subtitle: string | undefined): number {
  if (!subtitle) return 0.05
  const match = subtitle.match(/α[ ]*=[ ]*([0-9]*[.]?[0-9]+)/)
  if (!match) return 0.05
  const parsed = Number(match[1])
  return Number.isFinite(parsed) && parsed > 0 && parsed < 1 ? parsed : 0.05
}

export function extractSignificanceComparisons(
  panel: VisualizationPanel,
  categories: readonly string[],
  context?: FigureModelContext,
): SignificanceComparison[] {
  if (categories.length < 2) return []
  const panelAlpha = finiteNum(panel.alpha) ?? context?.alpha ?? 0.05
  const results: SignificanceComparison[] = []
  const seen = new Set<string>()

  const pushComparison = (aRaw: unknown, bRaw: unknown, pRaw: unknown, alphaRaw?: unknown, labelRaw?: unknown) => {
    const pValue = finiteNum(pRaw)
    if (pValue === null || pValue < 0 || pValue > 1) return
    const groupA = resolveCategoryName(aRaw, categories)
    const groupB = resolveCategoryName(bRaw, categories)
    if (!groupA || !groupB || groupA === groupB) return
    if (!categories.includes(groupA) || !categories.includes(groupB)) return
    const key = [groupA, groupB].sort().join('::')
    if (seen.has(key)) return
    seen.add(key)
    const alpha = finiteNum(alphaRaw) ?? panelAlpha
    results.push({
      groupA,
      groupB,
      pValue,
      alpha,
      label: typeof labelRaw === 'string' && labelRaw.trim() ? labelRaw.trim() : undefined,
    })
  }

  const candidateArrays = [panel.pairs, panel.comparisons, panel.significance, panel.pairwise]
  for (const candidate of candidateArrays) {
    if (!Array.isArray(candidate)) continue
    for (const rawItem of candidate) {
      const item = asRecord(rawItem)
      const pRaw = item.adjusted_p_value ?? item.adj_p ?? item.p_value ?? item.pValue
      if (finiteNum(pRaw) === null) continue
      const aRaw = item.groupA ?? item.group_a ?? item.group1 ?? item.var_a ?? item.from ?? item.left ?? item.a
      const bRaw = item.groupB ?? item.group_b ?? item.group2 ?? item.var_b ?? item.to ?? item.right ?? item.b
      pushComparison(aRaw, bRaw, pRaw, item.alpha, item.label)
    }
  }

  if (results.length === 0 && categories.length === 2) {
    const directP =
      finiteNum(panel.p_value) ??
      finiteNum(panel.pValue) ??
      finiteNum(panel.adjusted_p_value) ??
      (context?.pValue !== undefined ? finiteNum(context.pValue) : null)
    if (directP !== null) {
      pushComparison(categories[0], categories[1], directP, panelAlpha)
    }
  }

  return results
}

export function buildSignificanceBrackets(
  comparisons: readonly SignificanceComparison[],
  categoryIndexMap: ReadonlyMap<string, number>,
  baselineMax: number,
  valueSpan: number,
  options?: {
    lineColor?: string
    textColor?: string
    fontSize?: number
    isLog?: boolean
  },
): SignificanceBracketsResult {
  const lineColor = options?.lineColor ?? '#64748B'
  const textColor = options?.textColor
  const fontSize = Math.max(9, (options?.fontSize ?? 12) - 1)
  const isLog = options?.isLog === true

  const resolved = comparisons
    .map((comp) => {
      const idxA = categoryIndexMap.get(comp.groupA)
      const idxB = categoryIndexMap.get(comp.groupB)
      if (idxA === undefined || idxB === undefined || idxA === idxB) return null
      const x0 = Math.min(idxA, idxB)
      const x1 = Math.max(idxA, idxB)
      return { comp, x0, x1, span: x1 - x0 }
    })
    .filter((item): item is { comp: SignificanceComparison; x0: number; x1: number; span: number } => item !== null)
    .sort((a, b) => a.span - b.span || a.x0 - b.x0)

  if (resolved.length === 0) {
    return { shapes: [], annotations: [], extendedMax: baselineMax }
  }

  const shapes: Partial<Shape>[] = []
  const annotations: Partial<Annotations>[] = []
  const safeSpan = Number.isFinite(valueSpan) && valueSpan > 0 ? valueSpan : Math.max(Math.abs(baselineMax) * 0.25, 1)
  const safeBaseMax = Number.isFinite(baselineMax) ? baselineMax : 1

  let extendedMax = safeBaseMax

  const pushBracketLines = (x0: number, x1: number, yFoot: number, yTop: number) => {
    const line = { color: lineColor, width: 1.5 }
    shapes.push(
      { type: 'line', xref: 'x', yref: 'y', x0, x1: x0, y0: yFoot, y1: yTop, line },
      { type: 'line', xref: 'x', yref: 'y', x0, x1, y0: yTop, y1: yTop, line },
      { type: 'line', xref: 'x', yref: 'y', x0: x1, x1, y0: yFoot, y1: yTop, line },
    )
  }

  if (isLog) {
    const safePositiveMax = Math.max(safeBaseMax, 1e-9)
    const baseLog = Math.log10(safePositiveMax)
    const logStep = 0.22
    const tickDrop = 0.05
    resolved.forEach(({ comp, x0, x1 }, level) => {
      const topLog = baseLog + 0.14 + level * logStep
      const footLog = topLog - tickDrop
      const labelLog = topLog + 0.035
      const yTop = Math.pow(10, topLog)
      const yFoot = Math.pow(10, footLog)
      extendedMax = Math.max(extendedMax, Math.pow(10, topLog + 0.18))
      const stars = significanceStars(comp.pValue, comp.alpha)
      const text = comp.label
        ? `${comp.label} (${stars}, ${formatPValue(comp.pValue)})`
        : `${stars} (${formatPValue(comp.pValue)})`
      pushBracketLines(x0, x1, yFoot, yTop)
      annotations.push({
        x: (x0 + x1) / 2,
        y: labelLog,
        xref: 'x',
        yref: 'y',
        text,
        showarrow: false,
        yanchor: 'bottom',
        font: textColor ? { size: fontSize, color: textColor } : { size: fontSize },
      })
    })
    return { shapes, annotations, extendedMax }
  }

  const step = safeSpan * 0.15
  const tickHeight = safeSpan * 0.032
  resolved.forEach(({ comp, x0, x1 }, level) => {
    const yTop = safeBaseMax + safeSpan * 0.09 + level * step
    const yFoot = yTop - tickHeight
    const yLabel = yTop + safeSpan * 0.015
    extendedMax = Math.max(extendedMax, yTop + safeSpan * 0.13)
    const stars = significanceStars(comp.pValue, comp.alpha)
    const text = comp.label
      ? `${comp.label} (${stars}, ${formatPValue(comp.pValue)})`
      : `${stars} (${formatPValue(comp.pValue)})`
    pushBracketLines(x0, x1, yFoot, yTop)
    annotations.push({
      x: (x0 + x1) / 2,
      y: yLabel,
      xref: 'x',
      yref: 'y',
      text,
      showarrow: false,
      yanchor: 'bottom',
      font: textColor ? { size: fontSize, color: textColor } : { size: fontSize },
    })
  })

  return { shapes, annotations, extendedMax }
}
