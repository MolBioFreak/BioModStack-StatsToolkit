import { useEffect, useMemo, useState, type FormEvent } from 'react'
import {
  columnFilteringFeature,
  createColumnHelper,
  createFilteredRowModel,
  createPaginatedRowModel,
  createSortedRowModel,
  filterFn_includesString,
  flexRender,
  globalFilteringFeature,
  rowPaginationFeature,
  rowSortingFeature,
  sortFn_alphanumeric,
  sortFn_basic,
  tableFeatures,
  useTable,
  type PaginationState,
  type SortingState,
} from '@tanstack/react-table'
import { PlotlyChart } from '../plotly/PlotlyChart.js'
import type {
  Dataset,
  DatasetFilterComparisonOperator,
  DatasetFilterNullOperator,
  DatasetPreview,
  DatasetProfile,
  DatasetTransformSpec,
  JsonObject,
} from '../durableApi.js'
import type { DatasetPreviewQuery, LoadStatus } from '../durableWorkbench.js'
import {
  buildColumnCards,
  buildColumnDistributionSpec,
  buildFilterTransformSpec,
  buildMissingnessOverviewSpec,
  buildScatterSpec,
  buildSelectTransformSpec,
  buildSplomSpec,
  formatCellValue,
  formatStatValue,
  MAX_SPLOM_COLUMNS,
  type EdaColumnCard,
} from './datasetEdaModel.js'

export type DatasetEdaTab = 'table' | 'profiles' | 'explore'

export type DatasetEdaExplorerProps = {
  dataset: Dataset
  preview: DatasetPreview | null
  profile: DatasetProfile | null
  previewStatus: LoadStatus
  profileStatus: LoadStatus
  profileError: string | null
  previewQuery: DatasetPreviewQuery
  transformStatus: LoadStatus
  transformError: string | null
  initialTab?: DatasetEdaTab
  onLoadPreview: (options: {
    offset?: number
    limit?: number
    sortColumnId?: string | null
    descending?: boolean
  }) => Promise<unknown> | void
  onTransform: (spec: DatasetTransformSpec) => Promise<unknown> | void
}

const edaTableFeatures = tableFeatures({
  rowSortingFeature,
  columnFilteringFeature,
  globalFilteringFeature,
  rowPaginationFeature,
  filterFns: {
    includesString: filterFn_includesString,
  },
  sortFns: {
    alphanumeric: sortFn_alphanumeric,
    basic: sortFn_basic,
  },
  filteredRowModel: createFilteredRowModel(),
  sortedRowModel: createSortedRowModel(),
  paginatedRowModel: createPaginatedRowModel(),
})

const edaColumnHelper = createColumnHelper<typeof edaTableFeatures, JsonObject>()

const EMPTY_ROWS: JsonObject[] = []

const FILTER_OPERATORS: Array<{
  value: DatasetFilterComparisonOperator | 'in' | DatasetFilterNullOperator
  label: string
}> = [
  { value: 'eq', label: 'equals (=)' },
  { value: 'ne', label: 'not equal (≠)' },
  { value: 'gt', label: 'greater than (>)' },
  { value: 'gte', label: 'at least (≥)' },
  { value: 'lt', label: 'less than (<)' },
  { value: 'lte', label: 'at most (≤)' },
  { value: 'in', label: 'in list (comma-separated)' },
  { value: 'not_null', label: 'is not null' },
  { value: 'is_null', label: 'is null' },
]

function missingBadgeClass(missingPct: number): string {
  if (missingPct >= 20) return 'eda-badge eda-badge-missing-high'
  if (missingPct > 0) return 'eda-badge eda-badge-missing-warn'
  return 'eda-badge eda-badge-missing-ok'
}

function kindShortLabel(kind: EdaColumnCard['kind']): string {
  if (kind === 'numeric') return 'num'
  if (kind === 'boolean') return 'bool'
  if (kind === 'datetime') return 'date'
  return 'cat'
}

