import type { Data, Layout } from 'plotly.js'
import type {
  Dataset,
  DatasetColumn,
  DatasetFilterComparisonOperator,
  DatasetFilterNullOperator,
  DatasetPreview,
  DatasetProfile,
  DatasetProfileColumn,
  DatasetTransformFilterSpec,
  DatasetTransformSelectSpec,
  JsonObject,
} from '../durableApi.js'

export const MAX_SPLOM_COLUMNS = 6

export type PlotlySpec = {
  data: Data[]
  layout: Partial<Layout>
  ariaLabel: string
}

export type EdaColumnKind = 'numeric' | 'categorical' | 'boolean' | 'datetime'

export type EdaColumnCard = {
  columnId: string
  name: string
  displayName: string
  rowKey: string
  physicalType: string
  semanticType: string
  kind: EdaColumnKind
  rowCount: number
  nonNullCount: number
  missingCount: number
  missingPct: number
  distinctCount: number | null
  min: number | null
  median: number | null
  medianSource: 'profile' | 'preview' | null
  mean: number | null
  stddev: number | null
  max: number | null
  topValues: Array<{ value: string; count: number }>
}

export type FilterTransformDraft = {
  columnId: string
  operator: DatasetFilterComparisonOperator | 'in' | DatasetFilterNullOperator
  rawValue: string
}

const PALETTE = [
  '#38bdf8',
  '#34d399',
  '#f59e0b',
  '#f472b6',
  '#a78bfa',
  '#fb7185',
  '#2dd4bf',
  '#fbbf24',
  '#60a5fa',
  '#4ade80',
  '#c084fc',
  '#f97316',
]

const NUMERIC_PHYSICAL_RE = /^(?:tiny|small|big|huge|u)?int|float|double|decimal|numeric|real/i
const DATETIME_PHYSICAL_RE = /date|time|timestamp/i
const BOOLEAN_PHYSICAL_RE = /bool/i

export function isUserDatasetColumn(column: DatasetColumn): boolean {
  return column.source_name !== 'row_locator' && column.column_id !== 'row_locator'
}

export function resolveColumnRowKey(
  column: DatasetColumn,
  sampleRow?: JsonObject,
): string {
  const candidates = [
    typeof column.source_name === 'string' && column.source_name ? column.source_name : null,
    column.display_name,
    column.column_id,
  ].filter((item): item is string => Boolean(item))
  if (sampleRow) {
    for (const key of candidates) {
      if (Object.prototype.hasOwnProperty.call(sampleRow, key)) return key
    }
  }
  return candidates[0] ?? column.column_id
}

export function classifyColumnKind(
  column: DatasetColumn,
  profileColumn?: DatasetProfileColumn,
): EdaColumnKind {
  const semantic = typeof column.semantic_type === 'string' ? column.semantic_type.toLowerCase() : ''
  const physical = (profileColumn?.physical_type ?? (typeof column.physical_type === 'string' ? column.physical_type : '')).toLowerCase()
  if (semantic === 'boolean' || BOOLEAN_PHYSICAL_RE.test(physical)) return 'boolean'
  if (semantic === 'datetime' || DATETIME_PHYSICAL_RE.test(physical)) return 'datetime'
  if (
    semantic === 'continuous'
    || semantic === 'numeric'
    || semantic === 'integer'
    || NUMERIC_PHYSICAL_RE.test(physical)
    || profileColumn?.summary !== undefined
  ) {
    return 'numeric'
  }
  return 'categorical'
}

export function toFiniteNumber(value: unknown): number | null {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value)
    return Number.isFinite(parsed) ? parsed : null
  }
  return null
}

export function computeSampleMedian(values: number[]): number | null {
  const finite = values.filter((item) => Number.isFinite(item))
  if (finite.length === 0) return null
  const sorted = [...finite].sort((a, b) => a - b)
  const mid = Math.floor(sorted.length / 2)
  return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2
}

