import { useEffect, useMemo, useRef, useState } from 'react'
import type { VisualizationMetric, VisualizationModel, VisualizationPanel } from './analysisWorkbench.js'
import { FigureInspector } from './plotly/FigureInspector.js'
import { PlotlyChart, type PlotlyChartHandle } from './plotly/PlotlyChart.js'
import {
  defaultInspectorState,
  diffInspectorState,
  figurePanelKey,
  mergeInspectorState,
  parseMetricPValue,
  parseSubtitleAlpha,
  type FigureInspectorState,
  type FigureModelContext,
} from './plotly/figureInspector.js'
import { isGraphicalPanelKind, panelToPlotly } from './plotly/panelToPlotly.js'

type Point = { x: number; y: number; flagged?: boolean; run?: number; index?: number }
type ReferenceLine = { axis?: string; value: number; label: string }

const COLORS = ['var(--accent-primary)', 'var(--link)', 'var(--warning)', 'var(--error)', 'var(--accent-secondary)', 'var(--success)']
const WIDTH = 720
const HEIGHT = 320
const MARGIN = { left: 54, right: 22, top: 24, bottom: 42 }

function asObject(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : []
}

function numeric(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function labelNumber(value: number): string {
  const magnitude = Math.abs(value)
  if (magnitude !== 0 && (magnitude < 0.001 || magnitude > 9999)) return value.toExponential(2)
  return value.toLocaleString(undefined, { maximumFractionDigits: 3 })
}

function quantile(values: number[], probability: number): number | null {
  if (values.length === 0) return null
  const sorted = [...values].sort((left, right) => left - right)
  const position = (sorted.length - 1) * probability
  const lower = Math.floor(position)
  const upper = Math.ceil(position)
  return sorted[lower] + (sorted[upper] - sorted[lower]) * (position - lower)
}

function extent(values: number[], padding = 0.08): [number, number] {
  if (values.length === 0) return [0, 1]
  let minimum = Math.min(...values)
  let maximum = Math.max(...values)
  if (minimum === maximum) {
    const delta = Math.abs(minimum || 1) * 0.2
    minimum -= delta
    maximum += delta
  }
  const span = maximum - minimum
  return [minimum - span * padding, maximum + span * padding]
}

function scale(value: number, domain: [number, number], range: [number, number]): number {
  return range[0] + ((value - domain[0]) / (domain[1] - domain[0])) * (range[1] - range[0])
}

function ChartAxes({ xDomain, yDomain, xLabel, yLabel }: {
  xDomain: [number, number]
  yDomain: [number, number]
  xLabel?: string
  yLabel?: string
}) {
  const bottom = HEIGHT - MARGIN.bottom
  const ticks = [0, 0.25, 0.5, 0.75, 1]
  const x = (ratio: number) => MARGIN.left + ratio * (WIDTH - MARGIN.left - MARGIN.right)
  const y = (ratio: number) => bottom - ratio * (bottom - MARGIN.top)
  return (
    <g className="chart-axes">
      {ticks.map((ratio) => {
        const value = yDomain[0] + ratio * (yDomain[1] - yDomain[0])
        return <g className="axis-tick" key={`y-${ratio}`}><line x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={y(ratio)} y2={y(ratio)} /><text x={MARGIN.left - 10} y={y(ratio) + 4} textAnchor="end">{labelNumber(value)}</text></g>
      })}
      {ticks.map((ratio) => {
        const value = xDomain[0] + ratio * (xDomain[1] - xDomain[0])
        return <g className="axis-tick" key={`x-${ratio}`}><line x1={x(ratio)} x2={x(ratio)} y1={MARGIN.top} y2={bottom} /><text x={x(ratio)} y={bottom + 20} textAnchor="middle">{labelNumber(value)}</text></g>
      })}
      <line className="axis-baseline" x1={MARGIN.left} y1={bottom} x2={WIDTH - MARGIN.right} y2={bottom} />
      <line className="axis-baseline" x1={MARGIN.left} y1={MARGIN.top} x2={MARGIN.left} y2={bottom} />
      {xLabel ? <text className="axis-label" x={(MARGIN.left + WIDTH - MARGIN.right) / 2} y={HEIGHT - 7} textAnchor="middle">{xLabel}</text> : null}
      {yLabel ? <text className="axis-label" transform={`translate(14 ${(MARGIN.top + bottom) / 2}) rotate(-90)`} textAnchor="middle">{yLabel}</text> : null}
    </g>
  )
}

function XYChart({
  series,
  referenceLines = [],
  xLabel,
  yLabel,
  identity = false,
  xDomainOverride,
  yDomainOverride,
}: {
  series: Array<{ label: string; points: Point[]; line?: boolean; color?: string; preserveOrder?: boolean; showPoints?: boolean }>
  referenceLines?: ReferenceLine[]
  xLabel?: string
  yLabel?: string
  identity?: boolean
  xDomainOverride?: [number, number]
  yDomainOverride?: [number, number]
}) {
  const points = series.flatMap((item) => item.points)
  const xValues = points.map((point) => point.x)
  const yValues = points.map((point) => point.y)
  for (const reference of referenceLines) {
    if (reference.axis === 'x') xValues.push(reference.value)
    else yValues.push(reference.value)
  }
  if (identity && !xDomainOverride && !yDomainOverride) {
    const combined = [...xValues, ...yValues]
    xValues.push(...combined)
    yValues.push(...combined)
  }
  const xDomain = xDomainOverride ?? extent(xValues)
  const yDomain = yDomainOverride ?? extent(yValues)
  const x = (value: number) => scale(value, xDomain, [MARGIN.left, WIDTH - MARGIN.right])
  const y = (value: number) => scale(value, yDomain, [HEIGHT - MARGIN.bottom, MARGIN.top])
  return (
    <>
      <div className="chart-legend">
        {series.map((item, index) => (
          <span key={item.label}><i style={{ background: item.color ?? COLORS[index % COLORS.length] }} />{item.label}</span>
        ))}
      </div>
      <svg className="scientific-chart" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label={`${yLabel ?? 'Y'} by ${xLabel ?? 'X'}`}>
        <ChartAxes xDomain={xDomain} yDomain={yDomain} xLabel={xLabel} yLabel={yLabel} />
        {referenceLines.map((reference) => reference.axis === 'x' ? (
          <g className="reference-line" key={`${reference.label}-${reference.value}`}>
            <line x1={x(reference.value)} x2={x(reference.value)} y1={MARGIN.top} y2={HEIGHT - MARGIN.bottom} />
            <text x={x(reference.value) + 5} y={MARGIN.top + 12}>{reference.label}</text>
          </g>
        ) : (
          <g className="reference-line" key={`${reference.label}-${reference.value}`}>
            <line x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={y(reference.value)} y2={y(reference.value)} />
            <text x={WIDTH - MARGIN.right - 4} y={y(reference.value) - 6} textAnchor="end">{reference.label}</text>
          </g>
        ))}
        {identity ? <line className="identity-line" x1={x(xDomain[0])} y1={y(yDomain[0])} x2={x(xDomain[1])} y2={y(yDomain[1])} /> : null}
        {series.map((item, index) => {
          const color = item.color ?? COLORS[index % COLORS.length]
          const ordered = item.preserveOrder ? item.points : [...item.points].sort((left, right) => left.x - right.x)
          const showPoints = item.showPoints ?? (item.points.length <= 60 || !item.line)
          const radius = item.points.length > 80 ? 3 : 4.5
          return (
            <g key={item.label}>
              {item.line && ordered.length > 1 ? (
                <polyline className="chart-line" style={{ stroke: color }} points={ordered.map((point) => `${x(point.x)},${y(point.y)}`).join(' ')} />
              ) : null}
              {showPoints ? item.points.map((point, pointIndex) => (
                <circle
                  className={point.flagged ? 'chart-point flagged' : 'chart-point'}
                  style={{ fill: point.flagged ? 'var(--error)' : color }}
                  key={`${point.x}-${point.y}-${pointIndex}`}
                  cx={x(point.x)} cy={y(point.y)} r={point.flagged ? 6 : radius}
                ><title>{`${item.label}: (${labelNumber(point.x)}, ${labelNumber(point.y)})${point.flagged ? ' — flagged' : ''}`}</title></circle>
              )) : null}
            </g>
          )
        })}
      </svg>
    </>
  )
}

function DistributionPanel({ panel }: { panel: VisualizationPanel }) {
  const groups = asArray(panel.groups).map(asObject)
  const references = asArray(panel.referenceLines).map(asObject)
  const allValues = groups.flatMap((group) => {
    const vals = asArray(group.values).map(numeric).filter((value): value is number => value !== null)
    const meanVal = numeric(group.mean)
    return meanVal !== null ? [...vals, meanVal] : vals
  })
  references.forEach((reference) => {
    const value = numeric(reference.value)
    if (value !== null) allValues.push(value)
  })
  const xDomain = extent(allValues)
  const x = (value: number) => scale(value, xDomain, [MARGIN.left, WIDTH - MARGIN.right])
  const rowHeight = (HEIGHT - MARGIN.top - MARGIN.bottom) / Math.max(groups.length, 1)
  return (
    <svg className="scientific-chart" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label="Observed value distributions">
      <line className="axis-line" x1={MARGIN.left} y1={HEIGHT - MARGIN.bottom} x2={WIDTH - MARGIN.right} y2={HEIGHT - MARGIN.bottom} />
      <text x={MARGIN.left} y={HEIGHT - 18}>{labelNumber(xDomain[0])}</text>
      <text x={WIDTH - MARGIN.right} y={HEIGHT - 18} textAnchor="end">{labelNumber(xDomain[1])}</text>
      {references.map((reference) => {
        const value = numeric(reference.value)
        if (value === null) return null
        return <g className="reference-line" key={String(reference.label)}><line x1={x(value)} x2={x(value)} y1={MARGIN.top} y2={HEIGHT - MARGIN.bottom} /><text x={x(value) + 4} y={MARGIN.top + 11}>{String(reference.label)}</text></g>
      })}
      <text className="axis-label" x={(MARGIN.left + WIDTH - MARGIN.right) / 2} y={HEIGHT - 7} textAnchor="middle">{String(panel.xLabel ?? 'Observed measurement')}</text>
      {groups.map((group, groupIndex) => {
        const values = asArray(group.values).map(numeric).filter((value): value is number => value !== null)
        const center = MARGIN.top + rowHeight * (groupIndex + 0.5)
        const mean = numeric(group.mean)
        const minimum = values.length ? Math.min(...values) : null
        const maximum = values.length ? Math.max(...values) : null
        const q1 = quantile(values, 0.25)
        const median = quantile(values, 0.5)
        const q3 = quantile(values, 0.75)
        return <g key={String(group.label)}>
          <text className="group-label" x={MARGIN.left} y={center - 29}>{String(group.label)}</text>
          {minimum !== null && maximum !== null && q1 !== null && median !== null && q3 !== null ? <g className="distribution-box">
            <line x1={x(minimum)} x2={x(maximum)} y1={center} y2={center} />
            <line x1={x(minimum)} x2={x(minimum)} y1={center - 9} y2={center + 9} />
            <line x1={x(maximum)} x2={x(maximum)} y1={center - 9} y2={center + 9} />
            <rect x={x(q1)} y={center - 14} width={Math.max(x(q3) - x(q1), 2)} height="28" rx="4" />
            <line className="median" x1={x(median)} x2={x(median)} y1={center - 14} y2={center + 14} />
          </g> : null}
          {values.map((value, index) => <circle key={`${value}-${index}`} className="distribution-dot" style={{ fill: COLORS[groupIndex % COLORS.length] }} cx={x(value)} cy={center + ((index % 5) - 2) * 4} r="4"><title>{`${labelNumber(value)}; Q1 ${q1 === null ? '—' : labelNumber(q1)}; median ${median === null ? '—' : labelNumber(median)}; Q3 ${q3 === null ? '—' : labelNumber(q3)}`}</title></circle>)}
          {mean !== null ? <g className="mean-marker"><line x1={x(mean)} x2={x(mean)} y1={center - 19} y2={center + 19} /><text x={x(mean) + 5} y={center + 29}>mean {labelNumber(mean)}</text></g> : null}
        </g>
      })}
    </svg>
  )
}

function ComparisonPanel({ panel }: { panel: VisualizationPanel }) {
  const estimates = asArray(panel.bars).map(asObject).filter((item) => numeric(item.value) !== null)
  const values = estimates.map((item) => numeric(item.value) as number)
  const reference = numeric(panel.reference)
  if (reference !== null) values.push(reference)
  const domain = extent(values, 0.22)
  const x = (value: number) => scale(value, domain, [MARGIN.left, WIDTH - MARGIN.right])
  const centerY = HEIGHT / 2
  const difference = estimates.length >= 2 ? (numeric(estimates[1].value) as number) - (numeric(estimates[0].value) as number) : null
  return <svg className="scientific-chart" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label="Mean contrast on a shared measurement scale">
    <line className="distribution-track" x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={centerY} y2={centerY} />
    <text className="axis-tick" x={MARGIN.left} y={HEIGHT - 32}>{labelNumber(domain[0])}</text>
    <text className="axis-tick" x={WIDTH - MARGIN.right} y={HEIGHT - 32} textAnchor="end">{labelNumber(domain[1])}</text>
    <text className="axis-label" x={(MARGIN.left + WIDTH - MARGIN.right) / 2} y={HEIGHT - 10} textAnchor="middle">{String(panel.yLabel ?? 'Estimated mean on measurement scale')}</text>
    {reference !== null ? <g className="reference-line"><line x1={x(reference)} x2={x(reference)} y1={MARGIN.top} y2={HEIGHT - MARGIN.bottom} /><text x={x(reference)} y={MARGIN.top - 7} textAnchor="middle">Reference {labelNumber(reference)}</text></g> : null}
    {estimates.length >= 2 ? <g className="mean-contrast"><line x1={x(numeric(estimates[0].value) as number)} x2={x(numeric(estimates[1].value) as number)} y1={centerY} y2={centerY} /><path d={`M ${x(numeric(estimates[0].value) as number)} ${centerY - 7} v 14 M ${x(numeric(estimates[1].value) as number)} ${centerY - 7} v 14`} /><text x={(x(numeric(estimates[0].value) as number) + x(numeric(estimates[1].value) as number)) / 2} y={centerY - 22} textAnchor="middle">Δ = {difference === null ? '—' : labelNumber(difference)}</text></g> : null}
    {estimates.map((item, index) => {
      const value = numeric(item.value) as number
      const itemY = centerY + (index % 2 === 0 ? -1 : 1) * 35
      return <g className="estimate-point" key={String(item.label)}><line x1={x(value)} x2={x(value)} y1={centerY} y2={itemY} /><circle style={{ fill: COLORS[index % COLORS.length] }} cx={x(value)} cy={centerY} r="9" /><text x={x(value)} y={itemY + (index % 2 === 0 ? -4 : 13)} textAnchor="middle">{String(item.label)} {labelNumber(value)}</text></g>
    })}
    <text className="uncertainty-note" x={(MARGIN.left + WIDTH - MARGIN.right) / 2} y={HEIGHT - MARGIN.bottom + 18} textAnchor="middle">Point estimates only — confidence intervals are not returned by this API.</text>
  </svg>
}

function PairedPanel({ panel }: { panel: VisualizationPanel }) {
  const pairs = asArray(panel.pairs).map(asObject)
  const values = pairs.flatMap((pair) => [numeric(pair.before), numeric(pair.after)]).filter((value): value is number => value !== null)
  const domain = extent(values)
  const y = (value: number) => scale(value, domain, [HEIGHT - MARGIN.bottom, MARGIN.top])
  const beforeX = WIDTH * 0.32
  const afterX = WIDTH * 0.68
  return <svg className="scientific-chart" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label="Paired conditions">
    <text className="group-label" x={beforeX} y={18} textAnchor="middle">{String(panel.beforeLabel ?? 'Before')}</text><text className="group-label" x={afterX} y={18} textAnchor="middle">{String(panel.afterLabel ?? 'After')}</text>
    {pairs.map((pair, index) => {
      const before = numeric(pair.before); const after = numeric(pair.after)
      if (before === null || after === null) return null
      return <g key={index}><line className="pair-line" x1={beforeX} y1={y(before)} x2={afterX} y2={y(after)} /><circle className="chart-point" cx={beforeX} cy={y(before)} r="4.5" /><circle className="chart-point second" cx={afterX} cy={y(after)} r="4.5" /></g>
    })}
  </svg>
}

function MatrixPanel({ panel }: { panel: VisualizationPanel }) {
  const factorNames = asArray(panel.factorNames).map(String)
  const matrix = asArray(panel.matrix).map((row) => asArray(row).map(numeric))
  const all = matrix.flat().filter((value): value is number => value !== null)
  const domain = extent(all, 0)
  return <div className="matrix-wrap"><table className="design-table"><thead><tr><th>Run</th>{factorNames.map((name) => <th key={name}>{name}</th>)}</tr></thead><tbody>{matrix.map((row, rowIndex) => <tr key={rowIndex}><th>{rowIndex + 1}</th>{row.map((value, columnIndex) => {
    const normalized = value === null ? 0.5 : (value - domain[0]) / (domain[1] - domain[0])
    return <td key={columnIndex} style={{ background: `color-mix(in srgb, var(--accent-primary) ${15 + normalized * 55}%, var(--bg-secondary))` }}>{value === null ? '—' : labelNumber(value)}</td>
  })}</tr>)}</tbody></table></div>
}

function CapabilityPanel({ panel }: { panel: VisualizationPanel }) {
  const values = asArray(panel.values).map(numeric).filter((value): value is number => value !== null)
  const lower = numeric(panel.lower); const upper = numeric(panel.upper); const target = numeric(panel.target); const mean = numeric(panel.mean)
  const domain = extent([...values, lower, upper, target, mean].filter((value): value is number => value !== null), 0.15)
  const x = (value: number) => scale(value, domain, [MARGIN.left, WIDTH - MARGIN.right])
  return <svg className="scientific-chart capability-chart" viewBox={`0 0 ${WIDTH} 180`} role="img" aria-label="Process measurements within specification limits">
    {lower !== null && upper !== null ? <rect className="spec-window" x={x(lower)} y="55" width={x(upper) - x(lower)} height="50" rx="8" /> : null}
    <line className="axis-line" x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1="80" y2="80" />
    {values.map((value, index) => <circle key={index} className="distribution-dot" cx={x(value)} cy={80 + ((index % 5) - 2) * 7} r="5"><title>{labelNumber(value)}</title></circle>)}
    {[{ value: lower, label: 'LSL' }, { value: target, label: 'Target' }, { value: mean, label: 'Mean' }, { value: upper, label: 'USL' }].map((item) => item.value === null ? null : <g className={`strip-marker ${item.label.toLowerCase()}`} key={item.label}><line x1={x(item.value)} x2={x(item.value)} y1="35" y2="125" /><text x={x(item.value)} y="145" textAnchor="middle">{item.label}</text><text x={x(item.value)} y="162" textAnchor="middle">{labelNumber(item.value)}</text></g>)}
  </svg>
}

function SurfacePanel({ panel }: { panel: VisualizationPanel }) {
  const cells = asArray(panel.cells).map(asObject)
  const values = cells.map((cell) => numeric(cell.value)).filter((value): value is number => value !== null)
  const valueDomain = extent(values, 0)
  const xDomain = extent(cells.map((cell) => numeric(cell.x)).filter((value): value is number => value !== null), 0)
  const yDomain = extent(cells.map((cell) => numeric(cell.y)).filter((value): value is number => value !== null), 0)
  const x = (value: number) => scale(value, xDomain, [MARGIN.left, WIDTH - MARGIN.right])
  const y = (value: number) => scale(value, yDomain, [HEIGHT - MARGIN.bottom, MARGIN.top])
  const cellWidth = (WIDTH - MARGIN.left - MARGIN.right) / 20 + 1
  const cellHeight = (HEIGHT - MARGIN.top - MARGIN.bottom) / 20 + 1
  const observed = asArray(panel.observed).map(asObject)
  const stationary = asObject(panel.stationaryPoint)
  const stationaryX = numeric(stationary[String(panel.xFactor)])
  const stationaryY = numeric(stationary[String(panel.yFactor)])
  return <><div className="surface-scale"><span>{String(panel.responseLabel ?? 'Predicted response')}</span><strong>{labelNumber(valueDomain[0])}</strong><i /><strong>{labelNumber(valueDomain[1])}</strong></div><svg className="scientific-chart" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label="Predicted response surface map">
    <ChartAxes xDomain={xDomain} yDomain={yDomain} xLabel={String(panel.xLabel)} yLabel={String(panel.yLabel)} />
    {cells.map((cell, index) => {
      const cellX = numeric(cell.x); const cellY = numeric(cell.y); const value = numeric(cell.value)
      if (cellX === null || cellY === null || value === null) return null
      const ratio = (value - valueDomain[0]) / (valueDomain[1] - valueDomain[0])
      return <rect key={index} x={x(cellX) - cellWidth / 2} y={y(cellY) - cellHeight / 2} width={cellWidth} height={cellHeight} style={{ fill: `color-mix(in srgb, var(--link) ${Math.round(ratio * 100)}%, var(--accent-primary))` }}><title>{`${labelNumber(cellX)}, ${labelNumber(cellY)} → ${labelNumber(value)}`}</title></rect>
    })}
    {observed.map((point, index) => {
      const pointX = numeric(point.x); const pointY = numeric(point.y)
      return pointX === null || pointY === null ? null : <circle className="observed-surface-point" key={index} cx={x(pointX)} cy={y(pointY)} r="6"><title>{`Observed ${labelNumber(numeric(point.value) ?? 0)}`}</title></circle>
    })}
    {stationaryX !== null && stationaryY !== null && stationaryX >= xDomain[0] && stationaryX <= xDomain[1] && stationaryY >= yDomain[0] && stationaryY <= yDomain[1] ? <path className="stationary-point" d={`M ${x(stationaryX) - 7} ${y(stationaryY)} h 14 M ${x(stationaryX)} ${y(stationaryY) - 7} v 14`} /> : null}
  </svg></>
}

function CoefficientPanel({ panel }: { panel: VisualizationPanel }) {
  const bars = asArray(panel.bars).map(asObject)
  const values = bars.map((bar) => numeric(bar.value)).filter((value): value is number => value !== null)
  const domain = extent([...values, 0], 0.1)
  const x = (value: number) => scale(value, domain, [170, WIDTH - MARGIN.right])
  const rowHeight = Math.max(34, Math.min(55, 250 / Math.max(bars.length, 1)))
  const chartHeight = Math.max(220, rowHeight * bars.length + 40)
  return <svg className="scientific-chart" viewBox={`0 0 ${WIDTH} ${chartHeight}`} role="img" aria-label="Model coefficient estimates">
    <line className="identity-line" x1={x(0)} x2={x(0)} y1="15" y2={chartHeight - 20} />
    {bars.map((bar, index) => {
      const value = numeric(bar.value)
      if (value === null) return null
      const y = 20 + index * rowHeight
      const start = Math.min(x(0), x(value)); const width = Math.abs(x(value) - x(0))
      return <g key={String(bar.label)}><text className="coefficient-label" x="160" y={y + 16} textAnchor="end">{String(bar.label)}</text><rect className={bar.significant === true ? 'coefficient-bar significant' : 'coefficient-bar'} x={start} y={y} width={Math.max(width, 2)} height="22" rx="4" /><text x={value >= 0 ? x(value) + 6 : x(value) - 6} y={y + 16} textAnchor={value >= 0 ? 'start' : 'end'}>{labelNumber(value)}</text></g>
    })}
  </svg>
}

function HistogramGridPanel({ panel }: { panel: VisualizationPanel }) {
  const histograms = asArray(panel.histograms).map(asObject)
  const w = 360
  const h = 190
  const m = { left: 42, right: 16, top: 20, bottom: 32 }
  return (
    <div className="histogram-grid">
      {histograms.map((hist, histIdx) => {
        const edges = asArray(hist.edges).map(numeric).filter((v): v is number => v !== null)
        const counts = asArray(hist.counts).map(numeric).filter((v): v is number => v !== null)
        if (edges.length < 2 || counts.length === 0) return null
        const xDomain: [number, number] = [edges[0], edges[edges.length - 1] === edges[0] ? edges[0] + 1 : edges[edges.length - 1]]
        const maxCount = Math.max(...counts, 1)
        const yDomain: [number, number] = [0, maxCount * 1.12]
        const x = (v: number) => scale(v, xDomain, [m.left, w - m.right])
        const y = (v: number) => scale(v, yDomain, [h - m.bottom, m.top])
        const mean = numeric(hist.mean)
        const median = numeric(hist.median)
        const fill = COLORS[histIdx % COLORS.length]
        return (
          <div className="histogram-cell" key={String(hist.label ?? histIdx)}>
            <div className="histogram-cell-title">
              <strong>{String(hist.label)}</strong>
              <span>{mean !== null ? `mean ${labelNumber(mean)}` : ''}{median !== null ? ` · med ${labelNumber(median)}` : ''}</span>
            </div>
            <svg className="scientific-chart histogram-svg" viewBox={`0 0 ${w} ${h}`} role="img" aria-label={`Histogram for ${String(hist.label)}`}>
              <line className="axis-line" x1={m.left} x2={w - m.right} y1={h - m.bottom} y2={h - m.bottom} />
              <line className="axis-line" x1={m.left} x2={m.left} y1={m.top} y2={h - m.bottom} />
              <text x={m.left} y={h - 10}>{labelNumber(xDomain[0])}</text>
              <text x={w - m.right} y={h - 10} textAnchor="end">{labelNumber(xDomain[1])}</text>
              <text x={m.left - 6} y={m.top + 8} textAnchor="end">{labelNumber(maxCount)}</text>
              <text x={m.left - 6} y={h - m.bottom} textAnchor="end">0</text>
              {counts.map((count, binIdx) => {
                const leftEdge = edges[binIdx]
                const rightEdge = edges[binIdx + 1]
                if (leftEdge === undefined || rightEdge === undefined) return null
                const x1 = x(leftEdge)
                const x2 = x(rightEdge)
                const barHeight = Math.max(0, (h - m.bottom) - y(count))
                return (
                  <rect
                    key={binIdx}
                    className="hist-bar"
                    x={x1 + 0.75}
                    y={y(count)}
                    width={Math.max(1, x2 - x1 - 1.5)}
                    height={barHeight}
                    rx="2"
                    style={{ fill }}
                  >
                    <title>{`[${labelNumber(leftEdge)}, ${labelNumber(rightEdge)}): ${labelNumber(count)}`}</title>
                  </rect>
                )
              })}
              {mean !== null && mean >= xDomain[0] && mean <= xDomain[1] ? (
                <g className="reference-line">
                  <line x1={x(mean)} x2={x(mean)} y1={m.top} y2={h - m.bottom} />
                </g>
              ) : null}
            </svg>
          </div>
        )
      })}
    </div>
  )
}

function DualHistogramPanel({ panel }: { panel: VisualizationPanel }) {
  const edges = asArray(panel.edges).map(numeric).filter((v): v is number => v !== null)
  const countsA = asArray(panel.countsA).map(numeric).filter((v): v is number => v !== null)
  const countsB = asArray(panel.countsB).map(numeric).filter((v): v is number => v !== null)
  if (edges.length < 2 || countsA.length === 0 || countsB.length === 0) {
    return <p className="empty-result">Histogram bins are unavailable for this run.</p>
  }
  const xDomain: [number, number] = [edges[0], edges[edges.length - 1] === edges[0] ? edges[0] + 1 : edges[edges.length - 1]]
  const maxCount = Math.max(...countsA, ...countsB, 1)
  const yDomain: [number, number] = [0, maxCount * 1.12]
  const x = (v: number) => scale(v, xDomain, [MARGIN.left, WIDTH - MARGIN.right])
  const y = (v: number) => scale(v, yDomain, [HEIGHT - MARGIN.bottom, MARGIN.top])
  const labelA = String(panel.labelA ?? 'Sample A')
  const labelB = String(panel.labelB ?? 'Sample B')
  return (
    <>
      <div className="chart-legend">
        <span><i style={{ background: 'var(--accent-primary)' }} />{labelA}</span>
        <span><i style={{ background: 'var(--accent-secondary)' }} />{labelB}</span>
      </div>
      <svg className="scientific-chart" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label={`${labelA} vs ${labelB} overlaid histogram`}>
        <ChartAxes xDomain={xDomain} yDomain={yDomain} xLabel={String(panel.xLabel ?? 'Value')} yLabel={String(panel.yLabel ?? 'Count')} />
        {countsA.map((countA, index) => {
          const leftEdge = edges[index]
          const rightEdge = edges[index + 1]
          if (leftEdge === undefined || rightEdge === undefined) return null
          const x1 = x(leftEdge)
          const x2 = x(rightEdge)
          const bw = Math.max(2, x2 - x1 - 2)
          const countB = countsB[index] ?? 0
          return (
            <g key={index}>
              <rect
                className="dual-hist-a"
                x={x1 + 1}
                y={y(countA)}
                width={bw}
                height={Math.max(0, (HEIGHT - MARGIN.bottom) - y(countA))}
                rx="2"
              >
                <title>{`${labelA} [${labelNumber(leftEdge)}, ${labelNumber(rightEdge)}): ${labelNumber(countA)}`}</title>
              </rect>
              <rect
                className="dual-hist-b"
                x={x1 + 1}
                y={y(countB)}
                width={bw}
                height={Math.max(0, (HEIGHT - MARGIN.bottom) - y(countB))}
                rx="2"
              >
                <title>{`${labelB} [${labelNumber(leftEdge)}, ${labelNumber(rightEdge)}): ${labelNumber(countB)}`}</title>
              </rect>
            </g>
          )
        })}
      </svg>
    </>
  )
}

function CorrelationHeatmapPanel({ panel }: { panel: VisualizationPanel }) {
  const keys = asArray(panel.keys).map(String)
  const matrix = asArray(panel.matrix).map((row) => asArray(row).map(numeric))
  const pMatrix = asArray(panel.pMatrix).map((row) => asArray(row).map(numeric))
  const alpha = numeric(panel.alpha) ?? 0.05
  return (
    <>
      <div className="heatmap-legend">
        <span>Negative (-1)</span>
        <i />
        <span>Positive (+1)</span>
        <small>* p &lt; {labelNumber(alpha)} · ** p &lt; 0.01 · *** p &lt; 0.001</small>
      </div>
      <div className="matrix-wrap">
        <table className="design-table heatmap-table">
          <thead>
            <tr>
              <th scope="col">Variable</th>
              {keys.map((name) => <th key={name} scope="col">{name}</th>)}
            </tr>
          </thead>
          <tbody>
            {keys.map((rowName, rowIdx) => (
              <tr key={rowName}>
                <th scope="row">{rowName}</th>
                {keys.map((colName, colIdx) => {
                  const value = matrix[rowIdx]?.[colIdx] ?? null
                  const pVal = pMatrix[rowIdx]?.[colIdx] ?? null
                  const isDiag = rowIdx === colIdx
                  const mag = value === null ? 0 : Math.min(1, Math.abs(value))
                  const pct = Math.round(mag * 62)
                  const background = isDiag
                    ? 'color-mix(in srgb, var(--border-secondary) 32%, var(--bg-secondary))'
                    : value === null
                      ? 'var(--bg-secondary)'
                      : value >= 0
                        ? `color-mix(in srgb, var(--accent-primary) ${pct}%, var(--bg-secondary))`
                        : `color-mix(in srgb, var(--error) ${pct}%, var(--bg-secondary))`
                  const stars = !isDiag && pVal !== null
                    ? (pVal < 0.001 ? '***' : pVal < 0.01 ? '**' : pVal < alpha ? '*' : '')
                    : ''
                  return (
                    <td
                      key={colName}
                      style={{ background }}
                      title={`${rowName} vs ${colName}: r = ${value === null ? '—' : labelNumber(value)}${pVal !== null && !isDiag ? `, adj p = ${labelNumber(pVal)}` : ''}`}
                    >
                      <strong>{value === null ? '—' : value.toFixed(2)}</strong>
                      {stars ? <span className="sig-stars">{stars}</span> : null}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

function RangeIntervalsPanel({ panel }: { panel: VisualizationPanel }) {
  const items = asArray(panel.items).map(asObject)
  const reference = numeric(panel.reference)
  const values: number[] = []
  if (reference !== null) values.push(reference)
  for (const item of items) {
    const est = numeric(item.estimate)
    const low = numeric(item.low)
    const high = numeric(item.high)
    if (est !== null) values.push(est)
    if (low !== null) values.push(low)
    if (high !== null) values.push(high)
  }
  const domain = extent(values, 0.14)
  const leftPad = 178
  const rightPad = 92
  const x = (value: number) => scale(value, domain, [leftPad, WIDTH - rightPad])
  const rowHeight = Math.max(36, Math.min(54, 240 / Math.max(items.length, 1)))
  const chartHeight = Math.max(180, rowHeight * items.length + 64)
  const bottom = chartHeight - 36
  return (
    <svg className="scientific-chart" viewBox={`0 0 ${WIDTH} ${chartHeight}`} role="img" aria-label={String(panel.title ?? 'Interval estimates')}>
      <line className="axis-line" x1={leftPad} x2={WIDTH - rightPad} y1={bottom} y2={bottom} />
      <text x={leftPad} y={bottom + 18}>{labelNumber(domain[0])}</text>
      <text x={WIDTH - rightPad} y={bottom + 18} textAnchor="end">{labelNumber(domain[1])}</text>
      {panel.xLabel ? <text className="axis-label" x={(leftPad + WIDTH - rightPad) / 2} y={chartHeight - 4} textAnchor="middle">{String(panel.xLabel)}</text> : null}
      {reference !== null ? (
        <g className="reference-line">
          <line x1={x(reference)} x2={x(reference)} y1={14} y2={bottom} />
          <text x={x(reference) + 5} y={24}>{String(panel.referenceLabel ?? `Ref ${labelNumber(reference)}`)}</text>
        </g>
      ) : null}
      {items.map((item, index) => {
        const est = numeric(item.estimate)
        if (est === null) return null
        const low = numeric(item.low)
        const high = numeric(item.high)
        const centerY = 30 + index * rowHeight
        const accent = item.significant === true ? 'var(--accent-primary)' : 'var(--link)'
        return (
          <g key={`${String(item.label)}-${index}`}>
            <text className="coefficient-label" x={leftPad - 10} y={centerY + 4} textAnchor="end">{String(item.label)}</text>
            {low !== null && high !== null ? (
              <g className="range-interval">
                <line x1={x(low)} x2={x(high)} y1={centerY} y2={centerY} style={{ stroke: accent }} />
                <line x1={x(low)} x2={x(low)} y1={centerY - 7} y2={centerY + 7} style={{ stroke: accent }} />
                <line x1={x(high)} x2={x(high)} y1={centerY - 7} y2={centerY + 7} style={{ stroke: accent }} />
              </g>
            ) : null}
            <circle className="chart-point" cx={x(est)} cy={centerY} r={5.5} style={{ fill: accent }}>
              <title>{`${String(item.label)}: ${labelNumber(est)}${low !== null && high !== null ? ` [${labelNumber(low)}, ${labelNumber(high)}]` : ''}`}</title>
            </circle>
            <text x={WIDTH - rightPad + 8} y={centerY + 4}>
              {item.badge ? `${labelNumber(est)} (${String(item.badge)})` : labelNumber(est)}
            </text>
          </g>
        )
      })}
    </svg>
  )
}

function BarChartPanel({ panel }: { panel: VisualizationPanel }) {
  const bars = asArray(panel.bars).map(asObject)
  const values = bars.map((bar) => numeric(bar.value)).filter((v): v is number => v !== null)
  const maxVal = Math.max(...values, 1)
  const minVal = Math.min(...values, 0)
  const yDomain: [number, number] = [minVal < 0 ? minVal * 1.15 : 0, maxVal * 1.18]
  const bottom = HEIGHT - MARGIN.bottom
  const y = (value: number) => scale(value, yDomain, [bottom, MARGIN.top])
  const plotWidth = WIDTH - MARGIN.left - MARGIN.right
  const slotWidth = plotWidth / Math.max(bars.length, 1)
  const barWidth = Math.min(110, Math.max(28, slotWidth * 0.48))
  return (
    <svg className="scientific-chart" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label={String(panel.title ?? 'Bar chart')}>
      <line className="axis-line" x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={y(0)} y2={y(0)} />
      <line className="axis-line" x1={MARGIN.left} x2={MARGIN.left} y1={MARGIN.top} y2={bottom} />
      <text x={MARGIN.left - 8} y={MARGIN.top + 6} textAnchor="end">{labelNumber(yDomain[1])}</text>
      <text x={MARGIN.left - 8} y={y(0) + 4} textAnchor="end">0</text>
      {panel.yLabel ? <text className="axis-label" transform={`translate(14 ${(MARGIN.top + bottom) / 2}) rotate(-90)`} textAnchor="middle">{String(panel.yLabel)}</text> : null}
      {bars.map((bar, index) => {
        const value = numeric(bar.value)
        if (value === null) return null
        const cx = MARGIN.left + slotWidth * (index + 0.5)
        const topY = Math.min(y(value), y(0))
        const barH = Math.max(2, Math.abs(y(value) - y(0)))
        const color = bar.tone === 'accent'
          ? 'var(--accent-primary)'
          : bar.tone === 'secondary'
            ? 'var(--accent-secondary)'
            : COLORS[index % COLORS.length]
        return (
          <g key={`${String(bar.label)}-${index}`}>
            <rect x={cx - barWidth / 2} y={topY} width={barWidth} height={barH} rx="5" style={{ fill: color, opacity: 0.88 }}>
              <title>{`${String(bar.label)}: ${labelNumber(value)}`}</title>
            </rect>
            <text className="group-label" x={cx} y={topY - 8} textAnchor="middle">{labelNumber(value)}</text>
            <text x={cx} y={bottom + 18} textAnchor="middle">{String(bar.label)}</text>
            {bar.detail ? <text x={cx} y={bottom + 33} textAnchor="middle">{String(bar.detail)}</text> : null}
          </g>
        )
      })}
    </svg>
  )
}

function ClusterScatterPanel({ panel }: { panel: VisualizationPanel }) {
  const rawPoints = asArray(panel.points).map(asObject)
  const points = rawPoints
    .map((pt) => ({
      x: numeric(pt.x),
      y: numeric(pt.y),
      group: String(pt.group ?? 'Samples'),
      isMedoid: pt.isMedoid === true,
      label: String(pt.label ?? ''),
    }))
    .filter((pt): pt is { x: number; y: number; group: string; isMedoid: boolean; label: string } => pt.x !== null && pt.y !== null)
  if (points.length === 0) return <p className="empty-result">No coordinates available to plot.</p>
  const groups = [...new Set(points.map((pt) => pt.group))]
  const groupColor = (group: string, index: number) => group === 'Noise' ? 'var(--text-muted)' : COLORS[index % COLORS.length]
  const colorMap = new Map(groups.map((group, idx) => [group, groupColor(group, idx)]))
  const xDomain = extent(points.map((pt) => pt.x))
  const yDomain = extent(points.map((pt) => pt.y))
  const x = (value: number) => scale(value, xDomain, [MARGIN.left, WIDTH - MARGIN.right])
  const y = (value: number) => scale(value, yDomain, [HEIGHT - MARGIN.bottom, MARGIN.top])
  const hasMedoids = points.some((pt) => pt.isMedoid)
  const pointR = points.length > 250 ? 3 : 4.5
  return (
    <>
      <div className="chart-legend">
        {groups.map((group) => (
          <span key={group}><i style={{ background: colorMap.get(group) }} />{group}</span>
        ))}
        {hasMedoids ? <span><i className="legend-medoid" />Medoid</span> : null}
      </div>
      <svg className="scientific-chart" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label={String(panel.title ?? 'Scatter plot')}>
        <ChartAxes xDomain={xDomain} yDomain={yDomain} xLabel={String(panel.xLabel ?? 'Axis 1')} yLabel={String(panel.yLabel ?? 'Axis 2')} />
        {points.map((pt, idx) => {
          const fill = colorMap.get(pt.group) ?? 'var(--accent-primary)'
          return (
            <g key={idx}>
              {pt.isMedoid ? (
                <circle className="medoid-ring" cx={x(pt.x)} cy={y(pt.y)} r={9} style={{ stroke: fill }} />
              ) : null}
              <circle
                className="chart-point"
                cx={x(pt.x)}
                cy={y(pt.y)}
                r={pt.isMedoid ? 6 : pointR}
                style={{ fill }}
              >
                <title>{`${pt.label || pt.group} (${pt.group}${pt.isMedoid ? ', medoid' : ''}): (${labelNumber(pt.x)}, ${labelNumber(pt.y)})`}</title>
              </circle>
            </g>
          )
        })}
      </svg>
    </>
  )
}

function ScreeChartPanel({ panel }: { panel: VisualizationPanel }) {
  const components = asArray(panel.components).map(asObject)
  if (components.length === 0) return <p className="empty-result">No variance components reported.</p>
  const bottom = HEIGHT - MARGIN.bottom
  const yDomain: [number, number] = [0, 1]
  const y = (value: number) => scale(value, yDomain, [bottom, MARGIN.top])
  const plotWidth = WIDTH - MARGIN.left - MARGIN.right
  const slotWidth = plotWidth / components.length
  const barWidth = Math.min(64, Math.max(14, slotWidth * 0.5))
  const cumPoints = components
    .map((comp, index) => {
      const cum = numeric(comp.cumulative)
      return cum === null ? null : `${MARGIN.left + slotWidth * (index + 0.5)},${y(cum)}`
    })
    .filter((pt): pt is string => pt !== null)
  return (
    <>
      <div className="chart-legend">
        <span><i style={{ background: 'var(--accent-primary)' }} />Explained variance</span>
        <span><i style={{ background: 'var(--accent-secondary)' }} />Cumulative variance</span>
      </div>
      <svg className="scientific-chart" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label="PCA variance explained scree plot">
        {[0, 0.25, 0.5, 0.75, 1].map((tick) => (
          <g className="axis-tick" key={tick}>
            <line x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={y(tick)} y2={y(tick)} />
            <text x={MARGIN.left - 8} y={y(tick) + 4} textAnchor="end">{Math.round(tick * 100)}%</text>
          </g>
        ))}
        <line className="axis-line" x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={bottom} y2={bottom} />
        <line className="axis-line" x1={MARGIN.left} x2={MARGIN.left} y1={MARGIN.top} y2={bottom} />
        <text className="axis-label" x={(MARGIN.left + WIDTH - MARGIN.right) / 2} y={HEIGHT - 7} textAnchor="middle">Principal component</text>
        <text className="axis-label" transform={`translate(14 ${(MARGIN.top + bottom) / 2}) rotate(-90)`} textAnchor="middle">Variance ratio</text>
        {components.map((comp, index) => {
          const ratio = numeric(comp.ratio) ?? 0
          const cx = MARGIN.left + slotWidth * (index + 0.5)
          const topY = y(ratio)
          return (
            <g key={String(comp.label ?? index)}>
              <rect className="scree-bar" x={cx - barWidth / 2} y={topY} width={barWidth} height={Math.max(1, bottom - topY)} rx="3">
                <title>{`${String(comp.label)}: ${(ratio * 100).toFixed(1)}%`}</title>
              </rect>
              <text x={cx} y={bottom + 18} textAnchor="middle">{String(comp.label)}</text>
            </g>
          )
        })}
        {cumPoints.length > 1 ? <polyline className="chart-line" style={{ stroke: 'var(--accent-secondary)' }} points={cumPoints.join(' ')} /> : null}
        {components.map((comp, index) => {
          const cum = numeric(comp.cumulative)
          if (cum === null) return null
          const cx = MARGIN.left + slotWidth * (index + 0.5)
          return (
            <circle key={`cum-${index}`} className="chart-point" cx={cx} cy={y(cum)} r={4.5} style={{ fill: 'var(--accent-secondary)' }}>
              <title>{`Cumulative ${String(comp.label)}: ${(cum * 100).toFixed(1)}%`}</title>
            </circle>
          )
        })}
      </svg>
    </>
  )
}

function BlockSemPanel({ panel }: { panel: VisualizationPanel }) {
  const points = asArray(panel.points)
    .map(asObject)
    .map((pt) => ({
      x: numeric(pt.x),
      y: numeric(pt.y),
      err: numeric(pt.err) ?? 0,
      nBlocks: numeric(pt.nBlocks) ?? 0,
    }))
    .filter((pt): pt is { x: number; y: number; err: number; nBlocks: number } => pt.x !== null && pt.y !== null)
  if (points.length === 0) return <p className="empty-result">No block-SEM curve points available.</p>
  const naiveSem = numeric(panel.naiveSem)
  const xValues = points.map((pt) => pt.x)
  const yValues = points.flatMap((pt) => [pt.y - pt.err, pt.y + pt.err])
  if (naiveSem !== null) yValues.push(naiveSem)
  const xDomain = extent(xValues, 0.1)
  const yDomain = extent(yValues, 0.12)
  const x = (value: number) => scale(value, xDomain, [MARGIN.left, WIDTH - MARGIN.right])
  const y = (value: number) => scale(value, yDomain, [HEIGHT - MARGIN.bottom, MARGIN.top])
  const ordered = [...points].sort((a, b) => a.x - b.x)
  return (
    <>
      <div className="chart-legend">
        <span><i style={{ background: 'var(--accent-primary)' }} />Block SEM (±error)</span>
        {naiveSem !== null ? <span><i style={{ background: 'var(--warning)' }} />Naive SEM ({labelNumber(naiveSem)})</span> : null}
      </div>
      <svg className="scientific-chart" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label="Flyvbjerg-Petersen block SEM curve">
        <ChartAxes xDomain={xDomain} yDomain={yDomain} xLabel={String(panel.xLabel ?? 'Block size')} yLabel={String(panel.yLabel ?? 'Block SEM')} />
        {naiveSem !== null ? (
          <g className="reference-line">
            <line x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={y(naiveSem)} y2={y(naiveSem)} />
            <text x={WIDTH - MARGIN.right - 4} y={y(naiveSem) - 6} textAnchor="end">Naive SEM</text>
          </g>
        ) : null}
        {ordered.length > 1 ? (
          <polyline className="chart-line" style={{ stroke: 'var(--accent-primary)' }} points={ordered.map((pt) => `${x(pt.x)},${y(pt.y)}`).join(' ')} />
        ) : null}
        {ordered.map((pt, idx) => (
          <g key={idx}>
            {pt.err > 0 ? (
              <g className="error-bar">
                <line x1={x(pt.x)} x2={x(pt.x)} y1={y(pt.y - pt.err)} y2={y(pt.y + pt.err)} />
                <line x1={x(pt.x) - 4} x2={x(pt.x) + 4} y1={y(pt.y - pt.err)} y2={y(pt.y - pt.err)} />
                <line x1={x(pt.x) - 4} x2={x(pt.x) + 4} y1={y(pt.y + pt.err)} y2={y(pt.y + pt.err)} />
              </g>
            ) : null}
            <circle className="chart-point" cx={x(pt.x)} cy={y(pt.y)} r={4.5} style={{ fill: 'var(--accent-primary)' }}>
              <title>{`Block size ${labelNumber(pt.x)} (${pt.nBlocks} blocks): SEM ${labelNumber(pt.y)} ± ${labelNumber(pt.err)}`}</title>
            </circle>
          </g>
        ))}
      </svg>
    </>
  )
}

function AcfBarsPanel({ panel }: { panel: VisualizationPanel }) {
  const lags = asArray(panel.lags)
    .map(asObject)
    .map((item) => ({ lag: numeric(item.lag), value: numeric(item.value) }))
    .filter((item): item is { lag: number; value: number } => item.lag !== null && item.value !== null)
  if (lags.length === 0) return <p className="empty-result">No autocorrelation lags available.</p>
  const bound = numeric(panel.bound)
  const yDomain: [number, number] = [-1.05, 1.05]
  const bottom = HEIGHT - MARGIN.bottom
  const y = (value: number) => scale(value, yDomain, [bottom, MARGIN.top])
  const plotWidth = WIDTH - MARGIN.left - MARGIN.right
  const slotWidth = plotWidth / lags.length
  const barWidth = Math.min(28, Math.max(3, slotWidth * 0.65))
  const step = Math.max(1, Math.ceil(lags.length / 10))
  return (
    <>
      <div className="chart-legend">
        <span><i style={{ background: 'var(--accent-primary)' }} />Positive ACF</span>
        <span><i style={{ background: 'var(--accent-secondary)' }} />Negative ACF</span>
        {bound !== null ? <span><i style={{ background: 'var(--warning)' }} />±1.96/√n ({labelNumber(bound)})</span> : null}
      </div>
      <svg className="scientific-chart" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label="Autocorrelation function by lag">
        {[-1, -0.5, 0, 0.5, 1].map((tick) => (
          <g className="axis-tick" key={tick}>
            <line x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={y(tick)} y2={y(tick)} />
            <text x={MARGIN.left - 8} y={y(tick) + 4} textAnchor="end">{tick.toFixed(1)}</text>
          </g>
        ))}
        <line className="axis-line" x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={y(0)} y2={y(0)} />
        <line className="axis-line" x1={MARGIN.left} x2={MARGIN.left} y1={MARGIN.top} y2={bottom} />
        <text className="axis-label" x={(MARGIN.left + WIDTH - MARGIN.right) / 2} y={HEIGHT - 7} textAnchor="middle">{String(panel.xLabel ?? 'Lag')}</text>
        <text className="axis-label" transform={`translate(14 ${(MARGIN.top + bottom) / 2}) rotate(-90)`} textAnchor="middle">{String(panel.yLabel ?? 'Autocorrelation')}</text>
        {bound !== null && bound <= 1 ? (
          <g className="reference-line">
            <line x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={y(bound)} y2={y(bound)} />
            <line x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={y(-bound)} y2={y(-bound)} />
          </g>
        ) : null}
        {lags.map((item, idx) => {
          const cx = MARGIN.left + slotWidth * (idx + 0.5)
          const topY = Math.min(y(item.value), y(0))
          const barH = Math.max(1.5, Math.abs(y(item.value) - y(0)))
          return (
            <g key={item.lag}>
              <rect
                x={cx - barWidth / 2}
                y={topY}
                width={barWidth}
                height={barH}
                rx="2"
                style={{ fill: item.value >= 0 ? 'var(--accent-primary)' : 'var(--accent-secondary)' }}
              >
                <title>{`Lag ${item.lag}: ${labelNumber(item.value)}`}</title>
              </rect>
              {idx % step === 0 ? <text x={cx} y={bottom + 18} textAnchor="middle">{item.lag}</text> : null}
            </g>
          )
        })}
      </svg>
    </>
  )
}

function DataTablePanel({ panel }: { panel: VisualizationPanel }) {
  const columns = asArray(panel.columns).map(String)
  const rows = asArray(panel.rows).map((row) => asArray(row))
  return (
    <div className="matrix-wrap">
      <table className="data-table">
        <thead>
          <tr>{columns.map((column) => <th key={column} scope="col">{column}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row, rowIndex) => (
            <tr key={rowIndex}>
              {row.map((cell, cellIndex) => (
                <td key={cellIndex}>
                  {typeof cell === 'number' && Number.isFinite(cell)
                    ? labelNumber(cell)
                    : cell === null || cell === undefined
                      ? '—'
                      : String(cell)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function FactorialHeatmapPanel({ panel }: { panel: VisualizationPanel }) {
  const rawCells = asArray(panel.cells).map(asObject)
  const cells = rawCells
    .map((cell) => ({
      factorA: typeof cell.factorA === 'string' ? cell.factorA : String(cell.factor_a_level ?? ''),
      factorB: typeof cell.factorB === 'string' ? cell.factorB : String(cell.factor_b_level ?? ''),
      n: numeric(cell.n) ?? 0,
      mean: numeric(cell.mean),
      std: numeric(cell.std),
    }))
    .filter((cell): cell is { factorA: string; factorB: string; n: number; mean: number; std: number | null } =>
      cell.factorA.length > 0 && cell.factorB.length > 0 && cell.mean !== null)
  const factorALevels = asArray(panel.factorALevels).length > 0
    ? asArray(panel.factorALevels).map(String)
    : [...new Set(cells.map((c) => c.factorA))]
  const factorBLevels = asArray(panel.factorBLevels).length > 0
    ? asArray(panel.factorBLevels).map(String)
    : [...new Set(cells.map((c) => c.factorB))]
  if (cells.length === 0) return <p className="empty-result">No factorial cell summaries available.</p>
  const lookup = new Map(cells.map((c) => [`${c.factorA}\0${c.factorB}`, c]))
  const domain = extent(cells.map((c) => c.mean), 0)
  return (
    <div className="matrix-wrap">
      <table className="design-table heatmap-table">
        <thead>
          <tr>
            <th scope="col">{String(panel.yLabel ?? 'Factor A')} \ {String(panel.xLabel ?? 'Factor B')}</th>
            {factorBLevels.map((bLevel) => <th key={bLevel} scope="col">{bLevel}</th>)}
          </tr>
        </thead>
        <tbody>
          {factorALevels.map((aLevel) => (
            <tr key={aLevel}>
              <th scope="row">{aLevel}</th>
              {factorBLevels.map((bLevel) => {
                const cell = lookup.get(`${aLevel}\0${bLevel}`)
                if (!cell) return <td key={bLevel}>—</td>
                const ratio = domain[1] > domain[0] ? (cell.mean - domain[0]) / (domain[1] - domain[0]) : 0.5
                const pct = Math.round(14 + ratio * 52)
                return (
                  <td
                    key={bLevel}
                    style={{ background: `color-mix(in srgb, var(--accent-primary) ${pct}%, var(--bg-secondary))` }}
                    title={`${aLevel} × ${bLevel}: mean ${labelNumber(cell.mean)}${cell.std !== null ? ` ± ${labelNumber(cell.std)}` : ''} (n=${cell.n})`}
                  >
                    <strong>{labelNumber(cell.mean)}{cell.std !== null ? ` ± ${labelNumber(cell.std)}` : ''}</strong>
                    <span className="sig-stars">{`n=${cell.n}`}</span>
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function InteractionPlotPanel({ panel }: { panel: VisualizationPanel }) {
  const rawCells = asArray(panel.cells).map(asObject)
  const cells = rawCells
    .map((cell) => ({
      factorA: typeof cell.factorA === 'string' ? cell.factorA : String(cell.factor_a_level ?? ''),
      factorB: typeof cell.factorB === 'string' ? cell.factorB : String(cell.factor_b_level ?? ''),
      mean: numeric(cell.mean),
      se: numeric(cell.se) ?? 0,
      n: numeric(cell.n) ?? 0,
    }))
    .filter((cell): cell is { factorA: string; factorB: string; mean: number; se: number; n: number } =>
      cell.factorA.length > 0 && cell.factorB.length > 0 && cell.mean !== null)
  const factorALevels = asArray(panel.factorALevels).length > 0
    ? asArray(panel.factorALevels).map(String)
    : [...new Set(cells.map((c) => c.factorA))]
  const factorBLevels = asArray(panel.factorBLevels).length > 0
    ? asArray(panel.factorBLevels).map(String)
    : [...new Set(cells.map((c) => c.factorB))]
  if (cells.length === 0 || factorBLevels.length === 0) return <p className="empty-result">No interaction profile data available.</p>
  const lookup = new Map(cells.map((c) => [`${c.factorA}\0${c.factorB}`, c]))
  const yValues = cells.flatMap((c) => [c.mean - c.se, c.mean + c.se])
  const yDomain = extent(yValues, 0.12)
  const bottom = HEIGHT - MARGIN.bottom
  const plotWidth = WIDTH - MARGIN.left - MARGIN.right
  const xPos = (idx: number) =>
    factorBLevels.length === 1
      ? MARGIN.left + plotWidth / 2
      : MARGIN.left + (idx / (factorBLevels.length - 1)) * plotWidth
  const yPos = (value: number) => scale(value, yDomain, [bottom, MARGIN.top])
  return (
    <>
      <div className="chart-legend">
        {factorALevels.map((aLevel, idx) => (
          <span key={aLevel}><i style={{ background: COLORS[idx % COLORS.length] }} />{aLevel}</span>
        ))}
      </div>
      <svg className="scientific-chart" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label={String(panel.title ?? 'Interaction profile')}>
        <line className="axis-line" x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={bottom} y2={bottom} />
        <line className="axis-line" x1={MARGIN.left} x2={MARGIN.left} y1={MARGIN.top} y2={bottom} />
        <text x={MARGIN.left - 8} y={MARGIN.top + 6} textAnchor="end">{labelNumber(yDomain[1])}</text>
        <text x={MARGIN.left - 8} y={bottom} textAnchor="end">{labelNumber(yDomain[0])}</text>
        <text className="axis-label" x={(MARGIN.left + WIDTH - MARGIN.right) / 2} y={HEIGHT - 7} textAnchor="middle">{String(panel.xLabel ?? 'Factor B')}</text>
        <text className="axis-label" transform={`translate(14 ${(MARGIN.top + bottom) / 2}) rotate(-90)`} textAnchor="middle">{String(panel.yLabel ?? 'Cell mean (± SE)')}</text>
        {factorBLevels.map((bLevel, bIdx) => (
          <text key={bLevel} x={xPos(bIdx)} y={bottom + 18} textAnchor="middle">{bLevel}</text>
        ))}
        {factorALevels.map((aLevel, aIdx) => {
          const color = COLORS[aIdx % COLORS.length]
          const seriesPts = factorBLevels
            .map((bLevel, bIdx) => {
              const cell = lookup.get(`${aLevel}\0${bLevel}`)
              return cell ? { x: xPos(bIdx), y: yPos(cell.mean), cell, bLevel } : null
            })
            .filter((pt): pt is { x: number; y: number; cell: { factorA: string; factorB: string; mean: number; se: number; n: number }; bLevel: string } => pt !== null)
          return (
            <g key={aLevel}>
              {seriesPts.length > 1 ? (
                <polyline className="chart-line" style={{ stroke: color }} points={seriesPts.map((pt) => `${pt.x},${pt.y}`).join(' ')} />
              ) : null}
              {seriesPts.map((pt) => (
                <g key={`${aLevel}-${pt.bLevel}`}>
                  {pt.cell.se > 0 ? (
                    <g className="error-bar">
                      <line x1={pt.x} x2={pt.x} y1={yPos(pt.cell.mean - pt.cell.se)} y2={yPos(pt.cell.mean + pt.cell.se)} style={{ stroke: color }} />
                      <line x1={pt.x - 4} x2={pt.x + 4} y1={yPos(pt.cell.mean - pt.cell.se)} y2={yPos(pt.cell.mean - pt.cell.se)} style={{ stroke: color }} />
                      <line x1={pt.x - 4} x2={pt.x + 4} y1={yPos(pt.cell.mean + pt.cell.se)} y2={yPos(pt.cell.mean + pt.cell.se)} style={{ stroke: color }} />
                    </g>
                  ) : null}
                  <circle className="chart-point" cx={pt.x} cy={pt.y} r={4.5} style={{ fill: color }}>
                    <title>{`${aLevel} × ${pt.bLevel}: mean ${labelNumber(pt.cell.mean)} ± SE ${labelNumber(pt.cell.se)} (n=${pt.cell.n})`}</title>
                  </circle>
                </g>
              ))}
            </g>
          )
        })}
      </svg>
    </>
  )
}

function PairedDeltaPanel({ panel }: { panel: VisualizationPanel }) {
  const pairs = asArray(panel.pairs)
    .map(asObject)
    .map((pair, idx) => {
      const before = numeric(pair.before)
      const after = numeric(pair.after)
      const delta = numeric(pair.delta) ?? (before !== null && after !== null ? after - before : null)
      const label = typeof pair.label === 'string' && pair.label.trim() ? pair.label.trim() : `Pair ${idx + 1}`
      return { label, delta }
    })
    .filter((p): p is { label: string; delta: number } => p.delta !== null)
    .sort((a, b) => a.delta - b.delta)
  if (pairs.length === 0) return <p className="empty-result">No paired differences available.</p>
  const yDomain = extent([...pairs.map((p) => p.delta), 0], 0.12)
  const bottom = HEIGHT - MARGIN.bottom
  const y = (value: number) => scale(value, yDomain, [bottom, MARGIN.top])
  const plotWidth = WIDTH - MARGIN.left - MARGIN.right
  const slotWidth = plotWidth / pairs.length
  const barWidth = Math.min(34, Math.max(3, slotWidth * 0.65))
  const convention = String(panel.deltaConvention ?? 'after minus before')
  return (
    <>
      <div className="chart-legend">
        <span><i style={{ background: 'var(--accent-primary)' }} />Positive Δ</span>
        <span><i style={{ background: 'var(--accent-secondary)' }} />Negative Δ</span>
        <span>Convention: Δ = {convention}</span>
      </div>
      <svg className="scientific-chart" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label={String(panel.title ?? 'Sorted paired differences')}>
        <line className="axis-line" x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={y(0)} y2={y(0)} />
        <line className="axis-line" x1={MARGIN.left} x2={MARGIN.left} y1={MARGIN.top} y2={bottom} />
        <text x={MARGIN.left - 8} y={MARGIN.top + 6} textAnchor="end">{labelNumber(yDomain[1])}</text>
        <text x={MARGIN.left - 8} y={y(0) + 4} textAnchor="end">0</text>
        <text x={MARGIN.left - 8} y={bottom} textAnchor="end">{labelNumber(yDomain[0])}</text>
        <text className="axis-label" x={(MARGIN.left + WIDTH - MARGIN.right) / 2} y={HEIGHT - 7} textAnchor="middle">{String(panel.xLabel ?? 'Pair')}</text>
        <text className="axis-label" transform={`translate(14 ${(MARGIN.top + bottom) / 2}) rotate(-90)`} textAnchor="middle">{String(panel.yLabel ?? 'Delta (after − before)')}</text>
        {pairs.map((item, idx) => {
          const cx = MARGIN.left + slotWidth * (idx + 0.5)
          const topY = Math.min(y(item.delta), y(0))
          const barH = Math.max(1.5, Math.abs(y(item.delta) - y(0)))
          const fill = item.delta > 0 ? 'var(--accent-primary)' : item.delta < 0 ? 'var(--accent-secondary)' : 'var(--text-muted)'
          return (
            <g key={`${item.label}-${idx}`}>
              <rect x={cx - barWidth / 2} y={topY} width={barWidth} height={barH} rx="2" style={{ fill }}>
                <title>{`${item.label}: Δ = ${labelNumber(item.delta)}`}</title>
              </rect>
              {pairs.length <= 16 ? <text x={cx} y={bottom + 18} textAnchor="middle">{item.label}</text> : null}
            </g>
          )
        })}
      </svg>
    </>
  )
}

function renderPanel(panel: VisualizationPanel) {
  if (panel.kind === 'distribution') return <DistributionPanel panel={panel} />
  if (panel.kind === 'comparison') return <ComparisonPanel panel={panel} />
  if (panel.kind === 'paired-lines') return <PairedPanel panel={panel} />
  if (panel.kind === 'paired-delta') return <PairedDeltaPanel panel={panel} />
  if (panel.kind === 'factorial-heatmap') return <FactorialHeatmapPanel panel={panel} />
  if (panel.kind === 'interaction-plot') return <InteractionPlotPanel panel={panel} />
  if (panel.kind === 'design-matrix') return <MatrixPanel panel={panel} />
  if (panel.kind === 'capability-strip') return <CapabilityPanel panel={panel} />
  if (panel.kind === 'surface-map') return <SurfacePanel panel={panel} />
  if (panel.kind === 'coefficient-bars') return <CoefficientPanel panel={panel} />
  if (panel.kind === 'histogram-grid') return <HistogramGridPanel panel={panel} />
  if (panel.kind === 'dual-histogram') return <DualHistogramPanel panel={panel} />
  if (panel.kind === 'correlation-heatmap') return <CorrelationHeatmapPanel panel={panel} />
  if (panel.kind === 'range-intervals') return <RangeIntervalsPanel panel={panel} />
  if (panel.kind === 'bar-chart') return <BarChartPanel panel={panel} />
  if (panel.kind === 'cluster-scatter') return <ClusterScatterPanel panel={panel} />
  if (panel.kind === 'scree-chart') return <ScreeChartPanel panel={panel} />
  if (panel.kind === 'block-sem') return <BlockSemPanel panel={panel} />
  if (panel.kind === 'acf-bars') return <AcfBarsPanel panel={panel} />
  if (panel.kind === 'summary-table') return <DataTablePanel panel={panel} />
  if (panel.kind === 'roc-curve') {
    const rawSeries = asArray(panel.series)
      .map(asObject)
      .map((entry, idx) => ({
        label: String(entry.aucLabel ?? entry.label ?? `Series ${idx + 1}`),
        points: asArray(entry.points).map(asObject) as unknown as Point[],
        line: true,
        preserveOrder: true,
        color: COLORS[idx % COLORS.length],
      }))
      .filter((entry) => entry.points.length >= 2)
    return <XYChart
      xLabel={String(panel.xLabel ?? 'FPR')}
      yLabel={String(panel.yLabel ?? 'TPR')}
      xDomainOverride={[0, 1]}
      yDomainOverride={[0, 1]}
      identity
      series={rawSeries.length > 0 ? rawSeries : [{
        label: String(panel.aucLabel ?? 'ROC curve'),
        points: asArray(panel.points).map(asObject) as unknown as Point[],
        line: true,
        preserveOrder: true,
        color: 'var(--accent-primary)',
      }]}
    />
  }
  if (panel.kind === 'pr-curve') {
    const baseRate = numeric(panel.baseRate)
    const rawSeries = asArray(panel.series)
      .map(asObject)
      .map((entry, idx) => ({
        label: String(entry.aucLabel ?? entry.label ?? `Series ${idx + 1}`),
        points: asArray(entry.points).map(asObject) as unknown as Point[],
        line: true,
        preserveOrder: true,
        color: COLORS[idx % COLORS.length],
      }))
      .filter((entry) => entry.points.length >= 2)
    return <XYChart
      xLabel={String(panel.xLabel ?? 'Recall')}
      yLabel={String(panel.yLabel ?? 'Precision')}
      xDomainOverride={[0, 1]}
      yDomainOverride={[0, 1]}
      referenceLines={baseRate !== null ? [{ axis: 'y', value: baseRate, label: `Base rate (${labelNumber(baseRate)})` }] : []}
      series={rawSeries.length > 0 ? rawSeries : [{
        label: String(panel.aucLabel ?? 'PR curve'),
        points: asArray(panel.points).map(asObject) as unknown as Point[],
        line: true,
        preserveOrder: true,
        color: 'var(--accent-secondary)',
      }]}
    />
  }
  if (panel.kind === 'pareto-scatter') {
    const frontier = asArray(panel.frontierPoints).map(asObject) as unknown as Point[]
    const dominated = asArray(panel.dominatedPoints).map(asObject) as unknown as Point[]
    return <XYChart
      xLabel={String(panel.xLabel ?? 'Objective 1')}
      yLabel={String(panel.yLabel ?? 'Objective 2')}
      series={[
        ...(dominated.length > 0 ? [{ label: 'Dominated', points: dominated, color: 'var(--text-muted)', showPoints: true }] : []),
        ...(frontier.length > 0 ? [{ label: 'Pareto front', points: frontier, line: true, color: 'var(--accent-primary)', showPoints: true }] : []),
      ]}
    />
  }
  if (panel.kind === 'scatter-fit') {
    return <XYChart xLabel={String(panel.xLabel)} yLabel={String(panel.yLabel)} series={[
      { label: 'Observed', points: asArray(panel.observed).map(asObject) as unknown as Point[] },
      { label: 'Fitted', points: asArray(panel.fitted).map(asObject) as unknown as Point[], line: true },
    ]} />
  }
  if (panel.kind === 'residuals') {
    return <XYChart xLabel={String(panel.xLabel)} yLabel={String(panel.yLabel)} referenceLines={asArray(panel.referenceLines).map(asObject) as unknown as ReferenceLine[]} series={[{ label: 'Residual', points: asArray(panel.points).map(asObject) as unknown as Point[] }]} />
  }
  if (panel.kind === 'control-chart') {
    return <XYChart xLabel={String(panel.xLabel)} yLabel={String(panel.yLabel)} referenceLines={asArray(panel.referenceLines).map(asObject) as unknown as ReferenceLine[]} series={[{ label: 'Individuals', points: asArray(panel.points).map(asObject) as unknown as Point[], line: true }]} />
  }
  if (panel.kind === 'factor-space') {
    return <XYChart xLabel={String(panel.xLabel)} yLabel={String(panel.yLabel)} series={[{ label: 'Design runs', points: asArray(panel.points).map(asObject) as unknown as Point[] }]} />
  }
  if (panel.kind === 'observed-fitted') {
    const points = asArray(panel.points).map(asObject).map((point) => ({ x: numeric(point.observed) ?? 0, y: numeric(point.fitted) ?? 0 }))
    return <XYChart xLabel={String(panel.xLabel)} yLabel={String(panel.yLabel)} identity series={[{ label: 'Runs', points }]} />
  }
  return <p className="empty-result">No visual renderer is registered for this result panel.</p>
}

function MetricCard({ metric }: { metric: VisualizationMetric }) {
  return <article className={`metric-card ${metric.tone ?? 'neutral'}`}><span>{metric.label}</span><strong>{metric.value}</strong>{metric.detail ? <small>{metric.detail}</small> : null}</article>
}

function VisualizationPanelCard({
  panel,
  panelIndex,
  modelContext,
  savedPatch,
  onSavePanelSettings,
}: {
  panel: VisualizationPanel
  panelIndex: number
  modelContext: FigureModelContext
  savedPatch?: Partial<FigureInspectorState>
  onSavePanelSettings?: (panelKey: string, patch: Partial<FigureInspectorState> | null) => Promise<void>
}) {
  const graphical = isGraphicalPanelKind(panel.kind)
  const panelKey = useMemo(() => figurePanelKey(panel, panelIndex), [panel, panelIndex])
  const baseline = useMemo(() => defaultInspectorState(panel, modelContext), [panel, modelContext])
  const savedState = useMemo(
    () => mergeInspectorState(baseline, savedPatch),
    [baseline, savedPatch],
  )
  const [renderMode, setRenderMode] = useState<'interactive' | 'static'>('interactive')
  const [inspectorOpen, setInspectorOpen] = useState(false)
  const [inspectorState, setInspectorState] = useState<FigureInspectorState>(savedState)
  const [savingSettings, setSavingSettings] = useState(false)
  const [saveStatus, setSaveStatus] = useState<string | null>(null)
  const chartRef = useRef<PlotlyChartHandle | null>(null)

  useEffect(() => {
    setInspectorState(savedState)
    setSaveStatus(null)
  }, [savedState])

  const handleSave = async () => {
    if (!onSavePanelSettings) return
    setSavingSettings(true)
    setSaveStatus(null)
    try {
      const diff = diffInspectorState(inspectorState, baseline)
      await onSavePanelSettings(panelKey, Object.keys(diff).length > 0 ? diff : null)
      setSaveStatus('Saved')
    } catch (err: unknown) {
      setSaveStatus(err instanceof Error ? err.message : 'Save failed')
    } finally {
      setSavingSettings(false)
    }
  }

  const plotlySpec = useMemo(
    () => (graphical ? panelToPlotly(panel, inspectorState, modelContext) : null),
    [graphical, panel, inspectorState, modelContext],
  )

  const staticContent = useMemo(() => renderPanel(panel), [panel])
  const displayTitle = graphical && inspectorState.title.trim() ? inspectorState.title : panel.title

  return (
    <article className={`visual-card visual-${panel.kind}`}>
      <div className='visual-card-heading'>
        <div>
          <h5>{displayTitle}</h5>
          <p className='chart-purpose'><strong>Purpose:</strong> {panel.purpose}</p>
        </div>
        <div className='visual-card-actions'>
          {graphical ? (
            <div className='render-mode-toggle' role='group' aria-label='Chart rendering mode'>
              <button
                type='button'
                className={renderMode === 'interactive' ? 'render-mode-btn active' : 'render-mode-btn'}
                aria-pressed={renderMode === 'interactive'}
                onClick={() => setRenderMode('interactive')}
              >
                Interactive (Plotly)
              </button>
              <button
                type='button'
                className={renderMode === 'static' ? 'render-mode-btn active' : 'render-mode-btn'}
                aria-pressed={renderMode === 'static'}
                onClick={() => setRenderMode('static')}
              >
                Static SVG
              </button>
            </div>
          ) : null}
          <span>{panel.kind.replaceAll('-', ' ')}</span>
        </div>
      </div>
      {graphical && renderMode === 'interactive' && plotlySpec ? (
        <div className='plotly-panel-shell'>
          <FigureInspector
            panelKind={panel.kind}
            state={inspectorState}
            baseline={baseline}
            savedState={savedState}
            onChange={(next) => {
              setInspectorState(next)
              setSaveStatus(null)
            }}
            onReset={() => {
              setInspectorState(baseline)
              setSaveStatus(null)
            }}
            onSave={onSavePanelSettings ? handleSave : undefined}
            saving={savingSettings}
            saveStatus={saveStatus}
            chartRef={chartRef}
            open={inspectorOpen}
            onToggleOpen={() => setInspectorOpen((prev) => !prev)}
            usesWebGL={plotlySpec.usesWebGL}
            warnings={plotlySpec.warnings}
          />
          <PlotlyChart
            ref={chartRef}
            data={plotlySpec.data}
            layout={plotlySpec.layout}
            config={plotlySpec.config}
            height={plotlySpec.height}
            ariaLabel={inspectorState.title || panel.title}
            fallback={staticContent}
          />
          {inspectorState.caption.trim() ? (
            <p className='figure-caption'>{inspectorState.caption}</p>
          ) : null}
        </div>
      ) : (
        staticContent
      )}
    </article>
  )
}

export function ScientificVisualization({
  model,
  savedFigureSettings,
  onSavePanelSettings,
}: {
  model: VisualizationModel
  savedFigureSettings?: Record<string, Partial<FigureInspectorState>> | null
  onSavePanelSettings?: (panelKey: string, patch: Partial<FigureInspectorState> | null) => Promise<void>
}) {
  const modelContext = useMemo<FigureModelContext>(
    () => ({
      pValue: parseMetricPValue(model.metrics),
      alpha: parseSubtitleAlpha(model.subtitle),
      modelTitle: model.title,
      modelSubtitle: model.subtitle,
    }),
    [model.metrics, model.subtitle, model.title],
  )

  return <section className='visualization' aria-labelledby='visualization-heading'>
    <div className='visualization-heading'>
      <div><p className='eyebrow'>Scientific result</p><h4 id='visualization-heading'>{model.title}</h4><p>{model.subtitle}</p></div>
      <span className='family-chip'>{model.family}</span>
    </div>
    <div className='metric-grid'>{model.metrics.map((item) => <MetricCard metric={item} key={item.label} />)}</div>
    <div className='visual-grid'>{model.panels.map((panel, index) => <VisualizationPanelCard panel={panel} panelIndex={index} modelContext={modelContext} savedPatch={savedFigureSettings?.[figurePanelKey(panel, index)]} onSavePanelSettings={onSavePanelSettings} key={`${panel.kind}-${index}`} />)}</div>
    {model.notes.length > 0 ? <div className='result-notes'><strong>Method notes</strong><ul>{model.notes.map((note) => <li key={note}>{note.replaceAll('_', ' ')}</li>)}</ul></div> : null}
  </section>
}
