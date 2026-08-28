import type { VisualizationMetric, VisualizationModel, VisualizationPanel } from './analysisWorkbench'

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
}: {
  series: Array<{ label: string; points: Point[]; line?: boolean; color?: string }>
  referenceLines?: ReferenceLine[]
  xLabel?: string
  yLabel?: string
  identity?: boolean
}) {
  const points = series.flatMap((item) => item.points)
  const xValues = points.map((point) => point.x)
  const yValues = points.map((point) => point.y)
  for (const reference of referenceLines) {
    if (reference.axis === 'x') xValues.push(reference.value)
    else yValues.push(reference.value)
  }
  if (identity) {
    const combined = [...xValues, ...yValues]
    xValues.push(...combined)
    yValues.push(...combined)
  }
  const xDomain = extent(xValues)
  const yDomain = extent(yValues)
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
        {identity ? <line className="identity-line" x1={x(xDomain[0])} y1={y(xDomain[0])} x2={x(xDomain[1])} y2={y(xDomain[1])} /> : null}
        {series.map((item, index) => {
          const color = item.color ?? COLORS[index % COLORS.length]
          const ordered = [...item.points].sort((left, right) => left.x - right.x)
          return (
            <g key={item.label}>
              {item.line && ordered.length > 1 ? (
                <polyline className="chart-line" style={{ stroke: color }} points={ordered.map((point) => `${x(point.x)},${y(point.y)}`).join(' ')} />
              ) : null}
              {item.points.map((point, pointIndex) => (
                <circle
                  className={point.flagged ? 'chart-point flagged' : 'chart-point'}
                  style={{ fill: point.flagged ? 'var(--error)' : color }}
                  key={`${point.x}-${point.y}-${pointIndex}`}
                  cx={x(point.x)} cy={y(point.y)} r={point.flagged ? 6 : 4.5}
                ><title>{`${item.label}: (${labelNumber(point.x)}, ${labelNumber(point.y)})${point.flagged ? ' — flagged' : ''}`}</title></circle>
              ))}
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
  const allValues = groups.flatMap((group) => asArray(group.values).map(numeric).filter((value): value is number => value !== null))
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
  return <svg className="scientific-chart" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label="Paired before and after values">
    <text className="group-label" x={beforeX} y={18} textAnchor="middle">Before</text><text className="group-label" x={afterX} y={18} textAnchor="middle">After</text>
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

function renderPanel(panel: VisualizationPanel) {
  if (panel.kind === 'distribution') return <DistributionPanel panel={panel} />
  if (panel.kind === 'comparison') return <ComparisonPanel panel={panel} />
  if (panel.kind === 'paired-lines') return <PairedPanel panel={panel} />
  if (panel.kind === 'design-matrix') return <MatrixPanel panel={panel} />
  if (panel.kind === 'capability-strip') return <CapabilityPanel panel={panel} />
  if (panel.kind === 'surface-map') return <SurfacePanel panel={panel} />
  if (panel.kind === 'coefficient-bars') return <CoefficientPanel panel={panel} />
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

export function ScientificVisualization({ model }: { model: VisualizationModel }) {
  return <section className="visualization" aria-labelledby="visualization-heading">
    <div className="visualization-heading">
      <div><p className="eyebrow">Scientific result</p><h4 id="visualization-heading">{model.title}</h4><p>{model.subtitle}</p></div>
      <span className="family-chip">{model.family}</span>
    </div>
    <div className="metric-grid">{model.metrics.map((item) => <MetricCard metric={item} key={item.label} />)}</div>
    <div className="visual-grid">{model.panels.map((panel, index) => <article className={`visual-card visual-${panel.kind}`} key={`${panel.kind}-${index}`}><div className="visual-card-heading"><div><h5>{panel.title}</h5><p className="chart-purpose"><strong>Purpose:</strong> {panel.purpose}</p></div><span>{panel.kind.replaceAll('-', ' ')}</span></div>{renderPanel(panel)}</article>)}</div>
    {model.notes.length > 0 ? <div className="result-notes"><strong>Method notes</strong><ul>{model.notes.map((note) => <li key={note}>{note.replaceAll('_', ' ')}</li>)}</ul></div> : null}
  </section>
}