export function formatStatValue(value: number | null | undefined, digits = 4): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  const abs = Math.abs(value)
  if (abs === 0) return '0'
  if (abs >= 1e6 || abs < 1e-3) return value.toExponential(2)
  return Number(value.toPrecision(digits)).toString()
}

export function formatCellValue(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'string') return value
  if (typeof value === 'number') return Number.isFinite(value) ? String(value) : '—'
  if (typeof value === 'boolean') return value ? 'true' : 'false'
  try {
    return JSON.stringify(value) ?? String(value)
  } catch {
    return String(value)
  }
}

function previewNumericValues(rows: JsonObject[], rowKey: string): number[] {
  const out: number[] = []
  for (const row of rows) {
    const num = toFiniteNumber(row[rowKey])
    if (num !== null) out.push(num)
  }
  return out
}

function previewTopValues(rows: JsonObject[], rowKey: string, limit = 10): Array<{ value: string; count: number }> {
  const freq = new Map<string, number>()
  for (const row of rows) {
    const raw = row[rowKey]
    if (raw === null || raw === undefined) continue
    const label = formatCellValue(raw)
    freq.set(label, (freq.get(label) ?? 0) + 1)
  }
  return [...freq.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, limit)
    .map(([value, count]) => ({ value, count }))
}

export function buildColumnCards(
  dataset: Dataset,
  profile: DatasetProfile | null,
  preview: DatasetPreview | null,
): EdaColumnCard[] {
  const rows = preview?.rows ?? []
  const sampleRow = rows[0]
  const profileById = new Map<string, DatasetProfileColumn>()
  for (const col of profile?.columns ?? []) {
    profileById.set(col.column_id, col)
  }
  const totalRows = profile?.row_count ?? dataset.shape.rows ?? preview?.total ?? rows.length

  return dataset.columns.filter(isUserDatasetColumn).map((column) => {
    const profileCol = profileById.get(column.column_id)
    const rowKey = resolveColumnRowKey(column, sampleRow)
    const kind = classifyColumnKind(column, profileCol)
    const physicalType = profileCol?.physical_type ?? (typeof column.physical_type === 'string' ? column.physical_type : kind)
    const semanticType = typeof column.semantic_type === 'string' ? column.semantic_type : kind

    let missingCount = 0
    if (profileCol !== undefined) {
      missingCount = profileCol.missing_count
    } else if (typeof column.missing_count === 'number' && Number.isFinite(column.missing_count)) {
      missingCount = column.missing_count
    } else if (rows.length > 0) {
      missingCount = rows.filter((row) => row[rowKey] === null || row[rowKey] === undefined).length
    }

    const denom = profileCol !== undefined || typeof column.missing_count === 'number' ? totalRows : rows.length
    const nonNullCount = Math.max(0, denom - missingCount)
    const missingPct = denom > 0 ? Math.min(100, Math.max(0, (missingCount / denom) * 100)) : 0

    let distinctCount: number | null = profileCol?.distinct_count ?? null
    if (distinctCount === null && rows.length > 0) {
      const uniq = new Set<string>()
      for (const row of rows) {
        const raw = row[rowKey]
        if (raw !== null && raw !== undefined) uniq.add(formatCellValue(raw))
      }
      distinctCount = uniq.size
    }

    const summary = profileCol?.summary
    let min: number | null = summary?.min ?? null
    let max: number | null = summary?.max ?? null
    let mean: number | null = summary?.mean ?? null
    let stddev: number | null = summary?.stddev ?? null
    let median: number | null = summary?.median ?? null
    let medianSource: 'profile' | 'preview' | null = median !== null ? 'profile' : null

    if (kind === 'numeric' && rows.length > 0) {
      const nums = previewNumericValues(rows, rowKey)
      if (nums.length > 0) {
        if (median === null) {
          median = computeSampleMedian(nums)
          if (median !== null) medianSource = 'preview'
        }
        if (summary === undefined) {
          let lo = nums[0]
          let hi = nums[0]
          let sum = 0
          for (const val of nums) {
            if (val < lo) lo = val
            if (val > hi) hi = val
            sum += val
          }
          min = lo
          max = hi
          mean = sum / nums.length
          if (nums.length >= 2) {
            let sq = 0
            for (const val of nums) sq += (val - mean) ** 2
            stddev = Math.sqrt(sq / (nums.length - 1))
          }
        }
      }
    }

    const topValues = profileCol?.top_values ?? (kind !== 'numeric' ? previewTopValues(rows, rowKey, 10) : [])

    return {
      columnId: column.column_id,
      name: profileCol?.name ?? (typeof column.source_name === 'string' ? column.source_name : column.display_name),
      displayName: column.display_name,
      rowKey,
      physicalType,
      semanticType,
      kind,
      rowCount: totalRows,
      nonNullCount,
      missingCount,
      missingPct,
      distinctCount,
      min,
      median,
      medianSource,
      mean,
      stddev,
      max,
      topValues,
    }
  })
}