export function DatasetEdaExplorer({
  dataset,
  preview,
  profile,
  previewStatus,
  profileStatus,
  profileError,
  previewQuery,
  transformStatus,
  transformError,
  initialTab = 'table',
  onLoadPreview,
  onTransform,
}: DatasetEdaExplorerProps) {
  const [activeTab, setActiveTab] = useState<DatasetEdaTab>(initialTab)
  const [sorting, setSorting] = useState<SortingState>([])
  const [globalFilter, setGlobalFilter] = useState('')
  const [pagination, setPagination] = useState<PaginationState>({ pageIndex: 0, pageSize: 25 })

  const columnCards = useMemo(
    () => buildColumnCards(dataset, profile, preview),
    [dataset, profile, preview],
  )
  const cardById = useMemo(
    () => new Map(columnCards.map((card) => [card.columnId, card])),
    [columnCards],
  )
  const numericCards = useMemo(
    () => columnCards.filter((card) => card.kind === 'numeric'),
    [columnCards],
  )

  const [plotMode, setPlotMode] = useState<'scatter' | 'splom'>('scatter')
  const [xColumnId, setXColumnId] = useState('')
  const [yColumnId, setYColumnId] = useState('')
  const [colorColumnId, setColorColumnId] = useState('')
  const [splomColumnIds, setSplomColumnIds] = useState<string[]>([])

  const [sliceMode, setSliceMode] = useState<'filter' | 'select'>('filter')
  const [filterColumnId, setFilterColumnId] = useState('')
  const [filterOperator, setFilterOperator] = useState<
    DatasetFilterComparisonOperator | 'in' | DatasetFilterNullOperator
  >('not_null')
  const [filterRawValue, setFilterRawValue] = useState('')
  const [selectedSliceColumns, setSelectedSliceColumns] = useState<string[]>([])
  const [localTransformError, setLocalTransformError] = useState<string | null>(null)

  useEffect(() => {
    setSorting([])
    setGlobalFilter('')
    setPagination((prev) => ({ pageIndex: 0, pageSize: prev.pageSize }))
    const firstX = numericCards[0]?.columnId ?? columnCards[0]?.columnId ?? ''
    const firstY = numericCards[1]?.columnId ?? numericCards[0]?.columnId ?? columnCards[1]?.columnId ?? firstX
    const firstCat = columnCards.find((card) => card.kind !== 'numeric')?.columnId ?? ''
    setXColumnId(firstX)
    setYColumnId(firstY)
    setColorColumnId(firstCat)
    setSplomColumnIds(numericCards.slice(0, Math.min(4, MAX_SPLOM_COLUMNS)).map((card) => card.columnId))
    setFilterColumnId(columnCards[0]?.columnId ?? '')
    setFilterOperator('not_null')
    setFilterRawValue('')
    setSelectedSliceColumns(columnCards.map((card) => card.columnId))
    setLocalTransformError(null)
  }, [dataset.dataset_version_id, columnCards, numericCards])

  const resolvedXId = cardById.has(xColumnId) ? xColumnId : (numericCards[0]?.columnId ?? columnCards[0]?.columnId ?? '')
  const resolvedYId = cardById.has(yColumnId)
    ? yColumnId
    : (numericCards[1]?.columnId ?? numericCards[0]?.columnId ?? columnCards[1]?.columnId ?? resolvedXId)
  const resolvedColorId = colorColumnId && cardById.has(colorColumnId) ? colorColumnId : ''
  const resolvedSplomIds = useMemo(() => {
    const valid = splomColumnIds.filter((id) => numericCards.some((card) => card.columnId === id))
    if (valid.length >= 2) return valid.slice(0, MAX_SPLOM_COLUMNS)
    return numericCards.slice(0, Math.min(4, MAX_SPLOM_COLUMNS)).map((card) => card.columnId)
  }, [numericCards, splomColumnIds])
  const resolvedFilterColumnId = cardById.has(filterColumnId)
    ? filterColumnId
    : (columnCards[0]?.columnId ?? '')
  const resolvedSelectIds = useMemo(() => {
    const valid = selectedSliceColumns.filter((id) => cardById.has(id))
    return valid.length > 0 ? valid : columnCards.map((card) => card.columnId)
  }, [cardById, columnCards, selectedSliceColumns])

  const previewRows = preview?.rows ?? EMPTY_ROWS
  const totalRows = profile?.row_count ?? dataset.shape.rows ?? preview?.total ?? previewRows.length

  const tableColumns = useMemo(() => {
    return columnCards.map((card) =>
      edaColumnHelper.accessor((row) => row[card.rowKey], {
        id: card.columnId,
        header: card.displayName,
        sortFn: card.kind === 'numeric' ? 'basic' : 'alphanumeric',
        cell: (info) => {
          const value = info.getValue()
          if (value === null || value === undefined) {
            return <span className="eda-cell-null">—</span>
          }
          return formatCellValue(value)
        },
      }),
    )
  }, [columnCards])

  const table = useTable({
    features: edaTableFeatures,
    data: previewRows,
    columns: tableColumns,
    state: {
      sorting,
      globalFilter,
      pagination,
    },
    onSortingChange: (updater) => {
      setSorting((prev) => (typeof updater === 'function' ? updater(prev) : updater))
    },
    onGlobalFilterChange: (updater) => {
      setGlobalFilter((prev) => (typeof updater === 'function' ? updater(prev) : updater))
      setPagination((prev) => ({ ...prev, pageIndex: 0 }))
    },
    onPaginationChange: (updater) => {
      setPagination((prev) => (typeof updater === 'function' ? updater(prev) : updater))
    },
    globalFilterFn: (row, columnId, filterValue) => {
      const needle = String(filterValue ?? '').trim().toLowerCase()
      if (!needle) return true
      const raw = row.getValue(columnId)
      if (raw === null || raw === undefined) return false
      return formatCellValue(raw).toLowerCase().includes(needle)
    },
  })

  const missingnessSpec = useMemo(
    () => buildMissingnessOverviewSpec(columnCards, totalRows),
    [columnCards, totalRows],
  )

  const overallMissingPct = useMemo(() => {
    const totalCells = totalRows * columnCards.length
    if (totalCells <= 0) return 0
    const totalMissing = columnCards.reduce((sum, card) => sum + card.missingCount, 0)
    return (totalMissing / totalCells) * 100
  }, [columnCards, totalRows])

  const exploreSpec = useMemo(() => {
    if (plotMode === 'splom') {
      const chosen = resolvedSplomIds
        .map((id) => cardById.get(id))
        .filter((card): card is EdaColumnCard => Boolean(card))
      const colorCard = resolvedColorId ? cardById.get(resolvedColorId) ?? null : null
      return buildSplomSpec(previewRows, chosen, colorCard)
    }
    const xCard = cardById.get(resolvedXId)
    const yCard = cardById.get(resolvedYId)
    if (!xCard || !yCard) return null
    const colorCard = resolvedColorId ? cardById.get(resolvedColorId) ?? null : null
    return buildScatterSpec(previewRows, xCard, yCard, colorCard)
  }, [cardById, plotMode, previewRows, resolvedColorId, resolvedSplomIds, resolvedXId, resolvedYId])

  const draftTransformPreview = useMemo(() => {
    try {
      const spec = sliceMode === 'filter'
        ? buildFilterTransformSpec(dataset.columns, {
            columnId: resolvedFilterColumnId,
            operator: filterOperator,
            rawValue: filterRawValue,
          })
        : buildSelectTransformSpec(dataset.columns, resolvedSelectIds)
      return { spec, error: null as string | null }
    } catch (error) {
      return {
        spec: null as DatasetTransformSpec | null,
        error: error instanceof Error ? error.message : 'Invalid transform specification.',
      }
    }
  }, [dataset.columns, filterOperator, filterRawValue, resolvedFilterColumnId, resolvedSelectIds, sliceMode])

  const toggleSplomColumn = (columnId: string) => {
    setSplomColumnIds((current) => {
      const base = current.length > 0 ? current : resolvedSplomIds
      if (base.includes(columnId)) {
        return base.filter((id) => id !== columnId)
      }
      if (base.length >= MAX_SPLOM_COLUMNS) return base
      return [...base, columnId]
    })
  }

  const toggleSelectSliceColumn = (columnId: string) => {
    setSelectedSliceColumns((current) => {
      const base = current.length > 0 ? current : resolvedSelectIds
      if (base.includes(columnId)) {
        return base.filter((id) => id !== columnId)
      }
      return [...base, columnId]
    })
  }

  const submitTransform = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    setLocalTransformError(null)
    if (!draftTransformPreview.spec) {
      setLocalTransformError(draftTransformPreview.error ?? 'Complete the transform fields first.')
      return
    }
    try {
      await onTransform(draftTransformPreview.spec)
    } catch (error) {
      setLocalTransformError(error instanceof Error ? error.message : 'Transform request failed.')
    }
  }

  const hasServerMore = Boolean(preview && preview.offset + preview.rows.length < preview.total)
  const hasServerPrev = Boolean(preview && preview.offset > 0)
  const visibleRows = table.getRowModel().rows
  const filteredRowCount = table.getPrePaginatedRowModel().rows.length
  const pageCount = Math.max(1, table.getPageCount())

  return (
    <div className="eda-explorer" data-dataset-version={dataset.dataset_version_id}>
      <div className="eda-header">
        <div className="eda-header-meta">
          <strong>Interactive Dataset EDA Explorer</strong>
          {dataset.parent_version_id ? (
            <span className="eda-lineage-chip">
              Derived from <code>{dataset.parent_version_id}</code>
            </span>
          ) : null}
        </div>
        <div className="eda-tabs" role="tablist" aria-label="Dataset exploration views">
          <button
            type="button"
            role="tab"
            className="eda-tab"
            id="eda-tab-table"
            aria-selected={activeTab === 'table'}
            aria-controls="eda-panel-table"
            onClick={() => setActiveTab('table')}
          >
            Data table
          </button>
          <button
            type="button"
            role="tab"
            className="eda-tab"
            id="eda-tab-profiles"
            aria-selected={activeTab === 'profiles'}
            aria-controls="eda-panel-profiles"
            onClick={() => setActiveTab('profiles')}
          >
            Column profiles and missingness
          </button>
          <button
            type="button"
            role="tab"
            className="eda-tab"
            id="eda-tab-explore"
            aria-selected={activeTab === 'explore'}
            aria-controls="eda-panel-explore"
            onClick={() => setActiveTab('explore')}
          >
            Explore and slice
          </button>
        </div>
      </div>

      {activeTab === 'table' ? (
        <div
          id="eda-panel-table"
          className="eda-panel"
          role="tabpanel"
          aria-labelledby="eda-tab-table"
        >
          <div className="eda-toolbar">
            <div className="eda-search-wrap">
              <label className="visually-hidden" htmlFor="eda-row-search">Search loaded rows</label>
              <input
                id="eda-row-search"
                className="eda-search-input"
                type="search"
                placeholder="Quick row search across loaded columns…"
                value={globalFilter}
                onChange={(event) => table.setGlobalFilter(event.target.value)}
              />
              {globalFilter ? (
                <button
                  type="button"
                  className="eda-mini-btn"
                  onClick={() => table.setGlobalFilter('')}
                >
                  Clear
                </button>
              ) : null}
            </div>
            <div className="eda-toolbar-controls">
              <label htmlFor="eda-server-sort">Server sort</label>
              <select
                id="eda-server-sort"
                className="eda-select"
                value={previewQuery.sortColumnId ?? ''}
                disabled={previewStatus === 'loading'}
                onChange={(event) => {
                  const nextId = event.target.value || null
                  void onLoadPreview({ offset: 0, sortColumnId: nextId, descending: previewQuery.descending })
                }}
              >
                <option value="">Original order</option>
                {columnCards.map((card) => (
                  <option key={card.columnId} value={card.columnId}>
                    {card.displayName}
                  </option>
                ))}
              </select>
              {previewQuery.sortColumnId ? (
                <button
                  type="button"
                  className="eda-mini-btn"
                  disabled={previewStatus === 'loading'}
                  onClick={() => {
                    void onLoadPreview({
                      offset: 0,
                      sortColumnId: previewQuery.sortColumnId,
                      descending: !previewQuery.descending,
                    })
                  }}
                >
                  {previewQuery.descending ? 'Desc ↓' : 'Asc ↑'}
                </button>
              ) : null}
              <label htmlFor="eda-page-size">Rows/page</label>
              <select
                id="eda-page-size"
                className="eda-select"
                value={pagination.pageSize}
                onChange={(event) => table.setPageSize(Number(event.target.value))}
              >
                {[10, 25, 50, 100].map((size) => (
                  <option key={size} value={size}>{size}</option>
                ))}
              </select>
            </div>
          </div>

          <div className="eda-table-wrap">
            <table className="eda-table">
              <caption className="visually-hidden">
                Interactive data table for {dataset.name}
              </caption>
              <thead>
                {table.getHeaderGroups().map((headerGroup) => (
                  <tr key={headerGroup.id}>
                    {headerGroup.headers.map((header) => {
                      const card = cardById.get(header.column.id)
                      const sorted = header.column.getIsSorted()
                      return (
                        <th key={header.id} scope="col">
                          <button
                            type="button"
                            className="eda-th-button"
                            onClick={header.column.getToggleSortingHandler()}
                            title={card ? `Sort by ${card.displayName} (${card.physicalType})` : 'Sort column'}
                          >
                            <span>
                              {header.isPlaceholder
                                ? null
                                : flexRender(header.column.columnDef.header, header.getContext())}
                            </span>
                            <span aria-hidden="true">
                              {sorted === 'asc' ? '↑' : sorted === 'desc' ? '↓' : '↕'}
                            </span>
                          </button>
                          {card ? (
                            <div className="eda-col-badges">
                              <span
                                className={`eda-badge eda-badge-${card.kind}`}
                                title={`Physical type: ${card.physicalType}`}
                              >
                                {kindShortLabel(card.kind)}
                              </span>
                              <span
                                className={missingBadgeClass(card.missingPct)}
                                title={`${card.missingCount.toLocaleString()} missing of ${card.rowCount.toLocaleString()} rows`}
                              >
                                {card.missingPct === 0 ? '0% null' : `${card.missingPct.toFixed(1)}% null`}
                              </span>
                            </div>
                          ) : null}
                        </th>
                      )
                    })}
                  </tr>
                ))}
              </thead>
              <tbody>
                {visibleRows.length > 0 ? (
                  visibleRows.map((row) => (
                    <tr key={row.id}>
                      {row.getAllCells().map((cell) => (
                        <td key={cell.id}>
                          {flexRender(cell.column.columnDef.cell, cell.getContext())}
                        </td>
                      ))}
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan={Math.max(1, columnCards.length)} className="empty-table">
                      {previewStatus === 'loading'
                        ? 'Loading dataset preview rows…'
                        : 'No rows match the current search filter.'}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          <div className="eda-pagination-bar">
            <span>
              Showing {visibleRows.length} of {filteredRowCount} loaded preview rows
              {preview ? ` (window ${preview.offset + 1}–${preview.offset + preview.rows.length} of ${preview.total.toLocaleString()} total)` : ''}
            </span>
            <div className="eda-pager-group">
              <button
                type="button"
                className="eda-mini-btn"
                onClick={() => table.previousPage()}
                disabled={!table.getCanPreviousPage()}
              >
                Prev page
              </button>
              <span>Page {pagination.pageIndex + 1} / {pageCount}</span>
              <button
                type="button"
                className="eda-mini-btn"
                onClick={() => table.nextPage()}
                disabled={!table.getCanNextPage()}
              >
                Next page
              </button>
              {preview && preview.total > preview.rows.length ? (
                <>
                  <button
                    type="button"
                    className="eda-mini-btn"
                    disabled={!hasServerPrev || previewStatus === 'loading'}
                    onClick={() => {
                      void onLoadPreview({
                        offset: Math.max(0, preview.offset - previewQuery.limit),
                      })
                    }}
                  >
                    Earlier server rows
                  </button>
                  <button
                    type="button"
                    className="eda-mini-btn"
                    disabled={!hasServerMore || previewStatus === 'loading'}
                    onClick={() => {
                      void onLoadPreview({
                        offset: preview.offset + previewQuery.limit,
                      })
                    }}
                  >
                    Next server window
                  </button>
                </>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}

      {activeTab === 'profiles' ? (
        <div
          id="eda-panel-profiles"
          className="eda-panel"
          role="tabpanel"
          aria-labelledby="eda-tab-profiles"
        >
          {profileStatus === 'loading' ? (
            <p className="eda-note">Computing server column profiles…</p>
          ) : null}
          {profileError ? (
            <p className="inline-error" role="alert">
              Server profile unavailable ({profileError}); showing preview-derived summary.
            </p>
          ) : null}

          <div className="eda-summary-strip">
            <div className="eda-summary-tile">
              <span>Rows</span>
              <strong>{totalRows.toLocaleString()}</strong>
            </div>
            <div className="eda-summary-tile">
              <span>Columns</span>
              <strong>{columnCards.length}</strong>
            </div>
            <div className="eda-summary-tile">
              <span>Numeric / Categorical</span>
              <strong>{numericCards.length} / {columnCards.length - numericCards.length}</strong>
            </div>
            <div className="eda-summary-tile">
              <span>Overall Missingness</span>
              <strong>{overallMissingPct.toFixed(1)}%</strong>
            </div>
          </div>

          <div className="eda-chart-card">
            <PlotlyChart
              data={missingnessSpec.data}
              layout={missingnessSpec.layout}
              height={typeof missingnessSpec.layout.height === 'number' ? missingnessSpec.layout.height : 240}
              ariaLabel={missingnessSpec.ariaLabel}
              fallback={<p className="eda-note">{missingnessSpec.ariaLabel}</p>}
            />
          </div>

          <div className="eda-profile-grid">
            {columnCards.map((card) => {
              const distSpec = buildColumnDistributionSpec(card, previewRows)
              return (
                <article key={card.columnId} className="eda-col-card">
                  <div className="eda-col-card-head">
                    <div>
                      <h4>{card.displayName}</h4>
                      <code>{card.columnId}</code>
                    </div>
                    <div className="eda-col-badges">
                      <span className={`eda-badge eda-badge-${card.kind}`}>{card.physicalType}</span>
                      <span className={missingBadgeClass(card.missingPct)}>
                        {card.missingPct.toFixed(1)}% null
                      </span>
                    </div>
                  </div>

                  <dl className="eda-stat-grid">
                    <div>
                      <dt>Count</dt>
                      <dd>{card.nonNullCount.toLocaleString()}</dd>
                    </div>
                    <div>
                      <dt>Null %</dt>
                      <dd>{card.missingPct.toFixed(1)}%</dd>
                    </div>
                    <div>
                      <dt>Distinct</dt>
                      <dd>{card.distinctCount !== null ? card.distinctCount.toLocaleString() : '—'}</dd>
                    </div>
                    {card.kind === 'numeric' ? (
                      <>
                        <div>
                          <dt>Min</dt>
                          <dd>{formatStatValue(card.min)}</dd>
                        </div>
                        <div>
                          <dt>{card.medianSource === 'preview' ? 'Median (prev)' : 'Median'}</dt>
                          <dd>{formatStatValue(card.median)}</dd>
                        </div>
                        <div>
                          <dt>Mean</dt>
                          <dd>{formatStatValue(card.mean)}</dd>
                        </div>
                        <div>
                          <dt>SD</dt>
                          <dd>{formatStatValue(card.stddev)}</dd>
                        </div>
                        <div>
                          <dt>Max</dt>
                          <dd>{formatStatValue(card.max)}</dd>
                        </div>
                      </>
                    ) : (
                      <div>
                        <dt>Top value</dt>
                        <dd title={card.topValues[0]?.value ?? ''}>
                          {card.topValues[0] ? `${card.topValues[0].value} (${card.topValues[0].count})` : '—'}
                        </dd>
                      </div>
                    )}
                  </dl>

                  <div className="eda-mini-chart">
                    <PlotlyChart
                      data={distSpec.data}
                      layout={distSpec.layout}
                      config={{ displayModeBar: false }}
                      height={165}
                      ariaLabel={distSpec.ariaLabel}
                      fallback={<p className="eda-note">{distSpec.ariaLabel}</p>}
                    />
                  </div>
                </article>
              )
            })}
          </div>
        </div>
      ) : null}

      {activeTab === 'explore' ? (
        <div
          id="eda-panel-explore"
          className="eda-panel"
          role="tabpanel"
          aria-labelledby="eda-tab-explore"
        >
          <div className="eda-explore-grid">
            <div className="eda-chart-card">
              <div className="eda-explore-controls">
                <div className="eda-field">
                  <label htmlFor="eda-plot-mode">Plot mode</label>
                  <select
                    id="eda-plot-mode"
                    className="eda-select"
                    value={plotMode}
                    onChange={(event) => setPlotMode(event.target.value === 'splom' ? 'splom' : 'scatter')}
                  >
                    <option value="scatter">Scatter (X vs Y)</option>
                    <option value="splom" disabled={numericCards.length < 2}>
                      Scatter matrix (SPLOM, up to {MAX_SPLOM_COLUMNS} numeric)
                    </option>
                  </select>
                </div>

                {plotMode === 'scatter' ? (
                  <>
                    <div className="eda-field">
                      <label htmlFor="eda-x-col">X axis</label>
                      <select
                        id="eda-x-col"
                        className="eda-select"
                        value={resolvedXId}
                        onChange={(event) => setXColumnId(event.target.value)}
                      >
                        {columnCards.map((card) => (
                          <option key={card.columnId} value={card.columnId}>
                            {card.displayName}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="eda-field">
                      <label htmlFor="eda-y-col">Y axis</label>
                      <select
                        id="eda-y-col"
                        className="eda-select"
                        value={resolvedYId}
                        onChange={(event) => setYColumnId(event.target.value)}
                      >
                        {columnCards.map((card) => (
                          <option key={card.columnId} value={card.columnId}>
                            {card.displayName}
                          </option>
                        ))}
                      </select>
                    </div>
                  </>
                ) : null}

                <div className="eda-field">
                  <label htmlFor="eda-color-col">Color (optional)</label>
                  <select
                    id="eda-color-col"
                    className="eda-select"
                    value={resolvedColorId}
                    onChange={(event) => setColorColumnId(event.target.value)}
                  >
                    <option value="">None</option>
                    {columnCards.map((card) => (
                      <option key={card.columnId} value={card.columnId}>
                        {card.displayName}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {plotMode === 'splom' ? (
                <div>
                  <p className="eda-note">
                    Select 2 to {MAX_SPLOM_COLUMNS} numeric columns ({resolvedSplomIds.length}/{MAX_SPLOM_COLUMNS} selected):
                  </p>
                  <div className="eda-splom-checklist">
                    {numericCards.map((card) => {
                      const checked = resolvedSplomIds.includes(card.columnId)
                      const disabled = !checked && resolvedSplomIds.length >= MAX_SPLOM_COLUMNS
                      return (
                        <label
                          key={card.columnId}
                          className={`eda-chip-check ${checked ? 'checked' : ''}`}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={disabled}
                            onChange={() => toggleSplomColumn(card.columnId)}
                          />
                          <span>{card.displayName}</span>
                        </label>
                      )
                    })}
                  </div>
                </div>
              ) : null}

              {exploreSpec && exploreSpec.data.length > 0 ? (
                <PlotlyChart
                  data={exploreSpec.data}
                  layout={exploreSpec.layout}
                  height={typeof exploreSpec.layout.height === 'number' ? exploreSpec.layout.height : 360}
                  ariaLabel={exploreSpec.ariaLabel}
                  fallback={<p className="eda-note">{exploreSpec.ariaLabel}</p>}
                />
              ) : (
                <p className="eda-note">
                  {plotMode === 'splom'
                    ? 'Select at least 2 numeric columns with preview rows to build a scatter matrix.'
                    : 'Select X and Y columns with preview rows to render a scatter plot.'}
                </p>
              )}
              <p className="eda-note">
                Interactive preview plot over {previewRows.length.toLocaleString()} loaded rows of {totalRows.toLocaleString()} total.
              </p>
            </div>

            <form className="eda-transform-card" onSubmit={(event) => { void submitTransform(event) }}>
              <h4>Filter and slice into derived version</h4>
              <p>
                Create an immutable server-derived dataset version ready for downstream statistical column binding.
              </p>

              <div className="eda-mode-toggle" role="group" aria-label="Transform type">
                <button
                  type="button"
                  className="eda-tab"
                  aria-selected={sliceMode === 'filter'}
                  onClick={() => {
                    setSliceMode('filter')
                    setLocalTransformError(null)
                  }}
                >
                  Filter rows
                </button>
                <button
                  type="button"
                  className="eda-tab"
                  aria-selected={sliceMode === 'select'}
                  onClick={() => {
                    setSliceMode('select')
                    setLocalTransformError(null)
                  }}
                >
                  Select columns
                </button>
              </div>

              {sliceMode === 'filter' ? (
                <>
                  <div className="eda-field">
                    <label htmlFor="eda-filter-col">Column</label>
                    <select
                      id="eda-filter-col"
                      className="eda-select"
                      value={resolvedFilterColumnId}
                      onChange={(event) => {
                        setFilterColumnId(event.target.value)
                        setLocalTransformError(null)
                      }}
                    >
                      {columnCards.map((card) => (
                        <option key={card.columnId} value={card.columnId}>
                          {card.displayName} ({card.kind})
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="eda-field">
                    <label htmlFor="eda-filter-op">Condition</label>
                    <select
                      id="eda-filter-op"
                      className="eda-select"
                      value={filterOperator}
                      onChange={(event) => {
                        setFilterOperator(
                          event.target.value as DatasetFilterComparisonOperator | 'in' | DatasetFilterNullOperator,
                        )
                        setLocalTransformError(null)
                      }}
                    >
                      {FILTER_OPERATORS.map((op) => (
                        <option key={op.value} value={op.value}>
                          {op.label}
                        </option>
                      ))}
                    </select>
                  </div>
                  {filterOperator !== 'is_null' && filterOperator !== 'not_null' ? (
                    <div className="eda-field">
                      <label htmlFor="eda-filter-value">
                        {filterOperator === 'in' ? 'Values (comma-separated)' : 'Value'}
                      </label>
                      <input
                        id="eda-filter-value"
                        className="eda-input"
                        value={filterRawValue}
                        placeholder={filterOperator === 'in' ? 'e.g. A, B' : 'Enter threshold or category'}
                        onChange={(event) => {
                          setFilterRawValue(event.target.value)
                          setLocalTransformError(null)
                        }}
                      />
                    </div>
                  ) : null}
                </>
              ) : (
                <div>
                  <div className="eda-pager-group">
                    <button
                      type="button"
                      className="eda-mini-btn"
                      onClick={() => setSelectedSliceColumns(columnCards.map((card) => card.columnId))}
                    >
                      All
                    </button>
                    <button
                      type="button"
                      className="eda-mini-btn"
                      onClick={() => setSelectedSliceColumns(numericCards.map((card) => card.columnId))}
                      disabled={numericCards.length === 0}
                    >
                      Numeric only
                    </button>
                  </div>
                  <div className="eda-select-checklist">
                    {columnCards.map((card) => {
                      const checked = resolvedSelectIds.includes(card.columnId)
                      return (
                        <label
                          key={card.columnId}
                          className={`eda-chip-check ${checked ? 'checked' : ''}`}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggleSelectSliceColumn(card.columnId)}
                          />
                          <span>{card.displayName}</span>
                        </label>
                      )
                    })}
                  </div>
                </div>
              )}

              {draftTransformPreview.spec ? (
                <pre className="eda-spec-preview">
                  {JSON.stringify(draftTransformPreview.spec, null, 2)}
                </pre>
              ) : null}

              {localTransformError || transformError ? (
                <p className="inline-error" role="alert">
                  {localTransformError ?? transformError}
                </p>
              ) : null}

              <button
                type="submit"
                disabled={transformStatus === 'loading' || !draftTransformPreview.spec}
              >
                {transformStatus === 'loading'
                  ? 'Creating derived version…'
                  : sliceMode === 'filter'
                    ? 'Create filtered version'
                    : 'Create column-subset version'}
              </button>
            </form>
          </div>
        </div>
      ) : null}
    </div>
  )
}
