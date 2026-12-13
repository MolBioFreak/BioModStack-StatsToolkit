import type { Annotations, Config, Data, Layout, Shape } from 'plotly.js'
import type { VisualizationPanel } from '../analysisWorkbench.js'
import {
  ALERT_COLOR,
  MUTED_COLOR,
  REFERENCE_COLOR,
  buildSignificanceBrackets,
  computeGroupSummary,
  defaultInspectorState,
  extractSignificanceComparisons,
  mergeInspectorState,
  paletteColor,
  paletteColorscale,
  sanitizeExportFilename,
  type FigureInspectorState,
  type FigureModelContext,
  type ScaleMode,
} from './figureInspector.js'

export const WEBGL_POINT_THRESHOLD = 5000

export const GRAPHICAL_PANEL_KINDS = [
  'distribution',
  'comparison',
  'paired-lines',
  'paired-delta',
  'factorial-heatmap',
  'interaction-plot',
  'design-matrix',
  'capability-strip',
  'surface-map',
  'coefficient-bars',
  'histogram-grid',
  'dual-histogram',
  'correlation-heatmap',
  'range-intervals',
  'bar-chart',
  'cluster-scatter',
  'scree-chart',
  'block-sem',
  'acf-bars',
  'roc-curve',
  'pr-curve',
  'pareto-scatter',
  'scatter-fit',
  'residuals',
  'control-chart',
  'factor-space',
  'observed-fitted',
] as const

export type GraphicalPanelKind = (typeof GRAPHICAL_PANEL_KINDS)[number]

const GRAPHICAL_KIND_SET: ReadonlySet<string> = new Set(GRAPHICAL_PANEL_KINDS)

export function isGraphicalPanelKind(kind: string): kind is GraphicalPanelKind {
  return GRAPHICAL_KIND_SET.has(kind)
}

export type PlotlyPanelSpec = {
  data: Data[]
  layout: Partial<Layout>
  config: Partial<Config>
  height: number
  warnings: string[]
  usesWebGL: boolean
}

function asObject(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : []
}

function finite(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function formatMetric(value: number, digits = 3): string {
  if (!Number.isFinite(value)) return '—'
  const abs = Math.abs(value)
  if (abs !== 0 && (abs < 0.001 || abs >= 10000)) return value.toExponential(2)
  return Number(value.toFixed(digits)).toString()
}

function hexToRgba(hex: string, alpha: number): string {
  const normalized = hex.replace('#', '')
  if (normalized.length !== 6) return hex
  const r = parseInt(normalized.slice(0, 2), 16)
  const g = parseInt(normalized.slice(2, 4), 16)
  const b = parseInt(normalized.slice(4, 6), 16)
  if (!Number.isFinite(r) || !Number.isFinite(g) || !Number.isFinite(b)) return hex
  return `rgba(${r}, ${g}, ${b}, ${alpha})`
}

function buildTitleText(title: string, subtitle: string): string {
  const cleanTitle = title.trim()
  const cleanSub = subtitle.trim()
  if (cleanTitle && cleanSub) return `${cleanTitle}<br><sup>${cleanSub}</sup>`
  return cleanTitle || cleanSub || ''
}

function scatterTraceType(pointCount: number): 'scatter' | 'scattergl' {
  return pointCount > WEBGL_POINT_THRESHOLD ? 'scattergl' : 'scatter'
}

function deterministicJitter(index: number, spread = 0.24): number {
  const frac = ((index * 0.6180339887498949) % 1) - 0.5
  return frac * 2 * spread
}

function buildBaseConfig(state: FigureInspectorState): Partial<Config> {
  return {
    responsive: true,
    displaylogo: false,
    modeBarButtonsToRemove: ['sendDataToCloud'],
    toImageButtonOptions: {
      format: 'png',
      scale: state.exportDpi,
      width: 1200,
      height: 760,
      filename: sanitizeExportFilename(state.title),
    },
  }
}

function buildBaseLayout(
  state: FigureInspectorState,
  height: number,
  extra?: Partial<Layout>,
): Partial<Layout> {
  const titleText = buildTitleText(state.title, state.subtitle)
  return {
    autosize: true,
    height,
    hovermode: 'closest',
    font: { size: state.fontSize },
    title: titleText
      ? {
          text: titleText,
          x: 0.02,
          xanchor: 'left',
          font: { size: Math.max(12, state.fontSize + 2) },
        }
      : undefined,
    margin: {
      l: 64,
      r: 28,
      t: state.subtitle.trim() ? 66 : 48,
      b: 56,
    },
    ...extra,
  }
}

function sanitizePositiveForLog(
  values: number[],
  scale: ScaleMode,
  axisName: string,
  warnings: string[],
): { values: number[]; effectiveScale: ScaleMode } {
  if (scale !== 'log') return { values, effectiveScale: 'linear' }
  const positive = values.filter((v) => v > 0)
  const dropped = values.length - positive.length
  if (positive.length === 0) {
    if (values.length > 0) {
      warnings.push(`${axisName} has no positive values for log scale; reverted to linear.`)
    }
    return { values, effectiveScale: 'linear' }
  }
  if (dropped > 0) {
    warnings.push(`Omitted ${dropped} non-positive value(s) on log ${axisName}.`)
  }
  return { values: positive, effectiveScale: 'log' }
}

type XYRecord = { x: number; y: number; [key: string]: unknown }

function filterPointsForScales<T extends XYRecord>(
  points: T[],
  xScale: ScaleMode,
  yScale: ScaleMode,
  warnings: string[],
): { points: T[]; xType: ScaleMode; yType: ScaleMode } {
  let filtered = points.filter((pt) => Number.isFinite(pt.x) && Number.isFinite(pt.y))
  let xType: ScaleMode = xScale
  let yType: ScaleMode = yScale

  if (xType === 'log') {
    const pos = filtered.filter((pt) => pt.x > 0)
    if (pos.length === 0) {
      if (filtered.length > 0) warnings.push('X-axis has no positive values for log scale; reverted to linear.')
      xType = 'linear'
    } else {
      const dropped = filtered.length - pos.length
      if (dropped > 0) warnings.push(`Omitted ${dropped} point(s) with X <= 0 for log X-axis.`)
      filtered = pos
    }
  }

  if (yType === 'log') {
    const pos = filtered.filter((pt) => pt.y > 0)
    if (pos.length === 0) {
      if (filtered.length > 0) warnings.push('Y-axis has no positive values for log scale; reverted to linear.')
      yType = 'linear'
    } else {
      const dropped = filtered.length - pos.length
      if (dropped > 0) warnings.push(`Omitted ${dropped} point(s) with Y <= 0 for log Y-axis.`)
      filtered = pos
    }
  }

  return { points: filtered, xType, yType }
}

function clampLogErrorMinus(center: number, err: number, isLog: boolean): number {
  if (!Number.isFinite(err) || err < 0) return 0
  if (!isLog || center <= 0) return err
  if (center - err <= 0) return Math.max(0, center * 0.999)
  return err
}

function buildReferenceShapesAndAnnotations(
  rawLines: unknown[],
  xType: ScaleMode,
  yType: ScaleMode,
  fontSize: number,
): { shapes: Partial<Shape>[]; annotations: Partial<Annotations>[] } {
  const shapes: Partial<Shape>[] = []
  const annotations: Partial<Annotations>[] = []
  for (const raw of rawLines) {
    const line = asObject(raw)
    const val = finite(line.value)
    if (val === null) continue
    const axis = line.axis === 'x' ? 'x' : 'y'
    if (axis === 'x' && xType === 'log' && val <= 0) continue
    if (axis === 'y' && yType === 'log' && val <= 0) continue
    const label = typeof line.label === 'string' && line.label.trim() ? line.label.trim() : `Ref ${formatMetric(val)}`
    if (axis === 'x') {
      shapes.push({
        type: 'line',
        xref: 'x',
        yref: 'paper',
        x0: val,
        x1: val,
        y0: 0,
        y1: 1,
        line: { color: REFERENCE_COLOR, width: 1.6, dash: 'dash' },
      })
      annotations.push({
        x: xType === 'log' ? Math.log10(val) : val,
        y: 1,
        xref: 'x',
        yref: 'paper',
        text: label,
        showarrow: false,
        xanchor: 'left',
        yanchor: 'bottom',
        font: { size: Math.max(9, fontSize - 2), color: REFERENCE_COLOR },
      })
    } else {
      shapes.push({
        type: 'line',
        xref: 'paper',
        yref: 'y',
        x0: 0,
        x1: 1,
        y0: val,
        y1: val,
        line: { color: REFERENCE_COLOR, width: 1.6, dash: 'dash' },
      })
      annotations.push({
        x: 1,
        y: yType === 'log' ? Math.log10(val) : val,
        xref: 'paper',
        yref: 'y',
        text: label,
        showarrow: false,
        xanchor: 'right',
        yanchor: 'bottom',
        font: { size: Math.max(9, fontSize - 2), color: REFERENCE_COLOR },
      })
    }
  }
  return { shapes, annotations }
}

export function rebinHistogram(
  edges: readonly number[],
  counts: readonly number[],
  targetBins: number,
): { edges: number[]; counts: number[] } {
  const validBins = Math.min(edges.length - 1, counts.length)
  if (validBins <= 0) return { edges: [], counts: [] }
  const cleanEdges = edges.slice(0, validBins + 1)
  const cleanCounts = counts.slice(0, validBins).map((c) => (Number.isFinite(c) && c >= 0 ? c : 0))
  const k = Math.max(2, Math.min(200, Math.round(targetBins)))
  const lo = cleanEdges[0]
  const hi = cleanEdges[cleanEdges.length - 1]
  if (!Number.isFinite(lo) || !Number.isFinite(hi) || hi <= lo) {
    return { edges: [...cleanEdges], counts: [...cleanCounts] }
  }
  const step = (hi - lo) / k
  const newEdges = Array.from({ length: k + 1 }, (_, i) => (i === k ? hi : lo + i * step))
  const newCounts = new Array<number>(k).fill(0)

  for (let i = 0; i < validBins; i += 1) {
    const a = cleanEdges[i]
    const b = cleanEdges[i + 1]
    const c = cleanCounts[i]
    if (!Number.isFinite(a) || !Number.isFinite(b) || c === 0) continue
    const w = b - a
    if (w <= 0) {
      const idx = Math.max(0, Math.min(k - 1, Math.floor((a - lo) / step)))
      newCounts[idx] += c
      continue
    }
    const startIdx = Math.max(0, Math.floor((a - lo) / step))
    const endIdx = Math.min(k - 1, Math.floor((b - lo) / step))
    for (let j = startIdx; j <= endIdx; j += 1) {
      const overlap = Math.min(b, newEdges[j + 1]) - Math.max(a, newEdges[j])
      if (overlap > 0) {
        newCounts[j] += c * (overlap / w)
      }
    }
  }

  return {
    edges: newEdges,
    counts: newCounts.map((v) => (Number.isFinite(v) ? Number(v.toFixed(6)) : 0)),
  }
}

export function seriateCorrelationOrder(matrix: ReadonlyArray<ReadonlyArray<number | null>>): number[] {
  const n = matrix.length
  if (n <= 2) return Array.from({ length: n }, (_, i) => i)

  const dist = (i: number, j: number): number => {
    if (i === j) return 0
    const v1 = matrix[i]?.[j]
    const v2 = matrix[j]?.[i]
    const r = finite(v1) ?? finite(v2)
    if (r === null) return 1
    return Math.max(0, 1 - Math.max(-1, Math.min(1, r)))
  }

  type Cluster = { members: number[] }
  const clusters: Cluster[] = Array.from({ length: n }, (_, i) => ({ members: [i] }))

  const avgLinkage = (a: Cluster, b: Cluster): number => {
    let total = 0
    let count = 0
    for (const i of a.members) {
      for (const j of b.members) {
        total += dist(i, j)
        count += 1
      }
    }
    return count > 0 ? total / count : 1
  }

  while (clusters.length > 1) {
    let bestI = 0
    let bestJ = 1
    let bestD = Infinity
    for (let i = 0; i < clusters.length; i += 1) {
      for (let j = i + 1; j < clusters.length; j += 1) {
        const d = avgLinkage(clusters[i], clusters[j])
        if (d < bestD - 1e-12) {
          bestD = d
          bestI = i
          bestJ = j
        }
      }
    }
    const left = clusters[bestI].members
    const right = clusters[bestJ].members
    const options: number[][] = [
      [...left, ...right],
      [...left, ...[...right].reverse()],
      [...[...left].reverse(), ...right],
      [...[...left].reverse(), ...[...right].reverse()],
    ]
    let chosen = options[0]
    let bestBridge = Infinity
    for (const candidate of options) {
      const boundary = dist(candidate[left.length - 1], candidate[left.length])
      if (boundary < bestBridge - 1e-12) {
        bestBridge = boundary
        chosen = candidate
      }
    }
    clusters[bestI] = { members: chosen }
    clusters.splice(bestJ, 1)
  }

  return clusters[0].members
}

function buildDistributionSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  context: FigureModelContext | undefined,
  warnings: string[],
): PlotlyPanelSpec {
  const rawGroups = asArray(panel.groups).map(asObject)
  const groups = rawGroups.map((group, index) => {
    const label = typeof group.label === 'string' && group.label.trim() ? group.label.trim() : `Group ${index + 1}`
    const rawVals = asArray(group.values).map(finite).filter((v): v is number => v !== null)
    const apiMean = finite(group.mean)
    return { label, rawVals, apiMean }
  })

  const allRawValues = groups.flatMap((g) => (g.rawVals.length > 0 ? g.rawVals : g.apiMean !== null ? [g.apiMean] : []))
  const logCheck = sanitizePositiveForLog(allRawValues, state.yScale, 'Y-axis', warnings)
  const yType = logCheck.effectiveScale

  const prepared = groups.map((g, index) => {
    const vals = yType === 'log' ? g.rawVals.filter((v) => v > 0) : g.rawVals
    const stats = computeGroupSummary(vals, state.errorBarMode)
    const effectiveMean =
      g.apiMean !== null && (yType !== 'log' || g.apiMean > 0)
        ? g.apiMean
        : stats.mean
    return {
      label: g.label,
      index,
      values: vals,
      stats,
      mean: effectiveMean,
      color: paletteColor(state.palette, index),
    }
  })

  const totalPoints = prepared.reduce((acc, g) => acc + g.values.length, 0)
  const useWebGL = totalPoints > WEBGL_POINT_THRESHOLD
  const data: Data[] = []
  const categories = prepared.map((g) => g.label)
  const categoryIndexMap = new Map(categories.map((label, idx) => [label, idx]))

  const errorTag = state.errorBarMode === 'sd' ? 'SD' : state.errorBarMode === 'sem' ? 'SEM' : '95% CI'

  if (state.groupStyle === 'bar-error') {
    const means = prepared.map((g) => g.mean ?? 0)
    const errPlus = prepared.map((g) => g.stats.error)
    const errMinus = prepared.map((g, i) => clampLogErrorMinus(means[i], g.stats.error, yType === 'log'))
    data.push({
      type: 'bar',
      name: `Mean ± ${errorTag}`,
      x: categories,
      y: means,
      marker: {
        color: prepared.map((g) => hexToRgba(g.color, 0.72)),
        line: { color: prepared.map((g) => g.color), width: 1.6 },
      },
      error_y: {
        type: 'data',
        symmetric: false,
        array: errPlus,
        arrayminus: errMinus,
        visible: true,
        thickness: 1.8,
        width: 6,
      },
      customdata: prepared.map((g) => [g.stats.n, g.stats.sd, g.stats.sem, g.stats.ci95]),
      hovertemplate: `<b>%{x}</b><br>Mean: %{y:.4g}<br>± ${errorTag}: %{error_y.array:.4g}<br>n = %{customdata[0]}, SD = %{customdata[1]:.4g}<extra></extra>`,
    } as Data)

    if (totalPoints > 0) {
      const scatterX: number[] = []
      const scatterY: number[] = []
      const scatterColors: string[] = []
      const scatterText: string[] = []
      prepared.forEach((g, gIdx) => {
        g.values.forEach((v, ptIdx) => {
          scatterX.push(gIdx + deterministicJitter(ptIdx, 0.2))
          scatterY.push(v)
          scatterColors.push(g.color)
          scatterText.push(`${g.label}: ${formatMetric(v)}`)
        })
      })
      data.push({
        type: scatterTraceType(totalPoints),
        mode: 'markers',
        name: 'Observations',
        x: scatterX,
        y: scatterY,
        text: scatterText,
        marker: { color: scatterColors, size: totalPoints > 500 ? 4 : 6, opacity: 0.82 },
        hovertemplate: '%{text}<extra></extra>',
      } as Data)
    }
  } else if (state.groupStyle === 'violin-box') {
    prepared.forEach((g) => {
      if (g.values.length > 0) {
        data.push({
          type: 'violin',
          name: g.label,
          x: g.values.map(() => g.label),
          y: g.values,
          box: { visible: true },
          meanline: { visible: true },
          points: useWebGL ? false : 'all',
          jitter: 0.25,
          pointpos: 0,
          line: { color: g.color, width: 1.5 },
          fillcolor: hexToRgba(g.color, 0.35),
          marker: { color: g.color, size: 5, opacity: 0.78 },
          hovertemplate: `<b>${g.label}</b><br>${state.yLabel}: %{y:.4g}<extra></extra>`,
        } as Data)
      } else if (g.mean !== null) {
        data.push({
          type: 'scatter',
          mode: 'markers',
          name: g.label,
          x: [g.label],
          y: [g.mean],
          marker: { color: g.color, size: 10, symbol: 'diamond' },
          hovertemplate: `<b>${g.label}</b><br>Mean: %{y:.4g}<extra></extra>`,
        } as Data)
      }
    })
    if (useWebGL) {
      const scatterX: number[] = []
      const scatterY: number[] = []
      const scatterColors: string[] = []
      prepared.forEach((g, gIdx) => {
        g.values.forEach((v, ptIdx) => {
          scatterX.push(gIdx + deterministicJitter(ptIdx, 0.22))
          scatterY.push(v)
          scatterColors.push(g.color)
        })
      })
      data.push({
        type: 'scattergl',
        mode: 'markers',
        name: 'Observations (WebGL)',
        x: scatterX,
        y: scatterY,
        marker: { color: scatterColors, size: 3.5, opacity: 0.55 },
        hovertemplate: `${state.yLabel}: %{y:.4g}<extra></extra>`,
      } as Data)
    }
  } else {
    prepared.forEach((g) => {
      if (g.values.length > 0) {
        data.push({
          type: 'box',
          name: g.label,
          x: g.values.map(() => g.label),
          y: g.values,
          boxpoints: useWebGL ? false : 'all',
          jitter: 0.35,
          pointpos: 0,
          boxmean: true,
          line: { color: g.color, width: 1.6 },
          fillcolor: hexToRgba(g.color, 0.25),
          marker: { color: g.color, size: 5.5, opacity: 0.82 },
          hovertemplate: `<b>${g.label}</b><br>${state.yLabel}: %{y:.4g}<extra></extra>`,
        } as Data)
      }
    })
    if (useWebGL) {
      const scatterX: number[] = []
      const scatterY: number[] = []
      const scatterColors: string[] = []
      prepared.forEach((g, gIdx) => {
        g.values.forEach((v, ptIdx) => {
          scatterX.push(gIdx + deterministicJitter(ptIdx, 0.24))
          scatterY.push(v)
          scatterColors.push(g.color)
        })
      })
      data.push({
        type: 'scattergl',
        mode: 'markers',
        name: 'Observations (WebGL)',
        x: scatterX,
        y: scatterY,
        marker: { color: scatterColors, size: 3.5, opacity: 0.55 },
        hovertemplate: `${state.yLabel}: %{y:.4g}<extra></extra>`,
      } as Data)
    }
    const withMean = prepared.filter((g) => g.mean !== null)
    if (withMean.length > 0) {
      data.push({
        type: 'scatter',
        mode: 'markers',
        name: `Mean ± ${errorTag}`,
        x: withMean.map((g) => g.label),
        y: withMean.map((g) => g.mean as number),
        marker: { color: REFERENCE_COLOR, size: 9, symbol: 'diamond', line: { color: '#0f172a', width: 1 } },
        error_y: {
          type: 'data',
          symmetric: false,
          array: withMean.map((g) => g.stats.error),
          arrayminus: withMean.map((g) => clampLogErrorMinus(g.mean as number, g.stats.error, yType === 'log')),
          visible: withMean.some((g) => g.stats.error > 0),
          color: REFERENCE_COLOR,
          thickness: 1.8,
          width: 5,
        },
        hovertemplate: `<b>%{x}</b><br>Mean: %{y:.4g}<br>± ${errorTag}: %{error_y.array:.4g}<extra></extra>`,
      } as Data)
    }
  }

  const refResult = buildReferenceShapesAndAnnotations(asArray(panel.referenceLines), 'linear', yType, state.fontSize)
  const shapes: Partial<Shape>[] = [...refResult.shapes]
  const annotations: Partial<Annotations>[] = [...refResult.annotations]

  const plottedY = prepared.flatMap((g) => [
    ...g.values,
    ...(g.mean !== null ? [g.mean, g.mean + g.stats.error] : []),
  ])
  const yMax = plottedY.length > 0 ? Math.max(...plottedY) : 1
  const yMin = plottedY.length > 0 ? Math.min(...plottedY) : 0
  let yRange: [number, number] | undefined

  if (state.showSignificanceBrackets) {
    const comparisons = extractSignificanceComparisons(panel, categories, context)
    if (comparisons.length > 0) {
      const brackets = buildSignificanceBrackets(comparisons, categoryIndexMap, yMax, yMax - yMin, {
        fontSize: state.fontSize,
        isLog: yType === 'log',
      })
      shapes.push(...brackets.shapes)
      annotations.push(...brackets.annotations)
      if (yType === 'log') {
        const minPos = Math.max(Math.min(...plottedY.filter((v) => v > 0), yMax), 1e-9)
        yRange = [Math.log10(minPos) - 0.12, Math.log10(Math.max(brackets.extendedMax, yMax)) + 0.08]
      } else {
        const span = Math.max(yMax - yMin, Math.abs(yMax) * 0.2, 1)
        yRange = [Math.min(yMin - span * 0.08, state.groupStyle === 'bar-error' && yMin >= 0 ? 0 : yMin - span * 0.08), brackets.extendedMax]
      }
    }
  }

  const height = 400
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: {
        title: { text: state.xLabel },
        type: 'category',
        categoryorder: 'array',
        categoryarray: categories,
      },
      yaxis: {
        title: { text: state.yLabel },
        type: yType,
        ...(yRange ? { range: yRange } : {}),
      },
      shapes,
      annotations,
      legend: { orientation: 'h', y: -0.22, x: 0 },
      margin: { l: 64, r: 28, t: state.subtitle.trim() ? 66 : 48, b: 82 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: useWebGL,
  }
}

function buildComparisonSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  context: FigureModelContext | undefined,
  warnings: string[],
): PlotlyPanelSpec {
  const rawBars = asArray(panel.bars).map(asObject)
  const items = rawBars
    .map((bar, index) => {
      const value = finite(bar.value)
      const rawVals = asArray(bar.values).map(finite).filter((v): v is number => v !== null)
      const stats = computeGroupSummary(rawVals, state.errorBarMode)
      const meanVal = value ?? stats.mean
      if (meanVal === null) return null
      const label = typeof bar.label === 'string' && bar.label.trim() ? bar.label.trim() : `Group ${index + 1}`
      const sd = finite(bar.sd) ?? (rawVals.length > 1 ? stats.sd : null)
      const sem = finite(bar.sem) ?? finite(bar.se) ?? (rawVals.length > 1 ? stats.sem : null)
      const ciLow = finite(bar.ci_low) ?? finite(bar.low)
      const ciHigh = finite(bar.ci_high) ?? finite(bar.high)
      let errPlus = 0
      let errMinus = 0
      if (rawVals.length > 1) {
        errPlus = stats.error
        errMinus = stats.error
      } else if (state.errorBarMode === 'sd' && sd !== null) {
        errPlus = sd
        errMinus = sd
      } else if (state.errorBarMode === 'sem' && sem !== null) {
        errPlus = sem
        errMinus = sem
      } else if (ciLow !== null && ciHigh !== null) {
        errPlus = Math.max(0, ciHigh - meanVal)
        errMinus = Math.max(0, meanVal - ciLow)
      } else if (sem !== null) {
        const factor = state.errorBarMode === 'ci95' ? 1.96 : 1
        errPlus = sem * factor
        errMinus = sem * factor
      } else if (sd !== null) {
        errPlus = sd
        errMinus = sd
      }
      return {
        label,
        value: meanVal,
        rawVals,
        errPlus,
        errMinus,
        color: paletteColor(state.palette, index),
      }
    })
    .filter((item): item is NonNullable<typeof item> => item !== null)

  const valCheck = sanitizePositiveForLog(
    items.map((i) => i.value),
    state.yScale,
    'Y-axis',
    warnings,
  )
  const yType = valCheck.effectiveScale
  const activeItems = yType === 'log' ? items.filter((i) => i.value > 0) : items
  const categories = activeItems.map((i) => i.label)
  const categoryIndexMap = new Map(categories.map((label, idx) => [label, idx]))
  const hasErrors = activeItems.some((i) => i.errPlus > 0 || i.errMinus > 0)
  const hasRawValues = activeItems.some((i) => i.rawVals.length > 0)
  const totalRaw = activeItems.reduce((acc, i) => acc + i.rawVals.length, 0)
  const useWebGL = totalRaw > WEBGL_POINT_THRESHOLD
  const errorTag = state.errorBarMode === 'sd' ? 'SD' : state.errorBarMode === 'sem' ? 'SEM' : '95% CI'

  const data: Data[] = []
  if (hasRawValues && (state.groupStyle === 'box-beeswarm' || state.groupStyle === 'violin-box')) {
    activeItems.forEach((item) => {
      const ys = yType === 'log' ? item.rawVals.filter((v) => v > 0) : item.rawVals
      if (state.groupStyle === 'violin-box') {
        data.push({
          type: 'violin',
          name: item.label,
          x: ys.map(() => item.label),
          y: ys,
          box: { visible: true },
          meanline: { visible: true },
          points: useWebGL ? false : 'all',
          line: { color: item.color },
          fillcolor: hexToRgba(item.color, 0.35),
          hovertemplate: `<b>${item.label}</b><br>${state.yLabel}: %{y:.4g}<extra></extra>`,
        } as Data)
      } else {
        data.push({
          type: 'box',
          name: item.label,
          x: ys.map(() => item.label),
          y: ys,
          boxpoints: useWebGL ? false : 'all',
          jitter: 0.3,
          boxmean: true,
          line: { color: item.color },
          fillcolor: hexToRgba(item.color, 0.25),
          hovertemplate: `<b>${item.label}</b><br>${state.yLabel}: %{y:.4g}<extra></extra>`,
        } as Data)
      }
    })
    if (useWebGL) {
      const sx: number[] = []
      const sy: number[] = []
      const sc: string[] = []
      activeItems.forEach((item, idx) => {
        const ys = yType === 'log' ? item.rawVals.filter((v) => v > 0) : item.rawVals
        ys.forEach((v, pIdx) => {
          sx.push(idx + deterministicJitter(pIdx, 0.22))
          sy.push(v)
          sc.push(item.color)
        })
      })
      data.push({
        type: 'scattergl',
        mode: 'markers',
        name: 'Observations (WebGL)',
        x: sx,
        y: sy,
        marker: { color: sc, size: 3.5, opacity: 0.55 },
        hovertemplate: `${state.yLabel}: %{y:.4g}<extra></extra>`,
      } as Data)
    }
  } else if (state.groupStyle === 'bar-error' || activeItems.length > 2) {
    data.push({
      type: 'bar',
      name: hasErrors ? `Estimate ± ${errorTag}` : 'Estimate',
      x: categories,
      y: activeItems.map((i) => i.value),
      marker: {
        color: activeItems.map((i) => hexToRgba(i.color, 0.78)),
        line: { color: activeItems.map((i) => i.color), width: 1.6 },
      },
      text: activeItems.map((i) => formatMetric(i.value)),
      textposition: 'outside',
      ...(hasErrors
        ? {
            error_y: {
              type: 'data',
              symmetric: false,
              array: activeItems.map((i) => i.errPlus),
              arrayminus: activeItems.map((i) => clampLogErrorMinus(i.value, i.errMinus, yType === 'log')),
              visible: true,
              thickness: 1.8,
              width: 6,
            },
          }
        : {}),
      hovertemplate: hasErrors
        ? `<b>%{x}</b><br>${state.yLabel}: %{y:.4g}<br>± ${errorTag}: %{error_y.array:.4g}<extra></extra>`
        : `<b>%{x}</b><br>${state.yLabel}: %{y:.4g}<extra></extra>`,
    } as Data)
  } else {
    data.push({
      type: 'scatter',
      mode: 'text+markers',
      name: hasErrors ? `Estimate ± ${errorTag}` : 'Point estimate',
      x: categories,
      y: activeItems.map((i) => i.value),
      text: activeItems.map((i) => formatMetric(i.value)),
      textposition: 'top center',
      marker: {
        color: activeItems.map((i) => i.color),
        size: 13,
        line: { color: '#0f172a', width: 1.2 },
      },
      ...(hasErrors
        ? {
            error_y: {
              type: 'data',
              symmetric: false,
              array: activeItems.map((i) => i.errPlus),
              arrayminus: activeItems.map((i) => clampLogErrorMinus(i.value, i.errMinus, yType === 'log')),
              visible: true,
              thickness: 2,
              width: 7,
            },
          }
        : {}),
      hovertemplate: hasErrors
        ? `<b>%{x}</b><br>${state.yLabel}: %{y:.4g}<br>± ${errorTag}: %{error_y.array:.4g}<extra></extra>`
        : `<b>%{x}</b><br>${state.yLabel}: %{y:.4g}<extra></extra>`,
    } as Data)
  }

  const shapes: Partial<Shape>[] = []
  const annotations: Partial<Annotations>[] = []
  const reference = finite(panel.reference)
  if (reference !== null && (yType !== 'log' || reference > 0)) {
    shapes.push({
      type: 'line',
      xref: 'paper',
      yref: 'y',
      x0: 0,
      x1: 1,
      y0: reference,
      y1: reference,
      line: { color: REFERENCE_COLOR, width: 1.6, dash: 'dash' },
    })
    annotations.push({
      x: 1,
      y: yType === 'log' ? Math.log10(reference) : reference,
      xref: 'paper',
      yref: 'y',
      text: `Reference ${formatMetric(reference)}`,
      showarrow: false,
      xanchor: 'right',
      yanchor: 'bottom',
      font: { size: Math.max(9, state.fontSize - 2), color: REFERENCE_COLOR },
    })
  }

  const allYs = activeItems.flatMap((i) => [i.value, i.value + i.errPlus, i.value - i.errMinus, ...i.rawVals])
  if (reference !== null) allYs.push(reference)
  const yMax = allYs.length > 0 ? Math.max(...allYs) : 1
  const yMin = allYs.length > 0 ? Math.min(...allYs) : 0
  let yRange: [number, number] | undefined

  if (state.showSignificanceBrackets) {
    const comparisons = extractSignificanceComparisons(panel, categories, context)
    if (comparisons.length > 0) {
      const brackets = buildSignificanceBrackets(comparisons, categoryIndexMap, yMax, yMax - yMin, {
        fontSize: state.fontSize,
        isLog: yType === 'log',
      })
      shapes.push(...brackets.shapes)
      annotations.push(...brackets.annotations)
      if (yType === 'log') {
        const minPos = Math.max(Math.min(...allYs.filter((v) => v > 0), yMax), 1e-9)
        yRange = [Math.log10(minPos) - 0.15, Math.log10(Math.max(brackets.extendedMax, yMax)) + 0.08]
      } else {
        const span = Math.max(yMax - yMin, Math.abs(yMax) * 0.25, 1)
        yRange = [yMin >= 0 && state.groupStyle === 'bar-error' ? 0 : yMin - span * 0.12, brackets.extendedMax]
      }
    }
  }

  if (activeItems.length === 2) {
    const delta = activeItems[1].value - activeItems[0].value
    annotations.push({
      x: 0.5,
      y: 1.04,
      xref: 'paper',
      yref: 'paper',
      text: `Δ (${activeItems[1].label} − ${activeItems[0].label}) = ${formatMetric(delta)}`,
      showarrow: false,
      font: { size: Math.max(10, state.fontSize - 1), color: REFERENCE_COLOR },
    })
  }

  const height = 380
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: {
        title: { text: state.xLabel },
        type: 'category',
        categoryorder: 'array',
        categoryarray: categories,
      },
      yaxis: {
        title: { text: state.yLabel },
        type: yType,
        ...(yRange ? { range: yRange } : {}),
      },
      shapes,
      annotations,
      showlegend: data.length > 1,
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: useWebGL,
  }
}

function buildPairedLinesSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  context: FigureModelContext | undefined,
  warnings: string[],
): PlotlyPanelSpec {
  const beforeLabel = String(panel.beforeLabel ?? 'Before')
  const afterLabel = String(panel.afterLabel ?? 'After')
  const escapeHover = (s: string) => s.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('%', '&#37;')
  const [hoverA, hoverB] = [beforeLabel, afterLabel].map(escapeHover)
  const rawPairs = asArray(panel.pairs)
    .map(asObject)
    .map((pair, idx) => {
      const index = finite(pair.index) ?? idx + 1
      const label = typeof pair.label === 'string' && pair.label.trim() ? pair.label.trim() : `Pair #${index}`
      return {
        index,
        label,
        before: finite(pair.before),
        after: finite(pair.after),
      }
    })
    .filter((p): p is { index: number; label: string; before: number; after: number } => p.before !== null && p.after !== null)

  const allVals = rawPairs.flatMap((p) => [p.before, p.after])
  const logCheck = sanitizePositiveForLog(allVals, state.yScale, 'Y-axis', warnings)
  const yType = logCheck.effectiveScale
  const pairs = yType === 'log' ? rawPairs.filter((p) => p.before > 0 && p.after > 0) : rawPairs
  const useWebGL = pairs.length * 2 > WEBGL_POINT_THRESHOLD
  const traceType = scatterTraceType(pairs.length * 2)

  const lineX: Array<string | null> = []
  const lineY: Array<number | null> = []
  for (const pair of pairs) {
    lineX.push(beforeLabel, afterLabel, null)
    lineY.push(pair.before, pair.after, null)
  }

  const beforeColor = paletteColor(state.palette, 0)
  const afterColor = paletteColor(state.palette, 1)
  const data: Data[] = []

  if (pairs.length > 0) {
    data.push({
      type: traceType,
      mode: 'lines',
      name: 'Paired trajectories',
      x: lineX,
      y: lineY,
      line: { color: hexToRgba(MUTED_COLOR, 0.55), width: 1.5 },
      hoverinfo: 'skip',
    } as Data)
    data.push({
      type: traceType,
      mode: 'markers',
      name: beforeLabel,
      x: pairs.map(() => beforeLabel),
      y: pairs.map((p) => p.before),
      customdata: pairs.map((p) => [p.label, p.after, p.after - p.before]),
      marker: { color: beforeColor, size: useWebGL ? 4.5 : 8 },
      hovertemplate: `<b>%{customdata[0]}</b><br>${hoverA}: %{y:.4g}<br>${hoverB}: %{customdata[1]:.4g}<br>Δ (${hoverB} − ${hoverA}): %{customdata[2]:+.4g}<extra></extra>`,
    } as Data)
    data.push({
      type: traceType,
      mode: 'markers',
      name: afterLabel,
      x: pairs.map(() => afterLabel),
      y: pairs.map((p) => p.after),
      customdata: pairs.map((p) => [p.label, p.before, p.after - p.before]),
      marker: { color: afterColor, size: useWebGL ? 4.5 : 8 },
      hovertemplate: `<b>%{customdata[0]}</b><br>${hoverA}: %{customdata[1]:.4g}<br>${hoverB}: %{y:.4g}<br>Δ (${hoverB} − ${hoverA}): %{customdata[2]:+.4g}<extra></extra>`,
    } as Data)
    const meanBefore = pairs.reduce((s, p) => s + p.before, 0) / pairs.length
    const meanAfter = pairs.reduce((s, p) => s + p.after, 0) / pairs.length
    data.push({
      type: 'scatter',
      mode: 'lines+markers',
      name: 'Mean change',
      x: [beforeLabel, afterLabel],
      y: [meanBefore, meanAfter],
      line: { color: REFERENCE_COLOR, width: 3 },
      marker: { color: REFERENCE_COLOR, size: 11, symbol: 'diamond' },
      hovertemplate: `<b>Mean (%{x})</b>: %{y:.4g}<extra></extra>`,
    } as Data)
  }

  const shapes: Partial<Shape>[] = []
  const annotations: Partial<Annotations>[] = []
  const activeVals = pairs.flatMap((p) => [p.before, p.after])
  const yMax = activeVals.length > 0 ? Math.max(...activeVals) : 1
  const yMin = activeVals.length > 0 ? Math.min(...activeVals) : 0
  let yRange: [number, number] | undefined

  if (state.showSignificanceBrackets && pairs.length > 0) {
    const categories = [beforeLabel, afterLabel]
    const comparisons = extractSignificanceComparisons(panel, categories, context)
    if (comparisons.length > 0) {
      const brackets = buildSignificanceBrackets(
        comparisons,
        new Map([[beforeLabel, 0], [afterLabel, 1]]),
        yMax,
        yMax - yMin,
        { fontSize: state.fontSize, isLog: yType === 'log' },
      )
      shapes.push(...brackets.shapes)
      annotations.push(...brackets.annotations)
      if (yType === 'log') {
        const minPos = Math.max(Math.min(...activeVals.filter((v) => v > 0), yMax), 1e-9)
        yRange = [Math.log10(minPos) - 0.12, Math.log10(Math.max(brackets.extendedMax, yMax)) + 0.08]
      } else {
        const span = Math.max(yMax - yMin, 1)
        yRange = [yMin - span * 0.08, brackets.extendedMax]
      }
    }
  }

  const height = 380
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: {
        title: { text: state.xLabel },
        type: 'category',
        categoryorder: 'array',
        categoryarray: [beforeLabel, afterLabel],
      },
      yaxis: {
        title: { text: state.yLabel },
        type: yType,
        ...(yRange ? { range: yRange } : {}),
      },
      shapes,
      annotations,
      legend: { orientation: 'h', y: -0.22, x: 0 },
      margin: { l: 64, r: 28, t: state.subtitle.trim() ? 66 : 48, b: 82 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: useWebGL,
  }
}

function buildPairedDeltaSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const beforeLabel = String(panel.beforeLabel ?? 'Before')
  const afterLabel = String(panel.afterLabel ?? 'After')
  const escapeHover = (s: string) => s.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('%', '&#37;')
  const [hoverA, hoverB] = [beforeLabel, afterLabel].map(escapeHover)
  const rawPairs = asArray(panel.pairs)
    .map(asObject)
    .map((pair, idx) => {
      const before = finite(pair.before)
      const after = finite(pair.after)
      const delta = finite(pair.delta) ?? (before !== null && after !== null ? after - before : null)
      const label = typeof pair.label === 'string' && pair.label.trim() ? pair.label.trim() : `Pair ${idx + 1}`
      return { label, before, after, delta }
    })
    .filter((p): p is { label: string; before: number | null; after: number | null; delta: number } => p.delta !== null)
    .sort((a, b) => a.delta - b.delta)

  const yCheck = sanitizePositiveForLog(rawPairs.map((p) => p.delta), state.yScale, 'Y-axis', warnings)
  const yType = yCheck.effectiveScale
  const active = yType === 'log' ? rawPairs.filter((p) => p.delta > 0) : rawPairs
  const deltaConvention = typeof panel.deltaConvention === 'string' && panel.deltaConvention.trim()
    ? panel.deltaConvention.trim()
    : 'after minus before'
  const hoverDelta = escapeHover(deltaConvention)

  const labelCounts = new Map<string, number>()
  const uniqueLabels = active.map((item) => {
    const seen = labelCounts.get(item.label) ?? 0
    labelCounts.set(item.label, seen + 1)
    return seen === 0 ? item.label : `${item.label} (${seen + 1})`
  })

  const posColor = paletteColor(state.palette, 0)
  const negColor = paletteColor(state.palette, 1)
  const barColors = active.map((item) =>
    item.delta > 0 ? posColor : item.delta < 0 ? negColor : MUTED_COLOR,
  )

  const data: Data[] = [
    {
      type: 'bar',
      name: `Delta (${deltaConvention})`,
      x: uniqueLabels,
      y: active.map((item) => item.delta),
      marker: {
        color: barColors.map((c) => hexToRgba(c, 0.82)),
        line: { color: barColors, width: 1.2 },
      },
      customdata: active.map((item) => [
        item.label,
        item.before !== null ? formatMetric(item.before) : '—',
        item.after !== null ? formatMetric(item.after) : '—',
      ]),
      hovertemplate: `<b>%{customdata[0]}</b><br>Δ (${hoverDelta}): %{y:+.4g}<br>${hoverA}: %{customdata[1]}<br>${hoverB}: %{customdata[2]}<extra></extra>`,
    } as Data,
  ]

  const shapes: Partial<Shape>[] = []
  const annotations: Partial<Annotations>[] = [
    {
      x: 1,
      y: 1.04,
      xref: 'paper',
      yref: 'paper',
      text: `Sign convention: Δ = ${hoverDelta}`,
      showarrow: false,
      xanchor: 'right',
      yanchor: 'bottom',
      font: { size: Math.max(9, state.fontSize - 2), color: REFERENCE_COLOR },
    },
  ]
  if (yType === 'linear') {
    shapes.push({
      type: 'line',
      xref: 'paper',
      yref: 'y',
      x0: 0,
      x1: 1,
      y0: 0,
      y1: 0,
      line: { color: REFERENCE_COLOR, width: 1.7, dash: 'dash' },
    })
  }

  const height = 380
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: {
        title: { text: state.xLabel },
        type: 'category',
        categoryorder: 'array',
        categoryarray: uniqueLabels,
        tickangle: uniqueLabels.length > 8 ? -35 : 0,
        showticklabels: uniqueLabels.length <= 40,
        automargin: true,
      },
      yaxis: {
        title: { text: state.yLabel },
        type: yType,
        zeroline: false,
      },
      shapes,
      annotations,
      showlegend: false,
      margin: { l: 64, r: 28, t: state.subtitle.trim() ? 72 : 56, b: 82 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: false,
  }
}

function buildFactorialHeatmapSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawCells = asArray(panel.cells)
    .map(asObject)
    .map((cell) => ({
      factorA: typeof cell.factorA === 'string' ? cell.factorA : String(cell.factor_a_level ?? ''),
      factorB: typeof cell.factorB === 'string' ? cell.factorB : String(cell.factor_b_level ?? ''),
      n: finite(cell.n) ?? 0,
      mean: finite(cell.mean),
      std: finite(cell.std),
      se: finite(cell.se),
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

  const factorALevels = asArray(panel.factorALevels).length > 0
    ? asArray(panel.factorALevels).map(String)
    : [...new Set(rawCells.map((c) => c.factorA))]
  const factorBLevels = asArray(panel.factorBLevels).length > 0
    ? asArray(panel.factorBLevels).map(String)
    : [...new Set(rawCells.map((c) => c.factorB))]

  const lookup = new Map(rawCells.map((cell) => [`${cell.factorA}\0${cell.factorB}`, cell]))
  const zMatrix: Array<Array<number | null>> = []
  const hoverText: string[][] = []
  const finiteMeans = rawCells.map((c) => c.mean)
  const zMin = finiteMeans.length > 0 ? Math.min(...finiteMeans) : 0
  const zMax = finiteMeans.length > 0 ? Math.max(...finiteMeans) : 1
  const zSpan = zMax - zMin

  const annotations: Partial<Annotations>[] = []
  const annotateCells = factorALevels.length * factorBLevels.length <= 100

  for (const levelA of factorALevels) {
    const zRow: Array<number | null> = []
    const textRow: string[] = []
    for (const levelB of factorBLevels) {
      const cell = lookup.get(`${levelA}\0${levelB}`)
      if (!cell) {
        zRow.push(null)
        textRow.push(`<b>${levelA} × ${levelB}</b><br>No observations`)
        continue
      }
      zRow.push(cell.mean)
      const sdText = cell.std !== null ? formatMetric(cell.std, 3) : '—'
      const seText = cell.se !== null ? formatMetric(cell.se, 3) : '—'
      textRow.push(
        `<b>${levelA} × ${levelB}</b><br>Mean: ${formatMetric(cell.mean, 4)}<br>SD: ${sdText} · SE: ${seText}<br>n = ${cell.n}`,
      )
      if (annotateCells) {
        const norm = zSpan > 0 ? (cell.mean - zMin) / zSpan : 0.5
        const isDark = state.palette === 'rdbu' ? Math.abs(norm - 0.5) > 0.32 : norm < 0.48
        const labelText = cell.std !== null
          ? `${formatMetric(cell.mean, 2)} ± ${formatMetric(cell.std, 2)}<br>(n=${cell.n})`
          : `${formatMetric(cell.mean, 2)}<br>(n=${cell.n})`
        annotations.push({
          x: levelB,
          y: levelA,
          text: labelText,
          showarrow: false,
          font: {
            size: Math.max(9, Math.min(state.fontSize - 1, factorBLevels.length > 6 ? 9 : 11)),
            color: isDark ? '#ffffff' : '#0f172a',
          },
        })
      }
    }
    zMatrix.push(zRow)
    hoverText.push(textRow)
  }

  const data: Data[] = [
    {
      type: 'heatmap',
      x: factorBLevels,
      y: factorALevels,
      z: zMatrix,
      colorscale: paletteColorscale(state.palette, false),
      xgap: 2,
      ygap: 2,
      text: hoverText,
      hovertemplate: '%{text}<extra></extra>',
      colorbar: { title: { text: 'Cell mean' } },
    } as unknown as Data,
  ]

  const height = Math.max(360, Math.min(680, 170 + factorALevels.length * 52))
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: {
        title: { text: state.xLabel },
        type: 'category',
        categoryorder: 'array',
        categoryarray: factorBLevels,
        tickangle: factorBLevels.length > 5 ? -30 : 0,
        automargin: true,
      },
      yaxis: {
        title: { text: state.yLabel },
        type: 'category',
        categoryorder: 'array',
        categoryarray: factorALevels,
        autorange: 'reversed',
        automargin: true,
      },
      annotations,
      margin: { l: 96, r: 30, t: state.subtitle.trim() ? 66 : 48, b: 80 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: false,
  }
}

function buildInteractionPlotSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawCells = asArray(panel.cells)
    .map(asObject)
    .map((cell) => ({
      factorA: typeof cell.factorA === 'string' ? cell.factorA : String(cell.factor_a_level ?? ''),
      factorB: typeof cell.factorB === 'string' ? cell.factorB : String(cell.factor_b_level ?? ''),
      n: finite(cell.n) ?? 0,
      mean: finite(cell.mean),
      std: finite(cell.std),
      se: finite(cell.se),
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

  const factorALevels = asArray(panel.factorALevels).length > 0
    ? asArray(panel.factorALevels).map(String)
    : [...new Set(rawCells.map((c) => c.factorA))]
  const factorBLevels = asArray(panel.factorBLevels).length > 0
    ? asArray(panel.factorBLevels).map(String)
    : [...new Set(rawCells.map((c) => c.factorB))]

  const yCheck = sanitizePositiveForLog(rawCells.map((c) => c.mean), state.yScale, 'Y-axis', warnings)
  const yType = yCheck.effectiveScale
  const lookup = new Map(rawCells.map((cell) => [`${cell.factorA}\0${cell.factorB}`, cell]))
  const data: Data[] = []

  factorALevels.forEach((levelA, aIdx) => {
    const xs: string[] = []
    const ys: number[] = []
    const sePlus: number[] = []
    const seMinus: number[] = []
    const customdata: Array<[string, number, string, string]> = []
    for (const levelB of factorBLevels) {
      const cell = lookup.get(`${levelA}\0${levelB}`)
      if (!cell) continue
      if (yType === 'log' && cell.mean <= 0) continue
      const se = cell.se !== null && cell.se >= 0 ? cell.se : 0
      xs.push(levelB)
      ys.push(cell.mean)
      sePlus.push(se)
      seMinus.push(clampLogErrorMinus(cell.mean, se, yType === 'log'))
      customdata.push([
        levelA,
        cell.n,
        cell.std !== null ? formatMetric(cell.std, 3) : '—',
        cell.se !== null ? formatMetric(cell.se, 3) : '—',
      ])
    }
    if (xs.length === 0) return
    const color = paletteColor(state.palette, aIdx)
    const hasSe = sePlus.some((v) => v > 0)
    data.push({
      type: 'scatter',
      mode: 'lines+markers',
      name: levelA,
      x: xs,
      y: ys,
      line: { color, width: 2.4 },
      marker: { color, size: 9 },
      ...(hasSe
        ? {
            error_y: {
              type: 'data',
              symmetric: false,
              array: sePlus,
              arrayminus: seMinus,
              visible: true,
              color,
              thickness: 1.8,
              width: 6,
            },
          }
        : {}),
      customdata,
      hovertemplate: `<b>%{customdata[0]} × %{x}</b><br>Mean: %{y:.4g}<br>SE: %{customdata[3]} · SD: %{customdata[2]}<br>n = %{customdata[1]}<extra></extra>`,
    } as Data)
  })

  const height = 390
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: {
        title: { text: state.xLabel },
        type: 'category',
        categoryorder: 'array',
        categoryarray: factorBLevels,
        tickangle: factorBLevels.length > 6 ? -30 : 0,
        automargin: true,
      },
      yaxis: {
        title: { text: state.yLabel },
        type: yType,
      },
      legend: { orientation: 'h', y: -0.22, x: 0 },
      margin: { l: 64, r: 28, t: state.subtitle.trim() ? 66 : 48, b: 84 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: false,
  }
}

function buildDesignMatrixSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const factorNames = asArray(panel.factorNames).map(String)
  const matrix = asArray(panel.matrix).map((row) => asArray(row).map(finite))
  const runLabels = matrix.map((_, idx) => `Run ${idx + 1}`)
  const textMatrix = matrix.map((row) => row.map((v) => (v === null ? '—' : formatMetric(v, 2))))

  const data: Data[] = [
    {
      type: 'heatmap',
      x: factorNames,
      y: runLabels,
      z: matrix,
      text: textMatrix,
      texttemplate: matrix.length <= 36 && factorNames.length <= 12 ? '%{text}' : undefined,
      colorscale: paletteColorscale(state.palette, false),
      xgap: 2,
      ygap: 2,
      colorbar: { title: { text: 'Coded level' } },
      hovertemplate: '<b>%{y}</b> · %{x}<br>Level: %{z:.4g}<extra></extra>',
    } as unknown as Data,
  ]

  const height = Math.max(340, Math.min(680, 140 + matrix.length * 26))
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: { title: { text: state.xLabel }, side: 'top' },
      yaxis: { title: { text: state.yLabel }, autorange: 'reversed' },
      margin: { l: 76, r: 28, t: state.subtitle.trim() ? 86 : 68, b: 40 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: false,
  }
}

function buildCapabilityStripSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawValues = asArray(panel.values).map(finite).filter((v): v is number => v !== null)
  const logCheck = sanitizePositiveForLog(rawValues, state.xScale, 'X-axis', warnings)
  const xType = logCheck.effectiveScale
  const values = logCheck.values
  const lower = finite(panel.lower)
  const upper = finite(panel.upper)
  const target = finite(panel.target)
  const mean = finite(panel.mean)
  const useWebGL = values.length > WEBGL_POINT_THRESHOLD
  const traceType = scatterTraceType(values.length)

  const inSpec: Array<{ x: number; y: number; idx: number }> = []
  const outSpec: Array<{ x: number; y: number; idx: number; status: string }> = []
  values.forEach((v, idx) => {
    const jitterY = deterministicJitter(idx, 0.24)
    const below = lower !== null && v < lower
    const above = upper !== null && v > upper
    if (below || above) {
      outSpec.push({ x: v, y: jitterY, idx: idx + 1, status: below ? 'Below LSL' : 'Above USL' })
    } else {
      inSpec.push({ x: v, y: jitterY, idx: idx + 1 })
    }
  })

  const data: Data[] = []
  if (inSpec.length > 0) {
    data.push({
      type: traceType,
      mode: 'markers',
      name: 'In specification',
      x: inSpec.map((p) => p.x),
      y: inSpec.map((p) => p.y),
      customdata: inSpec.map((p) => p.idx),
      marker: { color: paletteColor(state.palette, 0), size: useWebGL ? 4.5 : 8, opacity: 0.85 },
      hovertemplate: `<b>Obs #%{customdata}</b><br>${state.xLabel}: %{x:.4g}<br>Status: In specification<extra></extra>`,
    } as Data)
  }
  if (outSpec.length > 0) {
    data.push({
      type: traceType,
      mode: 'markers',
      name: 'Out of specification',
      x: outSpec.map((p) => p.x),
      y: outSpec.map((p) => p.y),
      customdata: outSpec.map((p) => [p.idx, p.status]),
      marker: { color: ALERT_COLOR, size: useWebGL ? 6 : 9.5, symbol: 'diamond' },
      hovertemplate: `<b>Obs #%{customdata[0]}</b><br>${state.xLabel}: %{x:.4g}<br>Status: %{customdata[1]}<extra></extra>`,
    } as Data)
  }
  if (data.length === 0 && mean !== null) {
    data.push({
      type: 'scatter',
      mode: 'markers',
      name: 'Process mean',
      x: [mean],
      y: [0],
      marker: { color: paletteColor(state.palette, 0), size: 11, symbol: 'diamond' },
      hovertemplate: `Mean: %{x:.4g}<extra></extra>`,
    } as Data)
  }

  const shapes: Partial<Shape>[] = []
  const annotations: Partial<Annotations>[] = []
  if (lower !== null && upper !== null && (xType !== 'log' || (lower > 0 && upper > 0))) {
    shapes.push({
      type: 'rect',
      xref: 'x',
      yref: 'paper',
      x0: lower,
      x1: upper,
      y0: 0,
      y1: 1,
      fillcolor: hexToRgba(paletteColor(state.palette, 2), 0.14),
      line: { width: 0 },
      layer: 'below',
    })
  }

  const markers = [
    { val: lower, label: 'LSL', color: ALERT_COLOR, dash: 'dash' as const },
    { val: target, label: 'Target', color: REFERENCE_COLOR, dash: 'dot' as const },
    { val: mean, label: 'Mean', color: paletteColor(state.palette, 0), dash: 'solid' as const },
    { val: upper, label: 'USL', color: ALERT_COLOR, dash: 'dash' as const },
  ]
  markers.forEach((m, idx) => {
    if (m.val === null) return
    if (xType === 'log' && m.val <= 0) return
    shapes.push({
      type: 'line',
      xref: 'x',
      yref: 'paper',
      x0: m.val,
      x1: m.val,
      y0: 0,
      y1: 1,
      line: { color: m.color, width: m.label === 'Mean' ? 2.4 : 1.7, dash: m.dash },
    })
    annotations.push({
      x: xType === 'log' ? Math.log10(m.val) : m.val,
      y: idx % 2 === 0 ? 1.02 : 0.92,
      xref: 'x',
      yref: 'paper',
      text: `${m.label}: ${formatMetric(m.val)}`,
      showarrow: false,
      yanchor: 'bottom',
      font: { size: Math.max(9, state.fontSize - 2), color: m.color },
    })
  })

  const height = 270
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: { title: { text: state.xLabel }, type: xType },
      yaxis: {
        title: { text: state.yLabel },
        range: [-0.55, 0.55],
        showticklabels: false,
        zeroline: false,
      },
      shapes,
      annotations,
      legend: { orientation: 'h', y: -0.32, x: 0 },
      margin: { l: 56, r: 28, t: state.subtitle.trim() ? 72 : 56, b: 78 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: useWebGL,
  }
}

function buildSurfaceMapSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawCells = asArray(panel.cells)
    .map(asObject)
    .map((cell) => ({
      x: finite(cell.x),
      y: finite(cell.y),
      value: finite(cell.value),
    }))
    .filter((c): c is { x: number; y: number; value: number } => c.x !== null && c.y !== null && c.value !== null)

  const xs = [...new Set(rawCells.map((c) => c.x))].sort((a, b) => a - b)
  const ys = [...new Set(rawCells.map((c) => c.y))].sort((a, b) => a - b)
  const xMap = new Map(xs.map((v, i) => [v, i]))
  const yMap = new Map(ys.map((v, i) => [v, i]))
  const zMatrix: Array<Array<number | null>> = Array.from({ length: ys.length }, () =>
    new Array<number | null>(xs.length).fill(null),
  )
  for (const cell of rawCells) {
    const xi = xMap.get(cell.x)
    const yi = yMap.get(cell.y)
    if (xi !== undefined && yi !== undefined) {
      zMatrix[yi][xi] = cell.value
    }
  }

  const observed = asArray(panel.observed)
    .map(asObject)
    .map((pt, idx) => ({
      x: finite(pt.x),
      y: finite(pt.y),
      value: finite(pt.value),
      run: idx + 1,
    }))
    .filter((pt): pt is { x: number; y: number; value: number | null; run: number } => pt.x !== null && pt.y !== null)

  const stationaryObj = asObject(panel.stationaryPoint)
  const xFactor = typeof panel.xFactor === 'string' ? panel.xFactor : ''
  const yFactor = typeof panel.yFactor === 'string' ? panel.yFactor : ''
  const stationaryX = finite(stationaryObj[xFactor])
  const stationaryY = finite(stationaryObj[yFactor])
  const stationaryStatus = typeof panel.stationaryPointStatus === 'string' ? panel.stationaryPointStatus : ''
  const responseLabel = typeof panel.responseLabel === 'string' && panel.responseLabel.trim()
    ? panel.responseLabel.trim()
    : 'Predicted response'
  const colorscale = paletteColorscale(state.palette, false)

  const nearestGridZ = (tx: number, ty: number): number | null => {
    if (rawCells.length === 0) return null
    let bestVal = rawCells[0].value
    let bestDist = Infinity
    for (const c of rawCells) {
      const d = (c.x - tx) * (c.x - tx) + (c.y - ty) * (c.y - ty)
      if (d < bestDist) {
        bestDist = d
        bestVal = c.value
      }
    }
    return bestVal
  }

  if (state.surfaceMode === 'surface3d') {
    const data: Data[] = [
      {
        type: 'surface',
        name: responseLabel,
        x: xs,
        y: ys,
        z: zMatrix,
        colorscale,
        colorbar: { title: { text: responseLabel } },
        contours: {
          z: { show: true, usecolormap: true, highlightcolor: '#ffffff', project: { z: true } },
        },
        hovertemplate: `${state.xLabel}: %{x:.4g}<br>${state.yLabel}: %{y:.4g}<br>${responseLabel}: %{z:.4g}<extra></extra>`,
      } as unknown as Data,
    ]
    const obs3d = observed.filter((pt): pt is { x: number; y: number; value: number; run: number } => pt.value !== null)
    if (obs3d.length > 0) {
      data.push({
        type: 'scatter3d',
        mode: 'markers',
        name: 'Observed runs',
        x: obs3d.map((p) => p.x),
        y: obs3d.map((p) => p.y),
        z: obs3d.map((p) => p.value),
        customdata: obs3d.map((p) => p.run),
        marker: { color: '#ffffff', size: 5, line: { color: '#0f172a', width: 1.5 } },
        hovertemplate: `<b>Run #%{customdata}</b><br>${state.xLabel}: %{x:.4g}<br>${state.yLabel}: %{y:.4g}<br>Observed: %{z:.4g}<extra></extra>`,
      } as unknown as Data)
    }
    if (stationaryX !== null && stationaryY !== null) {
      const statZ = nearestGridZ(stationaryX, stationaryY)
      if (statZ !== null) {
        data.push({
          type: 'scatter3d',
          mode: 'markers',
          name: 'Stationary point',
          x: [stationaryX],
          y: [stationaryY],
          z: [statZ],
          marker: { color: ALERT_COLOR, size: 7, symbol: 'diamond' },
          hovertemplate: `<b>Stationary point</b>${stationaryStatus ? ` (${stationaryStatus.replaceAll('_', ' ')})` : ''}<br>${state.xLabel}: %{x:.4g}<br>${state.yLabel}: %{y:.4g}<br>Predicted: %{z:.4g}<extra></extra>`,
        } as unknown as Data)
      }
    }
    const height = 490
    return {
      data,
      layout: buildBaseLayout(state, height, {
        scene: {
          xaxis: { title: { text: state.xLabel } },
          yaxis: { title: { text: state.yLabel } },
          zaxis: { title: { text: responseLabel } },
        },
        margin: { l: 16, r: 16, t: state.subtitle.trim() ? 66 : 48, b: 20 },
      }),
      config: buildBaseConfig(state),
      height,
      warnings,
      usesWebGL: true,
    }
  }

  const data: Data[] = [
    {
      type: 'contour',
      name: responseLabel,
      x: xs,
      y: ys,
      z: zMatrix,
      colorscale,
      contours: { coloring: 'heatmap', showlabels: true },
      colorbar: { title: { text: responseLabel } },
      hovertemplate: `${state.xLabel}: %{x:.4g}<br>${state.yLabel}: %{y:.4g}<br>${responseLabel}: %{z:.4g}<extra></extra>`,
    } as unknown as Data,
  ]

  const useWebGL = observed.length > WEBGL_POINT_THRESHOLD
  if (observed.length > 0) {
    data.push({
      type: scatterTraceType(observed.length),
      mode: 'markers',
      name: 'Observed runs',
      x: observed.map((p) => p.x),
      y: observed.map((p) => p.y),
      customdata: observed.map((p) => [p.run, p.value ?? '—']),
      marker: { color: '#ffffff', size: 8, line: { color: '#0f172a', width: 2 } },
      hovertemplate: `<b>Run #%{customdata[0]}</b><br>${state.xLabel}: %{x:.4g}<br>${state.yLabel}: %{y:.4g}<br>Observed: %{customdata[1]}<extra></extra>`,
    } as Data)
  }
  if (stationaryX !== null && stationaryY !== null) {
    const inX = xs.length === 0 || (stationaryX >= xs[0] && stationaryX <= xs[xs.length - 1])
    const inY = ys.length === 0 || (stationaryY >= ys[0] && stationaryY <= ys[ys.length - 1])
    if (inX && inY) {
      data.push({
        type: 'scatter',
        mode: 'markers',
        name: 'Stationary point',
        x: [stationaryX],
        y: [stationaryY],
        marker: { color: ALERT_COLOR, size: 12, symbol: 'x', line: { color: '#ffffff', width: 1.5 } },
        hovertemplate: `<b>Stationary point</b>${stationaryStatus ? ` (${stationaryStatus.replaceAll('_', ' ')})` : ''}<br>${state.xLabel}: %{x:.4g}<br>${state.yLabel}: %{y:.4g}<extra></extra>`,
      } as Data)
    }
  }

  const height = 430
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: { title: { text: state.xLabel }, type: state.xScale === 'log' && xs.every((v) => v > 0) ? 'log' : 'linear' },
      yaxis: { title: { text: state.yLabel }, type: state.yScale === 'log' && ys.every((v) => v > 0) ? 'log' : 'linear' },
      legend: { orientation: 'h', y: -0.2, x: 0 },
      margin: { l: 64, r: 28, t: state.subtitle.trim() ? 66 : 48, b: 80 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: useWebGL,
  }
}

function buildCoefficientBarsSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawBars = asArray(panel.bars).map(asObject)
  const items = rawBars
    .map((bar, index) => {
      const value = finite(bar.value)
      if (value === null) return null
      const label = typeof bar.label === 'string' && bar.label.trim() ? bar.label.trim() : `Term ${index + 1}`
      const pVal = finite(bar.pValue) ?? finite(bar.p_value)
      const se = finite(bar.se) ?? finite(bar.std_error)
      const ciLow = finite(bar.ci_low) ?? finite(bar.low) ?? (se !== null ? value - 1.96 * se : null)
      const ciHigh = finite(bar.ci_high) ?? finite(bar.high) ?? (se !== null ? value + 1.96 * se : null)
      return {
        label,
        value,
        pVal,
        ciLow,
        ciHigh,
        significant: bar.significant === true,
      }
    })
    .filter((item): item is NonNullable<typeof item> => item !== null)

  const xCheck = sanitizePositiveForLog(items.map((i) => i.value), state.xScale, 'X-axis', warnings)
  const xType = xCheck.effectiveScale
  const active = xType === 'log' ? items.filter((i) => i.value > 0) : items
  const categories = active.map((i) => i.label)
  const hasAnyCI = active.some((i) => i.ciLow !== null && i.ciHigh !== null)

  const sigColor = paletteColor(state.palette, 0)
  const nsColor = MUTED_COLOR
  const data: Data[] = []

  if (hasAnyCI) {
    const groups = [
      { name: 'Significant (p < α)', rows: active.filter((i) => i.significant), color: sigColor, symbol: 'diamond' },
      { name: 'Not significant', rows: active.filter((i) => !i.significant), color: nsColor, symbol: 'circle' },
    ]
    for (const grp of groups) {
      if (grp.rows.length === 0) continue
      data.push({
        type: 'scatter',
        mode: 'markers',
        name: grp.name,
        x: grp.rows.map((r) => r.value),
        y: grp.rows.map((r) => r.label),
        marker: { color: grp.color, size: 10, symbol: grp.symbol },
        error_x: {
          type: 'data',
          symmetric: false,
          array: grp.rows.map((r) => (r.ciHigh !== null ? Math.max(0, r.ciHigh - r.value) : 0)),
          arrayminus: grp.rows.map((r) =>
            r.ciLow !== null ? clampLogErrorMinus(r.value, Math.max(0, r.value - r.ciLow), xType === 'log') : 0,
          ),
          visible: true,
          color: grp.color,
          thickness: 2,
          width: 5,
        },
        customdata: grp.rows.map((r) => [
          r.ciLow !== null && r.ciHigh !== null ? `[${formatMetric(r.ciLow)}, ${formatMetric(r.ciHigh)}]` : '—',
          r.pVal !== null ? formatMetric(r.pVal, 4) : '—',
        ]),
        hovertemplate: '<b>%{y}</b><br>Estimate: %{x:.4g}<br>CI: %{customdata[0]}<br>p-value: %{customdata[1]}<extra></extra>',
      } as Data)
    }
  } else {
    data.push({
      type: 'bar',
      orientation: 'h',
      name: 'Coefficient',
      x: active.map((r) => r.value),
      y: categories,
      marker: {
        color: active.map((r) => (r.significant ? hexToRgba(sigColor, 0.8) : hexToRgba(nsColor, 0.55))),
        line: { color: active.map((r) => (r.significant ? sigColor : nsColor)), width: 1.5 },
      },
      customdata: active.map((r) => [
        r.pVal !== null ? formatMetric(r.pVal, 4) : '—',
        r.significant ? 'Significant' : 'Not significant',
      ]),
      hovertemplate: '<b>%{y}</b><br>Estimate: %{x:.4g}<br>p-value: %{customdata[0]} (%{customdata[1]})<extra></extra>',
    } as Data)
    data.push({
      type: 'scatter',
      mode: 'markers',
      name: 'Point estimate',
      x: active.map((r) => r.value),
      y: categories,
      marker: {
        color: active.map((r) => (r.significant ? sigColor : nsColor)),
        size: 9,
        symbol: active.map((r) => (r.significant ? 'diamond' : 'circle')),
      },
      showlegend: false,
      hoverinfo: 'skip',
    } as Data)
  }

  const shapes: Partial<Shape>[] = []
  if (xType !== 'log') {
    shapes.push({
      type: 'line',
      xref: 'x',
      yref: 'paper',
      x0: 0,
      x1: 0,
      y0: 0,
      y1: 1,
      line: { color: REFERENCE_COLOR, width: 1.6, dash: 'dash' },
    })
  }

  const height = Math.max(320, Math.min(640, 120 + active.length * 36))
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: { title: { text: state.xLabel }, type: xType },
      yaxis: {
        title: { text: state.yLabel },
        type: 'category',
        categoryorder: 'array',
        categoryarray: categories,
        autorange: 'reversed',
        automargin: true,
      },
      shapes,
      legend: { orientation: 'h', y: -0.22, x: 0 },
      margin: { l: 140, r: 28, t: state.subtitle.trim() ? 66 : 48, b: 74 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: false,
  }
}

function buildHistogramGridSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawHists = asArray(panel.histograms)
    .map(asObject)
    .map((h, idx) => {
      const edges = asArray(h.edges).map(finite).filter((v): v is number => v !== null)
      const counts = asArray(h.counts).map(finite).filter((v): v is number => v !== null)
      return {
        label: typeof h.label === 'string' && h.label.trim() ? h.label.trim() : `Column ${idx + 1}`,
        edges,
        counts,
        mean: finite(h.mean),
        median: finite(h.median),
      }
    })
    .filter((h) => h.edges.length >= 2 && h.counts.length > 0)

  const cols = rawHists.length <= 1 ? 1 : rawHists.length === 2 ? 2 : 3
  const rows = Math.max(1, Math.ceil(rawHists.length / cols))
  const data: Data[] = []
  const shapes: Partial<Shape>[] = []
  const annotations: Partial<Annotations>[] = []
  const axisEntries: Record<string, unknown> = {}

  rawHists.forEach((hist, idx) => {
    const rebinned =
      state.binCount !== null && state.binCount >= 2
        ? rebinHistogram(hist.edges, hist.counts, state.binCount)
        : { edges: hist.edges, counts: hist.counts }
    const nBins = Math.min(rebinned.edges.length - 1, rebinned.counts.length)
    const centers: number[] = []
    const widths: number[] = []
    const ys: number[] = []
    const customdata: Array<[string, string]> = []
    for (let i = 0; i < nBins; i += 1) {
      const left = rebinned.edges[i]
      const right = rebinned.edges[i + 1]
      const count = rebinned.counts[i]
      if (!Number.isFinite(left) || !Number.isFinite(right) || !Number.isFinite(count)) continue
      centers.push((left + right) / 2)
      widths.push(Math.max(1e-9, (right - left) * 0.94))
      ys.push(count)
      customdata.push([formatMetric(left), formatMetric(right)])
    }

    const axisNum = idx + 1
    const xRef = axisNum === 1 ? 'x' : `x${axisNum}`
    const yRef = axisNum === 1 ? 'y' : `y${axisNum}`
    const xKey = axisNum === 1 ? 'xaxis' : `xaxis${axisNum}`
    const yKey = axisNum === 1 ? 'yaxis' : `yaxis${axisNum}`
    const color = paletteColor(state.palette, idx)

    data.push({
      type: 'bar',
      name: hist.label,
      x: centers,
      y: ys,
      width: widths,
      xaxis: xRef,
      yaxis: yRef,
      marker: { color: hexToRgba(color, 0.78), line: { color, width: 1 } },
      customdata,
      showlegend: false,
      hovertemplate: `<b>${hist.label}</b><br>Bin: [%{customdata[0]}, %{customdata[1]})<br>Count: %{y:.4g}<extra></extra>`,
    } as Data)

    axisEntries[xKey] = { title: { text: hist.label, font: { size: Math.max(10, state.fontSize - 1) } } }
    axisEntries[yKey] = { title: { text: idx % cols === 0 ? state.yLabel : '' } }

    if (hist.mean !== null) {
      shapes.push({
        type: 'line',
        xref: xRef as Shape['xref'],
        yref: `${yRef} domain` as Shape['yref'],
        x0: hist.mean,
        x1: hist.mean,
        y0: 0,
        y1: 1,
        line: { color: REFERENCE_COLOR, width: 1.5, dash: 'dash' },
      })
    }

    const summaryParts: string[] = [hist.label]
    if (hist.mean !== null) summaryParts.push(`μ=${formatMetric(hist.mean)}`)
    if (hist.median !== null) summaryParts.push(`med=${formatMetric(hist.median)}`)
    annotations.push({
      text: summaryParts.join(' · '),
      xref: `${xRef} domain` as Annotations['xref'],
      yref: `${yRef} domain` as Annotations['yref'],
      x: 0.5,
      y: 1.08,
      showarrow: false,
      font: { size: Math.max(10, state.fontSize - 1) },
    })
  })

  const height = Math.max(340, rows * 250 + 60)
  return {
    data,
    layout: buildBaseLayout(state, height, {
      grid: { rows, columns: cols, pattern: 'independent', ygap: 0.34, xgap: 0.12 },
      bargap: 0.04,
      shapes,
      annotations,
      ...axisEntries,
      margin: { l: 56, r: 24, t: state.subtitle.trim() ? 78 : 62, b: 56 },
    } as Partial<Layout>),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: false,
  }
}

function buildDualHistogramSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawEdges = asArray(panel.edges).map(finite).filter((v): v is number => v !== null)
  const rawA = asArray(panel.countsA).map(finite).filter((v): v is number => v !== null)
  const rawB = asArray(panel.countsB).map(finite).filter((v): v is number => v !== null)
  const labelA = typeof panel.labelA === 'string' && panel.labelA.trim() ? panel.labelA.trim() : 'Sample A'
  const labelB = typeof panel.labelB === 'string' && panel.labelB.trim() ? panel.labelB.trim() : 'Sample B'

  const binnedA =
    state.binCount !== null && state.binCount >= 2
      ? rebinHistogram(rawEdges, rawA, state.binCount)
      : { edges: rawEdges, counts: rawA }
  const binnedB =
    state.binCount !== null && state.binCount >= 2
      ? rebinHistogram(rawEdges, rawB, state.binCount)
      : { edges: rawEdges, counts: rawB }

  const edges = binnedA.edges
  const nBins = Math.min(edges.length - 1, binnedA.counts.length, binnedB.counts.length)
  const centers: number[] = []
  const widths: number[] = []
  const countsA: number[] = []
  const countsB: number[] = []
  const custom: Array<[string, string]> = []

  for (let i = 0; i < nBins; i += 1) {
    const left = edges[i]
    const right = edges[i + 1]
    const cA = binnedA.counts[i]
    const cB = binnedB.counts[i]
    if (!Number.isFinite(left) || !Number.isFinite(right) || !Number.isFinite(cA) || !Number.isFinite(cB)) continue
    centers.push((left + right) / 2)
    widths.push(Math.max(1e-9, (right - left) * 0.94))
    countsA.push(cA)
    countsB.push(cB)
    custom.push([formatMetric(left), formatMetric(right)])
  }

  const xCheck = sanitizePositiveForLog(centers, state.xScale, 'X-axis', warnings)
  const yCheck = sanitizePositiveForLog([...countsA, ...countsB], state.yScale, 'Y-axis', warnings)
  const colorA = paletteColor(state.palette, 0)
  const colorB = paletteColor(state.palette, 1)

  const keepIdx = centers
    .map((c, idx) => (xCheck.effectiveScale === 'log' && c <= 0 ? -1 : idx))
    .filter((idx) => idx >= 0)

  const data: Data[] = [
    {
      type: 'bar',
      name: labelA,
      x: keepIdx.map((i) => centers[i]),
      y: keepIdx.map((i) => countsA[i]),
      width: xCheck.effectiveScale === 'log' ? undefined : keepIdx.map((i) => widths[i]),
      marker: { color: hexToRgba(colorA, 0.56), line: { color: colorA, width: 1.2 } },
      customdata: keepIdx.map((i) => custom[i]),
      hovertemplate: `<b>${labelA}</b><br>Bin: [%{customdata[0]}, %{customdata[1]})<br>${state.yLabel}: %{y:.4g}<extra></extra>`,
    } as Data,
    {
      type: 'bar',
      name: labelB,
      x: keepIdx.map((i) => centers[i]),
      y: keepIdx.map((i) => countsB[i]),
      width: xCheck.effectiveScale === 'log' ? undefined : keepIdx.map((i) => widths[i]),
      marker: { color: hexToRgba(colorB, 0.56), line: { color: colorB, width: 1.2 } },
      customdata: keepIdx.map((i) => custom[i]),
      hovertemplate: `<b>${labelB}</b><br>Bin: [%{customdata[0]}, %{customdata[1]})<br>${state.yLabel}: %{y:.4g}<extra></extra>`,
    } as Data,
  ]

  const height = 380
  return {
    data,
    layout: buildBaseLayout(state, height, {
      barmode: 'overlay',
      xaxis: { title: { text: state.xLabel }, type: xCheck.effectiveScale },
      yaxis: { title: { text: state.yLabel }, type: yCheck.effectiveScale },
      legend: { orientation: 'h', y: -0.22, x: 0 },
      margin: { l: 64, r: 28, t: state.subtitle.trim() ? 66 : 48, b: 82 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: false,
  }
}

function buildCorrelationHeatmapSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawKeys = asArray(panel.keys).map(String)
  const rawMatrix = asArray(panel.matrix).map((row) => asArray(row).map(finite))
  const rawPMatrix = asArray(panel.pMatrix).map((row) => asArray(row).map(finite))
  const alpha = finite(panel.alpha) ?? 0.05

  const order =
    state.heatmapOrder === 'clustered' && rawKeys.length >= 3
      ? seriateCorrelationOrder(rawMatrix)
      : rawKeys.map((_, idx) => idx)

  const keys = order.map((idx) => rawKeys[idx])
  const matrix = order.map((rIdx) =>
    order.map((cIdx) => {
      const val = rawMatrix[rIdx]?.[cIdx] ?? null
      return val === null ? null : Math.max(-1, Math.min(1, val))
    }),
  )
  const pMatrix = order.map((rIdx) => order.map((cIdx) => rawPMatrix[rIdx]?.[cIdx] ?? null))

  const hoverText = keys.map((rowKey, rIdx) =>
    keys.map((colKey, cIdx) => {
      const rVal = matrix[rIdx]?.[cIdx] ?? null
      const pVal = pMatrix[rIdx]?.[cIdx] ?? null
      const rStr = rVal === null ? '—' : rVal.toFixed(3)
      const pStr = rIdx === cIdx ? 'diagonal' : pVal === null ? '—' : formatMetric(pVal, 4)
      return `<b>${rowKey} vs ${colKey}</b><br>r = ${rStr}<br>adj p = ${pStr}`
    }),
  )

  const annotations: Partial<Annotations>[] = []
  const annotateCells = keys.length <= 20
  if (annotateCells) {
    for (let rIdx = 0; rIdx < keys.length; rIdx += 1) {
      for (let cIdx = 0; cIdx < keys.length; cIdx += 1) {
        const val = matrix[rIdx]?.[cIdx] ?? null
        const pVal = pMatrix[rIdx]?.[cIdx] ?? null
        const isDiag = rIdx === cIdx
        const stars =
          !isDiag && pVal !== null
            ? pVal < 0.001
              ? '***'
              : pVal < 0.01
                ? '**'
                : pVal < alpha
                  ? '*'
                  : ''
            : ''
        const label = val === null ? '—' : `${val.toFixed(2)}${stars ? `<br>${stars}` : ''}`
        const highContrastLight = val !== null && Math.abs(val) > 0.55
        annotations.push({
          x: keys[cIdx],
          y: keys[rIdx],
          text: label,
          showarrow: false,
          font: {
            size: Math.max(9, Math.min(state.fontSize - 1, keys.length > 10 ? 9 : 11)),
            color: highContrastLight ? '#ffffff' : '#0f172a',
          },
        })
      }
    }
  }

  const data: Data[] = [
    {
      type: 'heatmap',
      x: keys,
      y: keys,
      z: matrix,
      zmin: -1,
      zmax: 1,
      zmid: 0,
      colorscale: paletteColorscale(state.palette, true),
      xgap: 2,
      ygap: 2,
      text: hoverText,
      hovertemplate: '%{text}<extra></extra>',
      colorbar: { title: { text: 'Correlation (r)' }, tickvals: [-1, -0.5, 0, 0.5, 1] },
    } as unknown as Data,
  ]

  const height = Math.max(380, Math.min(720, 180 + keys.length * 42))
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: {
        title: { text: state.xLabel },
        tickangle: keys.length > 5 ? -35 : 0,
        automargin: true,
      },
      yaxis: {
        title: { text: state.yLabel },
        autorange: 'reversed',
        automargin: true,
      },
      annotations,
      margin: { l: 100, r: 30, t: state.subtitle.trim() ? 66 : 48, b: 84 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: false,
  }
}

function formatRangeValue(value: number, unitSuffix: string, signed: boolean): string {
  const rounded2 = Math.round(value * 100) / 100
  const core = unitSuffix
    ? (Math.abs(value - rounded2) < 1e-6 ? Math.abs(rounded2).toFixed(2) : Number(Math.abs(value).toFixed(4)).toString())
    : formatMetric(value)
  if (!unitSuffix) return core
  const sign = signed ? (value > 0 ? '+' : value < 0 ? '-' : '') : (value < 0 ? '-' : '')
  return `${sign}${core}${unitSuffix}`
}

function buildRangeIntervalsSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawItems = asArray(panel.items).map(asObject)
  const unitSuffix = typeof panel.unitSuffix === 'string' ? panel.unitSuffix : ''
  const zeroCentered = panel.zeroCentered === true
  const signedUnit = zeroCentered && unitSuffix.length > 0
  const rawXRange = Array.isArray(panel.xRange) && panel.xRange.length === 2
    ? [finite(panel.xRange[0]), finite(panel.xRange[1])]
    : null
  const fixedXRange: [number, number] | null =
    rawXRange && rawXRange[0] !== null && rawXRange[1] !== null && rawXRange[0] < rawXRange[1]
      ? [rawXRange[0], rawXRange[1]]
      : null
  const maxAbsRange = finite(panel.maxAbsRange)
  const panelYLabel = typeof panel.yLabel === 'string' && panel.yLabel.trim() ? panel.yLabel.trim() : ''
  const effectiveYLabel = panelYLabel && state.yLabel === 'Item' ? panelYLabel : state.yLabel

  const items = rawItems
    .map((item, idx) => {
      const estimate = finite(item.estimate)
      if (estimate === null) return null
      const low = finite(item.low)
      const high = finite(item.high)
      return {
        label: typeof item.label === 'string' && item.label.trim() ? item.label.trim() : `Item ${idx + 1}`,
        estimate,
        low,
        high,
        badge: typeof item.badge === 'string' ? item.badge : '',
        unavailableReason: typeof item.unavailableReason === 'string' ? item.unavailableReason : '',
        significant: item.significant === true,
      }
    })
    .filter((i): i is NonNullable<typeof i> => i !== null)

  const xCheck = sanitizePositiveForLog(items.map((i) => i.estimate), state.xScale, 'X-axis', warnings)
  const xType = xCheck.effectiveScale
  const active = xType === 'log' ? items.filter((i) => i.estimate > 0) : items
  const categories = active.map((i) => i.label)
  const sigColor = paletteColor(state.palette, 0)
  const nsColor = paletteColor(state.palette, 1)
  const hasSigFlag = active.some((i) => i.significant)

  const groups = hasSigFlag
    ? [
        { name: 'Significant', rows: active.filter((i) => i.significant), color: sigColor, symbol: 'diamond' },
        { name: 'Other / NS', rows: active.filter((i) => !i.significant), color: nsColor, symbol: 'circle' },
      ]
    : [{ name: 'Estimate & Interval', rows: active, color: sigColor, symbol: 'diamond' }]

  const hoverXExpr = signedUnit
    ? `%{x:+.2f}${unitSuffix}`
    : unitSuffix
      ? `%{x:.2f}${unitSuffix}`
      : '%{x:.4g}'

  const data: Data[] = []
  for (const grp of groups) {
    if (grp.rows.length === 0) continue
    data.push({
      type: 'scatter',
      mode: 'markers',
      name: grp.name,
      x: grp.rows.map((r) => r.estimate),
      y: grp.rows.map((r) => r.label),
      cliponaxis: fixedXRange === null,
      marker: { color: grp.color, size: 10, symbol: grp.symbol },
      error_x: {
        type: 'data',
        symmetric: false,
        array: grp.rows.map((r) => (r.high !== null ? Math.max(0, r.high - r.estimate) : 0)),
        arrayminus: grp.rows.map((r) =>
          r.low !== null ? clampLogErrorMinus(r.estimate, Math.max(0, r.estimate - r.low), xType === 'log') : 0,
        ),
        visible: grp.rows.some((r) => r.low !== null && r.high !== null),
        color: grp.color,
        thickness: 2.2,
        width: 6,
      },
      customdata: grp.rows.map((r) => [
        r.low !== null && r.high !== null
          ? `[${formatRangeValue(r.low, unitSuffix, signedUnit)}, ${formatRangeValue(r.high, unitSuffix, signedUnit)}]`
          : r.unavailableReason
            ? `interval unavailable (${r.unavailableReason})`
            : 'point only',
        r.badge || '—',
      ]),
      hovertemplate: `<b>%{y}</b><br>${state.xLabel}: ${hoverXExpr}<br>Interval: %{customdata[0]}<br>Detail: %{customdata[1]}<extra></extra>`,
    } as Data)
  }

  const shapes: Partial<Shape>[] = []
  const annotations: Partial<Annotations>[] = []
  const reference = finite(panel.reference)
  if (reference !== null && (xType !== 'log' || reference > 0)) {
    shapes.push({
      type: 'line',
      xref: 'x',
      yref: 'paper',
      x0: reference,
      x1: reference,
      y0: 0,
      y1: 1,
      line: { color: REFERENCE_COLOR, width: 1.7, dash: 'dash' },
    })
    const refLabel = typeof panel.referenceLabel === 'string' && panel.referenceLabel.trim()
      ? panel.referenceLabel.trim()
      : `Ref ${formatMetric(reference)}`
    annotations.push({
      x: xType === 'log' ? Math.log10(reference) : reference,
      y: 1.02,
      xref: 'x',
      yref: 'paper',
      text: refLabel,
      showarrow: false,
      xanchor: 'left',
      yanchor: 'bottom',
      font: { size: Math.max(9, state.fontSize - 2), color: REFERENCE_COLOR },
    })
  }

  const xaxis: Partial<Layout['xaxis']> = {
    title: { text: state.xLabel },
    type: xType,
    ...(unitSuffix ? { ticksuffix: unitSuffix } : {}),
  }
  if (xType === 'linear') {
    if (fixedXRange !== null) {
      xaxis.range = fixedXRange
    } else if (zeroCentered) {
      let maxAbs = 0
      for (const item of active) {
        maxAbs = Math.max(maxAbs, Math.abs(item.estimate))
        if (item.low !== null) maxAbs = Math.max(maxAbs, Math.abs(item.low))
        if (item.high !== null) maxAbs = Math.max(maxAbs, Math.abs(item.high))
      }
      const padded = maxAbs > 0 ? maxAbs * 1.15 : 5
      const bound = maxAbsRange !== null && maxAbsRange > 0
        ? Math.min(maxAbsRange, Math.max(maxAbs, padded))
        : padded
      xaxis.range = [-bound, bound]
      xaxis.zeroline = true
    }
  }

  const height = Math.max(300, Math.min(680, 120 + active.length * 38))
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis,
      yaxis: {
        title: { text: effectiveYLabel },
        type: 'category',
        categoryorder: 'array',
        categoryarray: categories,
        autorange: 'reversed',
        automargin: true,
      },
      shapes,
      annotations,
      legend: { orientation: 'h', y: -0.22, x: 0 },
      margin: { l: 155, r: 30, t: state.subtitle.trim() ? 68 : 52, b: 76 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: false,
  }
}

function buildBarChartSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const bars = asArray(panel.bars)
    .map(asObject)
    .map((bar, idx) => {
      const value = finite(bar.value)
      if (value === null) return null
      return {
        label: typeof bar.label === 'string' && bar.label.trim() ? bar.label.trim() : `Bar ${idx + 1}`,
        value,
        tone: typeof bar.tone === 'string' ? bar.tone : '',
        detail: typeof bar.detail === 'string' ? bar.detail : '',
      }
    })
    .filter((b): b is NonNullable<typeof b> => b !== null)

  const yCheck = sanitizePositiveForLog(bars.map((b) => b.value), state.yScale, 'Y-axis', warnings)
  const yType = yCheck.effectiveScale
  const active = yType === 'log' ? bars.filter((b) => b.value > 0) : bars

  const colors = active.map((b, idx) =>
    b.tone === 'accent'
      ? paletteColor(state.palette, 0)
      : b.tone === 'secondary'
        ? paletteColor(state.palette, 1)
        : paletteColor(state.palette, idx),
  )

  const data: Data[] = [
    {
      type: 'bar',
      name: state.yLabel,
      x: active.map((b) => b.label),
      y: active.map((b) => b.value),
      marker: {
        color: colors.map((c) => hexToRgba(c, 0.82)),
        line: { color: colors, width: 1.5 },
      },
      text: active.map((b) => (b.detail ? `${formatMetric(b.value)} (${b.detail})` : formatMetric(b.value))),
      textposition: 'outside',
      customdata: active.map((b) => b.detail || '—'),
      hovertemplate: `<b>%{x}</b><br>${state.yLabel}: %{y:.4g}<br>Detail: %{customdata}<extra></extra>`,
    } as Data,
  ]

  const height = 360
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: { title: { text: state.xLabel }, type: 'category' },
      yaxis: { title: { text: state.yLabel }, type: yType },
      showlegend: false,
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: false,
  }
}

function buildClusterScatterSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawPoints = asArray(panel.points)
    .map(asObject)
    .map((pt, idx) => ({
      x: finite(pt.x),
      y: finite(pt.y),
      group: typeof pt.group === 'string' && pt.group.trim() ? pt.group.trim() : 'Samples',
      isMedoid: pt.isMedoid === true,
      label: typeof pt.label === 'string' && pt.label.trim() ? pt.label.trim() : `Point ${idx + 1}`,
    }))
    .filter((pt): pt is { x: number; y: number; group: string; isMedoid: boolean; label: string } => pt.x !== null && pt.y !== null)

  const { points, xType, yType } = filterPointsForScales(rawPoints, state.xScale, state.yScale, warnings)
  const useWebGL = points.length > WEBGL_POINT_THRESHOLD
  const traceType = scatterTraceType(points.length)
  const groups = [...new Set(points.map((p) => p.group))]

  const data: Data[] = []
  const groupColorMap = new Map<string, string>()
  groups.forEach((group, gIdx) => {
    const subset = points.filter((p) => p.group === group)
    const color = group === 'Noise' ? MUTED_COLOR : paletteColor(state.palette, gIdx)
    groupColorMap.set(group, color)
    data.push({
      type: traceType,
      mode: 'markers',
      name: group,
      x: subset.map((p) => p.x),
      y: subset.map((p) => p.y),
      customdata: subset.map((p) => [p.label, p.isMedoid ? 'Medoid' : 'Member']),
      marker: {
        color,
        size: useWebGL ? 4.5 : subset.length > 250 ? 5.5 : 8,
        opacity: group === 'Noise' ? 0.55 : 0.85,
      },
      hovertemplate: `<b>%{customdata[0]}</b> (${group})<br>${state.xLabel}: %{x:.4g}<br>${state.yLabel}: %{y:.4g}<br>Role: %{customdata[1]}<extra></extra>`,
    } as Data)
  })

  const medoids = points.filter((p) => p.isMedoid)
  if (medoids.length > 0) {
    data.push({
      type: scatterTraceType(medoids.length),
      mode: 'markers',
      name: 'Medoids',
      x: medoids.map((p) => p.x),
      y: medoids.map((p) => p.y),
      customdata: medoids.map((p) => [p.label, p.group]),
      marker: {
        color: REFERENCE_COLOR,
        size: 13,
        symbol: 'diamond-open',
        line: { color: REFERENCE_COLOR, width: 2.4 },
      },
      hovertemplate: `<b>Medoid: %{customdata[0]}</b> (%{customdata[1]})<br>${state.xLabel}: %{x:.4g}<br>${state.yLabel}: %{y:.4g}<extra></extra>`,
    } as Data)
  }

  const annotations: Partial<Annotations>[] = []
  if (xType === 'linear' && yType === 'linear') {
    const rawEllipses = asArray(panel.groupEllipses)
      .map(asObject)
      .map((item) => ({
        group: typeof item.group === 'string' && item.group.trim() ? item.group.trim() : '',
        cx: finite(item.cx) ?? finite(item.centroid_pc1),
        cy: finite(item.cy) ?? finite(item.centroid_pc2),
        rx: finite(item.rx),
        ry: finite(item.ry),
        angleDeg: finite(item.angleDeg) ?? finite(item.angle_deg) ?? 0,
      }))
      .filter(
        (e): e is { group: string; cx: number; cy: number; rx: number; ry: number; angleDeg: number } =>
          e.group.length > 0 && e.cx !== null && e.cy !== null && e.rx !== null && e.ry !== null && (e.rx > 0 || e.ry > 0),
      )

    rawEllipses.forEach((ellipse, eIdx) => {
      const color = groupColorMap.get(ellipse.group) ?? paletteColor(state.palette, eIdx)
      const rad = (ellipse.angleDeg * Math.PI) / 180
      const cosA = Math.cos(rad)
      const sinA = Math.sin(rad)
      const segments = 64
      const ex: number[] = []
      const ey: number[] = []
      for (let step = 0; step <= segments; step += 1) {
        const theta = (2 * Math.PI * step) / segments
        const lx = ellipse.rx * Math.cos(theta)
        const ly = ellipse.ry * Math.sin(theta)
        ex.push(ellipse.cx + lx * cosA - ly * sinA)
        ey.push(ellipse.cy + lx * sinA + ly * cosA)
      }
      data.push({
        type: 'scatter',
        mode: 'lines',
        name: `${ellipse.group} contour`,
        x: ex,
        y: ey,
        line: { color, width: 1.8, dash: 'dash' },
        hoverinfo: 'skip',
        showlegend: false,
      } as Data)
    })

    const rawLoadings = asArray(panel.loadingVectors)
      .map(asObject)
      .map((vec, idx) => ({
        label: typeof vec.label === 'string' && vec.label.trim() ? vec.label.trim() : `Feature ${idx + 1}`,
        dx: finite(vec.dx) ?? finite(vec.pc1),
        dy: finite(vec.dy) ?? finite(vec.pc2),
      }))
      .filter((v): v is { label: string; dx: number; dy: number } => v.dx !== null && v.dy !== null && Math.hypot(v.dx, v.dy) > 0)

    if (rawLoadings.length > 0 && points.length > 0) {
      const maxAbsX = Math.max(...points.map((p) => Math.abs(p.x)), 0)
      const maxAbsY = Math.max(...points.map((p) => Math.abs(p.y)), 0)
      const maxLoad = Math.max(...rawLoadings.map((v) => Math.hypot(v.dx, v.dy)), 0)
      if (maxLoad > 0 && (maxAbsX > 0 || maxAbsY > 0)) {
        const scaleX = ((maxAbsX > 0 ? maxAbsX : maxAbsY) * 0.75) / maxLoad
        const scaleY = ((maxAbsY > 0 ? maxAbsY : maxAbsX) * 0.75) / maxLoad
        const tipX: number[] = []
        const tipY: number[] = []
        const tipCustom: Array<[string, number, number]> = []
        for (const vec of rawLoadings) {
          const tx = vec.dx * scaleX
          const ty = vec.dy * scaleY
          tipX.push(tx)
          tipY.push(ty)
          tipCustom.push([vec.label, vec.dx, vec.dy])
          annotations.push({
            x: tx,
            y: ty,
            ax: 0,
            ay: 0,
            xref: 'x',
            yref: 'y',
            axref: 'x',
            ayref: 'y',
            text: vec.label,
            showarrow: true,
            arrowhead: 2,
            arrowsize: 1,
            arrowwidth: 1.8,
            arrowcolor: REFERENCE_COLOR,
            font: { size: Math.max(9, state.fontSize - 1), color: REFERENCE_COLOR },
          })
        }
        data.push({
          type: 'scatter',
          mode: 'markers',
          name: 'Feature loadings',
          x: tipX,
          y: tipY,
          customdata: tipCustom,
          marker: { color: REFERENCE_COLOR, size: 6, symbol: 'triangle-up', opacity: 0.85 },
          hovertemplate: '<b>Loading: %{customdata[0]}</b><br>PC1: %{customdata[1]:.4f}<br>PC2: %{customdata[2]:.4f}<extra></extra>',
        } as Data)
      }
    }
  }

  const height = 400
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: { title: { text: state.xLabel }, type: xType },
      yaxis: { title: { text: state.yLabel }, type: yType },
      ...(annotations.length > 0 ? { annotations } : {}),
      legend: { orientation: 'h', y: -0.22, x: 0 },
      margin: { l: 64, r: 28, t: state.subtitle.trim() ? 66 : 48, b: 82 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: useWebGL,
  }
}

function buildScreeChartSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const components = asArray(panel.components)
    .map(asObject)
    .map((c, idx) => ({
      label: typeof c.label === 'string' && c.label.trim() ? c.label.trim() : `PC${idx + 1}`,
      ratio: finite(c.ratio),
      cumulative: finite(c.cumulative),
      singularValue: finite(c.singularValue),
    }))
    .filter((c): c is { label: string; ratio: number; cumulative: number | null; singularValue: number | null } => c.ratio !== null)

  const yCheck = sanitizePositiveForLog(components.map((c) => c.ratio), state.yScale, 'Y-axis', warnings)
  const yType = yCheck.effectiveScale
  const active = yType === 'log' ? components.filter((c) => c.ratio > 0) : components

  const barColor = paletteColor(state.palette, 0)
  const lineColor = paletteColor(state.palette, 1)

  const data: Data[] = [
    {
      type: 'bar',
      name: 'Explained variance',
      x: active.map((c) => c.label),
      y: active.map((c) => c.ratio),
      marker: { color: hexToRgba(barColor, 0.78), line: { color: barColor, width: 1.5 } },
      customdata: active.map((c) => (c.singularValue !== null ? formatMetric(c.singularValue) : '—')),
      hovertemplate: '<b>%{x}</b><br>Explained: %{y:.1%}<br>Singular value: %{customdata}<extra></extra>',
    } as Data,
  ]

  const cumComps = active.filter((c): c is typeof c & { cumulative: number } => c.cumulative !== null && (yType !== 'log' || c.cumulative > 0))
  if (cumComps.length > 0) {
    data.push({
      type: 'scatter',
      mode: 'lines+markers',
      name: 'Cumulative variance',
      x: cumComps.map((c) => c.label),
      y: cumComps.map((c) => c.cumulative),
      line: { color: lineColor, width: 2.5 },
      marker: { color: lineColor, size: 8 },
      hovertemplate: '<b>%{x}</b><br>Cumulative: %{y:.1%}<extra></extra>',
    } as Data)
  }

  const height = 380
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: { title: { text: state.xLabel }, type: 'category' },
      yaxis: {
        title: { text: state.yLabel },
        type: yType,
        tickformat: '.0%',
        ...(yType === 'linear' ? { range: [0, 1.06] } : {}),
      },
      legend: { orientation: 'h', y: -0.22, x: 0 },
      margin: { l: 64, r: 28, t: state.subtitle.trim() ? 66 : 48, b: 82 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: false,
  }
}

function buildBlockSemSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawPoints = asArray(panel.points)
    .map(asObject)
    .map((pt) => ({
      x: finite(pt.x),
      y: finite(pt.y),
      err: finite(pt.err) ?? 0,
      nBlocks: finite(pt.nBlocks) ?? 0,
    }))
    .filter((pt): pt is { x: number; y: number; err: number; nBlocks: number } => pt.x !== null && pt.y !== null)
    .sort((a, b) => a.x - b.x)

  const { points, xType, yType } = filterPointsForScales(rawPoints, state.xScale, state.yScale, warnings)
  const useWebGL = points.length > WEBGL_POINT_THRESHOLD
  const color = paletteColor(state.palette, 0)

  const data: Data[] = [
    {
      type: scatterTraceType(points.length),
      mode: 'lines+markers',
      name: 'Block SEM (± error)',
      x: points.map((p) => p.x),
      y: points.map((p) => p.y),
      line: { color, width: 2.2 },
      marker: { color, size: 7 },
      error_y: {
        type: 'data',
        symmetric: false,
        array: points.map((p) => Math.max(0, p.err)),
        arrayminus: points.map((p) => clampLogErrorMinus(p.y, Math.max(0, p.err), yType === 'log')),
        visible: points.some((p) => p.err > 0),
        color,
        thickness: 1.6,
        width: 5,
      },
      customdata: points.map((p) => [p.nBlocks, p.err]),
      hovertemplate: `<b>Block size %{x:.4g}</b> (%{customdata[0]} blocks)<br>${state.yLabel}: %{y:.4g} ± %{customdata[1]:.4g}<extra></extra>`,
    } as Data,
  ]

  const shapes: Partial<Shape>[] = []
  const annotations: Partial<Annotations>[] = []
  const naiveSem = finite(panel.naiveSem)
  if (naiveSem !== null && (yType !== 'log' || naiveSem > 0)) {
    shapes.push({
      type: 'line',
      xref: 'paper',
      yref: 'y',
      x0: 0,
      x1: 1,
      y0: naiveSem,
      y1: naiveSem,
      line: { color: REFERENCE_COLOR, width: 1.7, dash: 'dash' },
    })
    annotations.push({
      x: 1,
      y: yType === 'log' ? Math.log10(naiveSem) : naiveSem,
      xref: 'paper',
      yref: 'y',
      text: `Naive SEM (${formatMetric(naiveSem)})`,
      showarrow: false,
      xanchor: 'right',
      yanchor: 'bottom',
      font: { size: Math.max(9, state.fontSize - 2), color: REFERENCE_COLOR },
    })
  }

  const height = 380
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: { title: { text: state.xLabel }, type: xType },
      yaxis: { title: { text: state.yLabel }, type: yType },
      shapes,
      annotations,
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: useWebGL,
  }
}

function buildAcfBarsSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawLags = asArray(panel.lags)
    .map(asObject)
    .map((item) => ({ lag: finite(item.lag), value: finite(item.value) }))
    .filter((item): item is { lag: number; value: number } => item.lag !== null && item.value !== null)

  const xCheck = sanitizePositiveForLog(rawLags.map((l) => l.lag), state.xScale, 'X-axis', warnings)
  const yCheck = sanitizePositiveForLog(rawLags.map((l) => l.value), state.yScale, 'Y-axis', warnings)
  const lags = rawLags.filter(
    (l) => (xCheck.effectiveScale !== 'log' || l.lag > 0) && (yCheck.effectiveScale !== 'log' || l.value > 0),
  )
  const posColor = paletteColor(state.palette, 0)
  const negColor = paletteColor(state.palette, 1)

  const data: Data[] = [
    {
      type: 'bar',
      name: 'ACF',
      x: lags.map((l) => l.lag),
      y: lags.map((l) => l.value),
      marker: {
        color: lags.map((l) => (l.value >= 0 ? hexToRgba(posColor, 0.82) : hexToRgba(negColor, 0.82))),
        line: { color: lags.map((l) => (l.value >= 0 ? posColor : negColor)), width: 1.2 },
      },
      hovertemplate: '<b>Lag %{x}</b><br>Autocorrelation: %{y:.4f}<extra></extra>',
    } as Data,
  ]

  const shapes: Partial<Shape>[] = []
  const annotations: Partial<Annotations>[] = []
  const bound = finite(panel.bound)
  if (bound !== null && bound > 0 && bound <= 1 && yCheck.effectiveScale === 'linear') {
    shapes.push(
      {
        type: 'rect',
        xref: 'paper',
        yref: 'y',
        x0: 0,
        x1: 1,
        y0: -bound,
        y1: bound,
        fillcolor: hexToRgba(REFERENCE_COLOR, 0.12),
        line: { width: 0 },
        layer: 'below',
      },
      {
        type: 'line',
        xref: 'paper',
        yref: 'y',
        x0: 0,
        x1: 1,
        y0: bound,
        y1: bound,
        line: { color: REFERENCE_COLOR, width: 1.4, dash: 'dash' },
      },
      {
        type: 'line',
        xref: 'paper',
        yref: 'y',
        x0: 0,
        x1: 1,
        y0: -bound,
        y1: -bound,
        line: { color: REFERENCE_COLOR, width: 1.4, dash: 'dash' },
      },
    )
    annotations.push({
      x: 1,
      y: bound,
      xref: 'paper',
      yref: 'y',
      text: `±1.96/√n (±${formatMetric(bound)})`,
      showarrow: false,
      xanchor: 'right',
      yanchor: 'bottom',
      font: { size: Math.max(9, state.fontSize - 2), color: REFERENCE_COLOR },
    })
  }

  const height = 380
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: { title: { text: state.xLabel }, type: xCheck.effectiveScale },
      yaxis: {
        title: { text: state.yLabel },
        type: yCheck.effectiveScale,
        ...(yCheck.effectiveScale === 'linear' ? { range: [-1.08, 1.08] } : {}),
      },
      shapes,
      annotations,
      showlegend: false,
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: false,
  }
}

function buildRocCurveSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  type CurvePoint = { x: number; y: number; threshold: number | null; seriesIdx: number }
  const parseCurvePoints = (raw: unknown, seriesIdx: number): CurvePoint[] =>
    asArray(raw)
      .map(asObject)
      .map((pt) => ({ x: finite(pt.x), y: finite(pt.y), threshold: finite(pt.threshold), seriesIdx }))
      .filter((pt): pt is CurvePoint => pt.x !== null && pt.y !== null)

  const rawSeries = asArray(panel.series)
    .map(asObject)
    .map((entry, idx) => ({
      name:
        typeof entry.aucLabel === 'string' && entry.aucLabel.trim()
          ? entry.aucLabel.trim()
          : typeof entry.label === 'string' && entry.label.trim()
            ? entry.label.trim()
            : `Series ${idx + 1}`,
      points: parseCurvePoints(entry.points, idx),
    }))
    .filter((entry) => entry.points.length >= 2)

  const fallbackLabel = typeof panel.aucLabel === 'string' && panel.aucLabel.trim() ? panel.aucLabel.trim() : 'ROC curve'
  const seriesEntries = rawSeries.length > 0
    ? rawSeries
    : [{ name: fallbackLabel, points: parseCurvePoints(panel.points, 0) }]

  const allRawPoints = seriesEntries.flatMap((entry) => entry.points)
  const { points: filteredAll, xType, yType } = filterPointsForScales(allRawPoints, state.xScale, state.yScale, warnings)
  const useWebGL = filteredAll.length > WEBGL_POINT_THRESHOLD
  const isMultiSeries = seriesEntries.length > 1

  const data: Data[] = []
  seriesEntries.forEach((entry, idx) => {
    const pts = filteredAll.filter((p) => p.seriesIdx === idx)
    if (pts.length === 0 && isMultiSeries) return
    const color = paletteColor(state.palette, idx)
    data.push({
      type: scatterTraceType(pts.length),
      mode: pts.length > 120 || isMultiSeries ? 'lines' : 'lines+markers',
      name: entry.name,
      x: pts.map((p) => p.x),
      y: pts.map((p) => p.y),
      fill: !isMultiSeries && yType === 'linear' && xType === 'linear' ? 'tozeroy' : undefined,
      fillcolor: !isMultiSeries ? hexToRgba(color, 0.14) : undefined,
      line: { color, width: isMultiSeries && idx === 0 ? 2.8 : 2.3 },
      marker: { color, size: 6 },
      customdata: pts.map((p) => (p.threshold !== null ? formatMetric(p.threshold, 4) : '—')),
      hovertemplate: `<b>${entry.name}</b><br>FPR: %{x:.4f}<br>TPR: %{y:.4f}<br>Threshold: %{customdata}<extra></extra>`,
    } as Data)
  })

  if (xType === 'linear' && yType === 'linear') {
    data.push({
      type: 'scatter',
      mode: 'lines',
      name: 'Chance (AUC = 0.5)',
      x: [0, 1],
      y: [0, 1],
      line: { color: MUTED_COLOR, width: 1.5, dash: 'dash' },
      hoverinfo: 'skip',
    } as Data)
  }

  const height = 390
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: { title: { text: state.xLabel }, type: xType, ...(xType === 'linear' ? { range: [0, 1] } : {}) },
      yaxis: { title: { text: state.yLabel }, type: yType, ...(yType === 'linear' ? { range: [0, 1] } : {}) },
      legend: { orientation: 'h', y: -0.22, x: 0 },
      margin: { l: 64, r: 28, t: state.subtitle.trim() ? 66 : 48, b: 82 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: useWebGL,
  }
}

function buildPrCurveSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  type CurvePoint = { x: number; y: number; threshold: number | null; seriesIdx: number }
  const parseCurvePoints = (raw: unknown, seriesIdx: number): CurvePoint[] =>
    asArray(raw)
      .map(asObject)
      .map((pt) => ({ x: finite(pt.x), y: finite(pt.y), threshold: finite(pt.threshold), seriesIdx }))
      .filter((pt): pt is CurvePoint => pt.x !== null && pt.y !== null)

  const rawSeries = asArray(panel.series)
    .map(asObject)
    .map((entry, idx) => ({
      name:
        typeof entry.aucLabel === 'string' && entry.aucLabel.trim()
          ? entry.aucLabel.trim()
          : typeof entry.label === 'string' && entry.label.trim()
            ? entry.label.trim()
            : `Series ${idx + 1}`,
      points: parseCurvePoints(entry.points, idx),
    }))
    .filter((entry) => entry.points.length >= 2)

  const fallbackLabel = typeof panel.aucLabel === 'string' && panel.aucLabel.trim() ? panel.aucLabel.trim() : 'PR curve'
  const seriesEntries = rawSeries.length > 0
    ? rawSeries
    : [{ name: fallbackLabel, points: parseCurvePoints(panel.points, 0) }]

  const allRawPoints = seriesEntries.flatMap((entry) => entry.points)
  const { points: filteredAll, xType, yType } = filterPointsForScales(allRawPoints, state.xScale, state.yScale, warnings)
  const useWebGL = filteredAll.length > WEBGL_POINT_THRESHOLD
  const isMultiSeries = seriesEntries.length > 1
  const baseRate = finite(panel.baseRate)

  const data: Data[] = []
  seriesEntries.forEach((entry, idx) => {
    const pts = filteredAll.filter((p) => p.seriesIdx === idx)
    if (pts.length === 0 && isMultiSeries) return
    const color = isMultiSeries ? paletteColor(state.palette, idx) : paletteColor(state.palette, 1)
    data.push({
      type: scatterTraceType(pts.length),
      mode: pts.length > 120 || isMultiSeries ? 'lines' : 'lines+markers',
      name: entry.name,
      x: pts.map((p) => p.x),
      y: pts.map((p) => p.y),
      fill: !isMultiSeries && yType === 'linear' && xType === 'linear' ? 'tozeroy' : undefined,
      fillcolor: !isMultiSeries ? hexToRgba(color, 0.14) : undefined,
      line: { color, width: isMultiSeries && idx === 0 ? 2.8 : 2.3 },
      marker: { color, size: 6 },
      customdata: pts.map((p) => (p.threshold !== null ? formatMetric(p.threshold, 4) : '—')),
      hovertemplate: `<b>${entry.name}</b><br>Recall: %{x:.4f}<br>Precision: %{y:.4f}<br>Threshold: %{customdata}<extra></extra>`,
    } as Data)
  })

  const shapes: Partial<Shape>[] = []
  const annotations: Partial<Annotations>[] = []
  if (baseRate !== null && (yType !== 'log' || baseRate > 0)) {
    shapes.push({
      type: 'line',
      xref: 'paper',
      yref: 'y',
      x0: 0,
      x1: 1,
      y0: baseRate,
      y1: baseRate,
      line: { color: REFERENCE_COLOR, width: 1.6, dash: 'dash' },
    })
    annotations.push({
      x: 1,
      y: yType === 'log' ? Math.log10(baseRate) : baseRate,
      xref: 'paper',
      yref: 'y',
      text: `Base rate (${formatMetric(baseRate)})`,
      showarrow: false,
      xanchor: 'right',
      yanchor: 'bottom',
      font: { size: Math.max(9, state.fontSize - 2), color: REFERENCE_COLOR },
    })
  }

  const height = 390
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: { title: { text: state.xLabel }, type: xType, ...(xType === 'linear' ? { range: [0, 1] } : {}) },
      yaxis: { title: { text: state.yLabel }, type: yType, ...(yType === 'linear' ? { range: [0, 1] } : {}) },
      shapes,
      annotations,
      legend: { orientation: 'h', y: -0.22, x: 0 },
      margin: { l: 64, r: 28, t: state.subtitle.trim() ? 66 : 48, b: 82 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: useWebGL,
  }
}

function buildParetoScatterSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawFrontier = asArray(panel.frontierPoints)
    .map(asObject)
    .map((pt, idx) => ({ x: finite(pt.x), y: finite(pt.y), index: finite(pt.index) ?? idx, front: true }))
    .filter((pt): pt is { x: number; y: number; index: number; front: boolean } => pt.x !== null && pt.y !== null)
  const rawDominated = asArray(panel.dominatedPoints)
    .map(asObject)
    .map((pt, idx) => ({ x: finite(pt.x), y: finite(pt.y), index: finite(pt.index) ?? idx, front: false }))
    .filter((pt): pt is { x: number; y: number; index: number; front: boolean } => pt.x !== null && pt.y !== null)

  const combined = filterPointsForScales([...rawDominated, ...rawFrontier], state.xScale, state.yScale, warnings)
  const dominated = combined.points.filter((p) => !p.front)
  const frontier = combined.points.filter((p) => p.front).sort((a, b) => a.x - b.x)
  const totalPoints = combined.points.length
  const useWebGL = totalPoints > WEBGL_POINT_THRESHOLD
  const traceType = scatterTraceType(totalPoints)
  const frontColor = paletteColor(state.palette, 0)

  const data: Data[] = []
  if (dominated.length > 0) {
    data.push({
      type: traceType,
      mode: 'markers',
      name: 'Dominated',
      x: dominated.map((p) => p.x),
      y: dominated.map((p) => p.y),
      customdata: dominated.map((p) => p.index),
      marker: { color: MUTED_COLOR, size: useWebGL ? 4 : 6, opacity: 0.55 },
      hovertemplate: `<b>Candidate #%{customdata}</b> (Dominated)<br>${state.xLabel}: %{x:.4g}<br>${state.yLabel}: %{y:.4g}<extra></extra>`,
    } as Data)
  }
  if (frontier.length > 0) {
    data.push({
      type: traceType,
      mode: 'lines+markers',
      name: 'Pareto front',
      x: frontier.map((p) => p.x),
      y: frontier.map((p) => p.y),
      customdata: frontier.map((p) => p.index),
      line: { color: frontColor, width: 2.2 },
      marker: { color: frontColor, size: useWebGL ? 6 : 9, symbol: 'diamond' },
      hovertemplate: `<b>Candidate #%{customdata}</b> (Pareto optimal)<br>${state.xLabel}: %{x:.4g}<br>${state.yLabel}: %{y:.4g}<extra></extra>`,
    } as Data)
  }

  const height = 400
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: { title: { text: state.xLabel }, type: combined.xType },
      yaxis: { title: { text: state.yLabel }, type: combined.yType },
      legend: { orientation: 'h', y: -0.22, x: 0 },
      margin: { l: 64, r: 28, t: state.subtitle.trim() ? 66 : 48, b: 82 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: useWebGL,
  }
}

function buildScatterFitSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawObserved = asArray(panel.observed)
    .map(asObject)
    .map((pt, idx) => ({ x: finite(pt.x), y: finite(pt.y), kind: 'obs' as const, index: idx + 1 }))
    .filter((pt): pt is { x: number; y: number; kind: 'obs'; index: number } => pt.x !== null && pt.y !== null)
  const rawFitted = asArray(panel.fitted)
    .map(asObject)
    .map((pt, idx) => ({ x: finite(pt.x), y: finite(pt.y), kind: 'fit' as const, index: idx + 1 }))
    .filter((pt): pt is { x: number; y: number; kind: 'fit'; index: number } => pt.x !== null && pt.y !== null)

  const combined = filterPointsForScales([...rawObserved, ...rawFitted], state.xScale, state.yScale, warnings)
  const obs = combined.points.filter((p) => p.kind === 'obs')
  const fit = combined.points.filter((p) => p.kind === 'fit').sort((a, b) => a.x - b.x)
  const totalPoints = combined.points.length
  const useWebGL = totalPoints > WEBGL_POINT_THRESHOLD
  const traceType = scatterTraceType(totalPoints)

  const data: Data[] = []
  if (obs.length > 0) {
    data.push({
      type: traceType,
      mode: 'markers',
      name: 'Observed',
      x: obs.map((p) => p.x),
      y: obs.map((p) => p.y),
      customdata: obs.map((p) => p.index),
      marker: { color: paletteColor(state.palette, 0), size: useWebGL ? 4.5 : 8, opacity: 0.85 },
      hovertemplate: `<b>Obs #%{customdata}</b><br>${state.xLabel}: %{x:.4g}<br>${state.yLabel}: %{y:.4g}<extra></extra>`,
    } as Data)
  }
  if (fit.length > 0) {
    data.push({
      type: traceType,
      mode: 'lines',
      name: 'Fitted model',
      x: fit.map((p) => p.x),
      y: fit.map((p) => p.y),
      line: { color: paletteColor(state.palette, 1), width: 2.6 },
      hovertemplate: `<b>Fitted</b><br>${state.xLabel}: %{x:.4g}<br>Predicted: %{y:.4g}<extra></extra>`,
    } as Data)
  }

  const height = 380
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: { title: { text: state.xLabel }, type: combined.xType },
      yaxis: { title: { text: state.yLabel }, type: combined.yType },
      legend: { orientation: 'h', y: -0.22, x: 0 },
      margin: { l: 64, r: 28, t: state.subtitle.trim() ? 66 : 48, b: 82 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: useWebGL,
  }
}

function buildResidualsSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawPoints = asArray(panel.points)
    .map(asObject)
    .map((pt, idx) => ({
      x: finite(pt.x),
      y: finite(pt.y),
      index: finite(pt.index) ?? idx + 1,
      flagged: pt.flagged === true,
    }))
    .filter((pt): pt is { x: number; y: number; index: number; flagged: boolean } => pt.x !== null && pt.y !== null)

  const { points, xType, yType } = filterPointsForScales(rawPoints, state.xScale, state.yScale, warnings)
  const useWebGL = points.length > WEBGL_POINT_THRESHOLD
  const traceType = scatterTraceType(points.length)
  const normal = points.filter((p) => !p.flagged)
  const flagged = points.filter((p) => p.flagged)

  const data: Data[] = []
  if (normal.length > 0) {
    data.push({
      type: traceType,
      mode: 'markers',
      name: 'Residual',
      x: normal.map((p) => p.x),
      y: normal.map((p) => p.y),
      customdata: normal.map((p) => p.index),
      marker: { color: paletteColor(state.palette, 0), size: useWebGL ? 4.5 : 8, opacity: 0.85 },
      hovertemplate: `<b>Obs #%{customdata}</b><br>${state.xLabel}: %{x:.4g}<br>${state.yLabel}: %{y:.4g}<extra></extra>`,
    } as Data)
  }
  if (flagged.length > 0) {
    data.push({
      type: traceType,
      mode: 'markers',
      name: 'Flagged residual',
      x: flagged.map((p) => p.x),
      y: flagged.map((p) => p.y),
      customdata: flagged.map((p) => p.index),
      marker: { color: ALERT_COLOR, size: useWebGL ? 6 : 10, symbol: 'diamond' },
      hovertemplate: `<b>Flagged #%{customdata}</b><br>${state.xLabel}: %{x:.4g}<br>${state.yLabel}: %{y:.4g}<extra></extra>`,
    } as Data)
  }

  const refs = buildReferenceShapesAndAnnotations(asArray(panel.referenceLines), xType, yType, state.fontSize)
  const height = 380
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: { title: { text: state.xLabel }, type: xType },
      yaxis: { title: { text: state.yLabel }, type: yType },
      shapes: refs.shapes,
      annotations: refs.annotations,
      showlegend: data.length > 1,
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: useWebGL,
  }
}

function buildControlChartSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawPoints = asArray(panel.points)
    .map(asObject)
    .map((pt, idx) => ({
      x: finite(pt.x) ?? idx + 1,
      y: finite(pt.y),
      flagged: pt.flagged === true,
    }))
    .filter((pt): pt is { x: number; y: number; flagged: boolean } => pt.y !== null)

  const { points, xType, yType } = filterPointsForScales(rawPoints, state.xScale, state.yScale, warnings)
  const useWebGL = points.length > WEBGL_POINT_THRESHOLD
  const traceType = scatterTraceType(points.length)
  const primaryColor = paletteColor(state.palette, 0)
  const flagged = points.filter((p) => p.flagged)

  const data: Data[] = [
    {
      type: traceType,
      mode: points.length > 250 ? 'lines' : 'lines+markers',
      name: 'Individuals',
      x: points.map((p) => p.x),
      y: points.map((p) => p.y),
      line: { color: primaryColor, width: 2 },
      marker: { color: primaryColor, size: 7 },
      hovertemplate: `<b>Obs %{x}</b><br>${state.yLabel}: %{y:.4g}<extra></extra>`,
    } as Data,
  ]

  if (flagged.length > 0) {
    data.push({
      type: scatterTraceType(flagged.length),
      mode: 'markers',
      name: 'Control violation',
      x: flagged.map((p) => p.x),
      y: flagged.map((p) => p.y),
      marker: { color: ALERT_COLOR, size: 10, symbol: 'diamond' },
      hovertemplate: `<b>Violation at Obs %{x}</b><br>${state.yLabel}: %{y:.4g}<extra></extra>`,
    } as Data)
  }

  const rawRefs = asArray(panel.referenceLines)
  const refs = buildReferenceShapesAndAnnotations(rawRefs, xType, yType, state.fontSize)
  const shapes: Partial<Shape>[] = [...refs.shapes]
  const refMap = new Map<string, number>()
  for (const raw of rawRefs) {
    const obj = asObject(raw)
    const val = finite(obj.value)
    if (val !== null && typeof obj.label === 'string') refMap.set(obj.label.toUpperCase(), val)
  }
  const ucl = refMap.get('UCL')
  const lcl = refMap.get('LCL')
  if (ucl !== undefined && lcl !== undefined && (yType !== 'log' || (ucl > 0 && lcl > 0))) {
    shapes.unshift({
      type: 'rect',
      xref: 'paper',
      yref: 'y',
      x0: 0,
      x1: 1,
      y0: lcl,
      y1: ucl,
      fillcolor: hexToRgba(primaryColor, 0.08),
      line: { width: 0 },
      layer: 'below',
    })
  }

  const height = 380
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: { title: { text: state.xLabel }, type: xType },
      yaxis: { title: { text: state.yLabel }, type: yType },
      shapes,
      annotations: refs.annotations,
      legend: { orientation: 'h', y: -0.22, x: 0 },
      margin: { l: 64, r: 28, t: state.subtitle.trim() ? 66 : 48, b: 82 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: useWebGL,
  }
}

function buildFactorSpaceSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawPoints = asArray(panel.points)
    .map(asObject)
    .map((pt, idx) => ({
      x: finite(pt.x),
      y: finite(pt.y),
      run: finite(pt.run) ?? idx + 1,
    }))
    .filter((pt): pt is { x: number; y: number; run: number } => pt.x !== null && pt.y !== null)

  const { points, xType, yType } = filterPointsForScales(rawPoints, state.xScale, state.yScale, warnings)
  const useWebGL = points.length > WEBGL_POINT_THRESHOLD
  const grouped = new Map<string, { x: number; y: number; runs: number[] }>()
  for (const pt of points) {
    const key = `${pt.x.toFixed(6)}:${pt.y.toFixed(6)}`
    const existing = grouped.get(key)
    if (existing) existing.runs.push(pt.run)
    else grouped.set(key, { x: pt.x, y: pt.y, runs: [pt.run] })
  }
  const uniquePoints = [...grouped.values()]
  const color = paletteColor(state.palette, 0)

  const data: Data[] = [
    {
      type: scatterTraceType(points.length),
      mode: 'markers',
      name: 'Design runs',
      x: uniquePoints.map((p) => p.x),
      y: uniquePoints.map((p) => p.y),
      customdata: uniquePoints.map((p) => [p.runs.length, p.runs.slice(0, 8).join(', ')]),
      marker: {
        color,
        size: uniquePoints.map((p) => Math.min(18, 8 + (p.runs.length - 1) * 3)),
        opacity: 0.88,
      },
      hovertemplate: `<b>Design point</b><br>${state.xLabel}: %{x:.4g}<br>${state.yLabel}: %{y:.4g}<br>Replicates: %{customdata[0]} (runs: %{customdata[1]})<extra></extra>`,
    } as Data,
  ]

  const height = 380
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: { title: { text: state.xLabel }, type: xType },
      yaxis: { title: { text: state.yLabel }, type: yType },
      showlegend: false,
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: useWebGL,
  }
}

function buildObservedFittedSpec(
  panel: VisualizationPanel,
  state: FigureInspectorState,
  warnings: string[],
): PlotlyPanelSpec {
  const rawPoints = asArray(panel.points)
    .map(asObject)
    .map((pt, idx) => ({
      x: finite(pt.observed) ?? finite(pt.x),
      y: finite(pt.fitted) ?? finite(pt.y),
      run: finite(pt.run) ?? idx + 1,
    }))
    .filter((pt): pt is { x: number; y: number; run: number } => pt.x !== null && pt.y !== null)

  const { points, xType, yType } = filterPointsForScales(rawPoints, state.xScale, state.yScale, warnings)
  const useWebGL = points.length > WEBGL_POINT_THRESHOLD
  const color = paletteColor(state.palette, 0)

  const data: Data[] = [
    {
      type: scatterTraceType(points.length),
      mode: 'markers',
      name: 'Runs',
      x: points.map((p) => p.x),
      y: points.map((p) => p.y),
      customdata: points.map((p) => [p.run, p.x - p.y]),
      marker: { color, size: useWebGL ? 4.5 : 8, opacity: 0.86 },
      hovertemplate: `<b>Run #%{customdata[0]}</b><br>${state.xLabel}: %{x:.4g}<br>${state.yLabel}: %{y:.4g}<br>Residual: %{customdata[1]:+.4g}<extra></extra>`,
    } as Data,
  ]

  if (points.length > 0) {
    const allCoords = points.flatMap((p) => [p.x, p.y])
    const lo = Math.min(...allCoords)
    const hi = Math.max(...allCoords)
    const span = hi === lo ? Math.max(Math.abs(lo) * 0.1, 1) : (hi - lo) * 0.05
    const dMin = xType === 'log' || yType === 'log' ? Math.max(lo * 0.9, 1e-9) : lo - span
    const dMax = xType === 'log' || yType === 'log' ? hi * 1.1 : hi + span
    data.push({
      type: 'scatter',
      mode: 'lines',
      name: 'Identity (y = x)',
      x: [dMin, dMax],
      y: [dMin, dMax],
      line: { color: MUTED_COLOR, width: 1.6, dash: 'dash' },
      hoverinfo: 'skip',
    } as Data)
  }

  const height = 380
  return {
    data,
    layout: buildBaseLayout(state, height, {
      xaxis: { title: { text: state.xLabel }, type: xType },
      yaxis: { title: { text: state.yLabel }, type: yType },
      legend: { orientation: 'h', y: -0.22, x: 0 },
      margin: { l: 64, r: 28, t: state.subtitle.trim() ? 66 : 48, b: 82 },
    }),
    config: buildBaseConfig(state),
    height,
    warnings,
    usesWebGL: useWebGL,
  }
}

export function panelToPlotly(
  panel: VisualizationPanel,
  inspectorPatch?: Partial<FigureInspectorState>,
  context?: FigureModelContext,
): PlotlyPanelSpec {
  const baseline = defaultInspectorState(panel, context)
  const state = mergeInspectorState(baseline, inspectorPatch)
  const warnings: string[] = []

  switch (panel.kind) {
    case 'distribution':
      return buildDistributionSpec(panel, state, context, warnings)
    case 'comparison':
      return buildComparisonSpec(panel, state, context, warnings)
    case 'paired-lines':
      return buildPairedLinesSpec(panel, state, context, warnings)
    case 'paired-delta':
      return buildPairedDeltaSpec(panel, state, warnings)
    case 'factorial-heatmap':
      return buildFactorialHeatmapSpec(panel, state, warnings)
    case 'interaction-plot':
      return buildInteractionPlotSpec(panel, state, warnings)
    case 'design-matrix':
      return buildDesignMatrixSpec(panel, state, warnings)
    case 'capability-strip':
      return buildCapabilityStripSpec(panel, state, warnings)
    case 'surface-map':
      return buildSurfaceMapSpec(panel, state, warnings)
    case 'coefficient-bars':
      return buildCoefficientBarsSpec(panel, state, warnings)
    case 'histogram-grid':
      return buildHistogramGridSpec(panel, state, warnings)
    case 'dual-histogram':
      return buildDualHistogramSpec(panel, state, warnings)
    case 'correlation-heatmap':
      return buildCorrelationHeatmapSpec(panel, state, warnings)
    case 'range-intervals':
      return buildRangeIntervalsSpec(panel, state, warnings)
    case 'bar-chart':
      return buildBarChartSpec(panel, state, warnings)
    case 'cluster-scatter':
      return buildClusterScatterSpec(panel, state, warnings)
    case 'scree-chart':
      return buildScreeChartSpec(panel, state, warnings)
    case 'block-sem':
      return buildBlockSemSpec(panel, state, warnings)
    case 'acf-bars':
      return buildAcfBarsSpec(panel, state, warnings)
    case 'roc-curve':
      return buildRocCurveSpec(panel, state, warnings)
    case 'pr-curve':
      return buildPrCurveSpec(panel, state, warnings)
    case 'pareto-scatter':
      return buildParetoScatterSpec(panel, state, warnings)
    case 'scatter-fit':
      return buildScatterFitSpec(panel, state, warnings)
    case 'residuals':
      return buildResidualsSpec(panel, state, warnings)
    case 'control-chart':
      return buildControlChartSpec(panel, state, warnings)
    case 'factor-space':
      return buildFactorSpaceSpec(panel, state, warnings)
    case 'observed-fitted':
      return buildObservedFittedSpec(panel, state, warnings)
    default:
      return {
        data: [],
        layout: buildBaseLayout(state, 320),
        config: buildBaseConfig(state),
        height: 320,
        warnings: [`No Plotly mapper registered for panel kind '${panel.kind}'.`],
        usesWebGL: false,
      }
  }
}