export function buildMissingnessOverviewSpec(
  cards: EdaColumnCard[],
  totalRows: number,
): PlotlySpec {
  const ordered = [...cards]
    .sort((a, b) => b.missingPct - a.missingPct || a.displayName.localeCompare(b.displayName))
    .slice(0, 40)
  const reversed = [...ordered].reverse()
  const labels = reversed.map((card) => card.displayName)
  const values = reversed.map((card) => Number(card.missingPct.toFixed(2)))
  const colors = reversed.map((card) => {
    if (card.missingPct >= 20) return '#ef4444'
    if (card.missingPct > 0) return '#f59e0b'
    return '#10b981'
  })
  const customText = reversed.map(
    (card) => `${card.missingCount.toLocaleString()} / ${totalRows.toLocaleString()} missing (${card.missingPct.toFixed(1)}%)`,
  )

  const data: Data[] = [
    {
      type: 'bar',
      orientation: 'h',
      x: values,
      y: labels,
      text: values.map((v) => `${v.toFixed(1)}%`),
      textposition: 'outside',
      hovertext: customText,
      hoverinfo: 'y+text',
      marker: { color: colors },
      name: 'Missing %',
    },
  ]

  const height = Math.max(200, Math.min(540, 88 + ordered.length * 24))
  const layout: Partial<Layout> = {
    height,
    title: { text: `Missingness overview (${cards.length} columns, ${totalRows.toLocaleString()} rows)`, font: { size: 13 } },
    xaxis: { title: { text: 'Missing values (%)' }, range: [0, 108] },
    yaxis: { automargin: true },
    margin: { l: 130, r: 44, t: 40, b: 44 },
    showlegend: false,
  }
  return {
    data,
    layout,
    ariaLabel: `Missingness overview bar chart across ${cards.length} columns`,
  }
}

export function buildColumnDistributionSpec(
  card: EdaColumnCard,
  previewRows: JsonObject[],
): PlotlySpec {
  if (card.kind === 'numeric') {
    const values = previewNumericValues(previewRows, card.rowKey)
    if (values.length > 0) {
      const nbinsx = Math.min(20, Math.max(5, Math.ceil(Math.sqrt(values.length))))
      const data: Data[] = [
        {
          type: 'histogram',
          x: values,
          nbinsx,
          marker: { color: '#38bdf8', line: { color: '#0ea5e9', width: 0.6 } },
          name: card.displayName,
          hovertemplate: '%{x}: %{y} rows<extra></extra>',
        } as unknown as Data,
      ]
      return {
        data,
        layout: {
          height: 165,
          margin: { l: 38, r: 12, t: 16, b: 30 },
          bargap: 0.06,
          xaxis: { title: { text: card.displayName, font: { size: 10 } } },
          yaxis: { title: { text: 'Rows', font: { size: 10 } } },
          showlegend: false,
        },
        ariaLabel: `Histogram of ${card.displayName} from ${values.length} preview values`,
      }
    }
    const summaryPoints: Array<{ label: string; val: number }> = []
    if (card.min !== null) summaryPoints.push({ label: 'Min', val: card.min })
    if (card.mean !== null) summaryPoints.push({ label: 'Mean', val: card.mean })
    if (card.max !== null) summaryPoints.push({ label: 'Max', val: card.max })
    return {
      data: [
        {
          type: 'bar',
          x: summaryPoints.map((p) => p.label),
          y: summaryPoints.map((p) => p.val),
          marker: { color: '#38bdf8' },
          name: card.displayName,
        },
      ],
      layout: {
        height: 165,
        margin: { l: 38, r: 12, t: 16, b: 30 },
        showlegend: false,
      },
      ariaLabel: `Summary distribution for ${card.displayName}`,
    }
  }

  const top = card.topValues.slice(0, 8)
  const reversed = [...top].reverse()
  const data: Data[] = [
    {
      type: 'bar',
      orientation: 'h',
      x: reversed.map((entry) => entry.count),
      y: reversed.map((entry) => (entry.value.length > 24 ? `${entry.value.slice(0, 21)}…` : entry.value)),
      hovertext: reversed.map((entry) => `${entry.value}: ${entry.count.toLocaleString()}`),
      hoverinfo: 'text',
      marker: { color: '#34d399' },
      name: card.displayName,
    },
  ]
  return {
    data,
    layout: {
      height: 165,
      margin: { l: 96, r: 14, t: 16, b: 28 },
      xaxis: { title: { text: 'Count', font: { size: 10 } } },
      yaxis: { automargin: true },
      showlegend: false,
    },
    ariaLabel: `Top values bar chart for ${card.displayName}`,
  }
}

export function buildScatterSpec(
  rows: JsonObject[],
  xCard: EdaColumnCard,
  yCard: EdaColumnCard,
  colorCard: EdaColumnCard | null = null,
): PlotlySpec {
  type Point = { x: number | string; y: number | string; rowIndex: number; colorRaw: unknown }
  const points: Point[] = []
  rows.forEach((row, index) => {
    const rawX = row[xCard.rowKey]
    const rawY = row[yCard.rowKey]
    if (rawX === null || rawX === undefined || rawY === null || rawY === undefined) return
    const xVal = xCard.kind === 'numeric' ? toFiniteNumber(rawX) : formatCellValue(rawX)
    const yVal = yCard.kind === 'numeric' ? toFiniteNumber(rawY) : formatCellValue(rawY)
    if (xVal === null || yVal === null) return
    points.push({
      x: xVal,
      y: yVal,
      rowIndex: index + 1,
      colorRaw: colorCard ? row[colorCard.rowKey] : null,
    })
  })

  let data: Data[]
  if (colorCard && colorCard.kind === 'numeric') {
    const colorValues = points.map((pt) => toFiniteNumber(pt.colorRaw) ?? Number.NaN)
    data = [
      {
        type: 'scatter',
        mode: 'markers',
        name: `${yCard.displayName} vs ${xCard.displayName}`,
        x: points.map((pt) => pt.x),
        y: points.map((pt) => pt.y),
        text: points.map(
          (pt) => `Row ${pt.rowIndex}<br>${xCard.displayName}: ${pt.x}<br>${yCard.displayName}: ${pt.y}<br>${colorCard.displayName}: ${formatCellValue(pt.colorRaw)}`,
        ),
        hoverinfo: 'text',
        marker: {
          size: 7,
          opacity: 0.82,
          color: colorValues,
          colorscale: 'Viridis',
          showscale: true,
          colorbar: { title: { text: colorCard.displayName } },
        },
      },
    ]
  } else if (colorCard) {
    const grouped = new Map<string, Point[]>()
    for (const pt of points) {
      const label = pt.colorRaw === null || pt.colorRaw === undefined ? '(missing)' : formatCellValue(pt.colorRaw)
      const bucket = grouped.get(label)
      if (bucket) bucket.push(pt)
      else grouped.set(label, [pt])
    }
    const sortedGroups = [...grouped.entries()].sort((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]))
    const primaryGroups = sortedGroups.slice(0, 11)
    const overflow = sortedGroups.slice(11).flatMap(([, items]) => items)
    if (overflow.length > 0) primaryGroups.push(['Other', overflow])
    data = primaryGroups.map(([groupName, groupPoints], idx) => ({
      type: 'scatter',
      mode: 'markers',
      name: groupName,
      x: groupPoints.map((pt) => pt.x),
      y: groupPoints.map((pt) => pt.y),
      text: groupPoints.map(
        (pt) => `Row ${pt.rowIndex}<br>${xCard.displayName}: ${pt.x}<br>${yCard.displayName}: ${pt.y}<br>${colorCard.displayName}: ${groupName}`,
      ),
      hoverinfo: 'text',
      marker: {
        size: 7,
        opacity: 0.84,
        color: PALETTE[idx % PALETTE.length],
      },
    }))
  } else {
    data = [
      {
        type: 'scatter',
        mode: 'markers',
        name: `${yCard.displayName} vs ${xCard.displayName}`,
        x: points.map((pt) => pt.x),
        y: points.map((pt) => pt.y),
        text: points.map((pt) => `Row ${pt.rowIndex}<br>${xCard.displayName}: ${pt.x}<br>${yCard.displayName}: ${pt.y}`),
        hoverinfo: 'text',
        marker: { size: 7, opacity: 0.82, color: PALETTE[0] },
      },
    ]
  }

  return {
    data,
    layout: {
      height: 360,
      title: {
        text: colorCard
          ? `${yCard.displayName} vs ${xCard.displayName} (color: ${colorCard.displayName})`
          : `${yCard.displayName} vs ${xCard.displayName}`,
        font: { size: 13 },
      },
      xaxis: { title: { text: xCard.displayName } },
      yaxis: { title: { text: yCard.displayName } },
      margin: { l: 58, r: 24, t: 42, b: 50 },
      hovermode: 'closest',
      showlegend: Boolean(colorCard && colorCard.kind !== 'numeric'),
    },
    ariaLabel: `Scatter plot of ${yCard.displayName} versus ${xCard.displayName} (${points.length} points)`,
  }
}

export function buildSplomSpec(
  rows: JsonObject[],
  selectedCards: EdaColumnCard[],
  colorCard: EdaColumnCard | null = null,
): PlotlySpec {
  const numericCards = selectedCards
    .filter((card) => card.kind === 'numeric')
    .slice(0, MAX_SPLOM_COLUMNS)
  const dimensions = numericCards.map((card) => ({
    label: card.displayName,
    values: rows.map((row) => toFiniteNumber(row[card.rowKey])),
  }))

  let marker: Record<string, unknown> = {
    size: 5,
    opacity: 0.75,
    color: PALETTE[0],
    line: { width: 0.4, color: '#0f172a' },
  }
  let hoverText: string[] | undefined
  if (colorCard && rows.length > 0) {
    if (colorCard.kind === 'numeric') {
      const colorNums = rows.map((row) => toFiniteNumber(row[colorCard.rowKey]) ?? Number.NaN)
      marker = {
        ...marker,
        color: colorNums,
        colorscale: 'Viridis',
        showscale: true,
        colorbar: { title: { text: colorCard.displayName } },
      }
    } else {
      const labelToIndex = new Map<string, number>()
      const indices: number[] = []
      hoverText = rows.map((row, idx) => {
        const raw = row[colorCard.rowKey]
        const label = raw === null || raw === undefined ? '(missing)' : formatCellValue(raw)
        let groupIdx = labelToIndex.get(label)
        if (groupIdx === undefined) {
          groupIdx = labelToIndex.size
          labelToIndex.set(label, groupIdx)
        }
        indices.push(groupIdx)
        return `Row ${idx + 1} · ${colorCard.displayName}: ${label}`
      })
      marker = {
        ...marker,
        color: indices,
        colorscale: 'Portland',
        showscale: false,
      }
    }
  }

  const trace: Data = {
    type: 'splom',
    dimensions,
    diagonal: { visible: true },
    showupperhalf: false,
    marker,
    ...(hoverText ? { text: hoverText } : {}),
  } as unknown as Data

  const height = Math.max(380, Math.min(680, 140 + numericCards.length * 88))
  return {
    data: numericCards.length >= 2 ? [trace] : [],
    layout: {
      height,
      title: {
        text: `Scatter matrix (${numericCards.length} numeric columns, ${rows.length} preview rows)`,
        font: { size: 13 },
      },
      dragmode: 'select',
      margin: { l: 64, r: 24, t: 44, b: 56 },
    },
    ariaLabel: `Scatter matrix across ${numericCards.map((c) => c.displayName).join(', ')}`,
  }
}

function coerceScalarFilterValue(column: DatasetColumn, rawValue: string): string | number | boolean {
  const trimmed = rawValue.trim()
  if (!trimmed) throw new Error('Enter a filter value before creating a filtered version.')
  const kind = classifyColumnKind(column)
  if (kind === 'numeric') {
    const parsed = Number(trimmed)
    if (!Number.isFinite(parsed)) {
      throw new Error(`Enter a finite numeric value for column "${column.display_name}".`)
    }
    return parsed
  }
  if (kind === 'boolean') {
    const lower = trimmed.toLowerCase()
    if (lower === 'true' || lower === '1') return true
    if (lower === 'false' || lower === '0') return false
    throw new Error(`Enter true or false for boolean column "${column.display_name}".`)
  }
  return trimmed
}

export function buildFilterTransformSpec(
  columns: DatasetColumn[],
  draft: FilterTransformDraft,
): DatasetTransformFilterSpec {
  const column = columns.find((item) => item.column_id === draft.columnId)
  if (!column) throw new Error('Choose a valid column to filter.')
  if (draft.operator === 'is_null' || draft.operator === 'not_null') {
    return {
      type: 'filter',
      column_id: column.column_id,
      operator: draft.operator,
    }
  }
  if (draft.operator === 'in') {
    const tokens = draft.rawValue
      .split(/[\n,]+/)
      .map((part) => part.trim())
      .filter(Boolean)
    if (tokens.length === 0) {
      throw new Error('Enter at least one comma-separated value for an "in" filter.')
    }
    if (tokens.length > 10000) {
      throw new Error('Filter value list must not exceed 10000 entries.')
    }
    return {
      type: 'filter',
      column_id: column.column_id,
      operator: 'in',
      value: tokens.map((token) => coerceScalarFilterValue(column, token)),
    }
  }
  const value = coerceScalarFilterValue(column, draft.rawValue)
  return {
    type: 'filter',
    column_id: column.column_id,
    operator: draft.operator,
    value,
  }
}

export function buildSelectTransformSpec(
  columns: DatasetColumn[],
  selectedColumnIds: string[],
): DatasetTransformSelectSpec {
  const known = new Set(columns.filter(isUserDatasetColumn).map((column) => column.column_id))
  const orderedUnique: string[] = []
  for (const id of selectedColumnIds) {
    if (!known.has(id)) throw new Error(`Unknown column selected: ${id}`)
    if (!orderedUnique.includes(id)) orderedUnique.push(id)
  }
  if (orderedUnique.length === 0) {
    throw new Error('Select at least one column to create a column-subset version.')
  }
  return {
    type: 'select',
    column_ids: orderedUnique,
  }
}
