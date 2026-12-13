import { useState, type RefObject } from 'react'
import type { PlotlyChartHandle } from './PlotlyChart.js'
import {
  ERROR_BAR_MODES,
  EXPORT_DPI_OPTIONS,
  GROUP_STYLES,
  HEATMAP_ORDER_MODES,
  PALETTES,
  PALETTE_IDS,
  SURFACE_MODES,
  getInspectorCapabilities,
  isInspectorModified,
  sanitizeExportFilename,
  type ErrorBarMode,
  type ExportDpiScale,
  type FigureInspectorState,
  type GroupStyle,
  type HeatmapOrderMode,
  type PaletteId,
  type ScaleMode,
  type SurfaceMode,
} from './figureInspector.js'

export type FigureInspectorProps = {
  panelKind: string
  state: FigureInspectorState
  baseline: FigureInspectorState
  savedState?: FigureInspectorState
  onChange: (next: FigureInspectorState) => void
  onReset: () => void
  onSave?: () => Promise<void> | void
  saving?: boolean
  saveStatus?: string | null
  chartRef: RefObject<PlotlyChartHandle | null>
  open: boolean
  onToggleOpen: () => void
  usesWebGL?: boolean
  warnings?: readonly string[]
}

function downloadJsonBlob(filename: string, payload: string): void {
  if (typeof document === 'undefined' || typeof URL === 'undefined' || typeof Blob === 'undefined') return
  const blob = new Blob([payload], { type: 'application/json;charset=utf-8' })
  const href = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = href
  anchor.download = filename.endsWith('.json') ? filename : `${filename}.plotly.json`
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(href)
}

export function FigureInspector({
  panelKind,
  state,
  baseline,
  savedState,
  onChange,
  onReset,
  onSave,
  saving = false,
  saveStatus = null,
  chartRef,
  open,
  onToggleOpen,
  usesWebGL = false,
  warnings = [],
}: FigureInspectorProps) {
  const [exportStatus, setExportStatus] = useState<string | null>(null)
  const [exporting, setExporting] = useState<'svg' | 'png' | 'json' | null>(null)
  const capabilities = getInspectorCapabilities(panelKind)
  const modified = isInspectorModified(state, baseline)
  const hasUnsavedChanges = savedState ? isInspectorModified(state, savedState) : modified
  const activePalette = PALETTES[state.palette] ?? PALETTES['okabe-ito']
  const dpiNumber = EXPORT_DPI_OPTIONS.find((opt) => opt.value === state.exportDpi)?.dpi ?? 300

  const update = (patch: Partial<FigureInspectorState>) => {
    onChange({ ...state, ...patch })
  }

  const handleExportSvg = async () => {
    if (!chartRef.current) return
    setExporting('svg')
    setExportStatus(null)
    try {
      await chartRef.current.downloadSvg(sanitizeExportFilename(state.title))
      setExportStatus('SVG exported')
    } catch (err: unknown) {
      setExportStatus(err instanceof Error ? err.message : 'SVG export failed')
    } finally {
      setExporting(null)
    }
  }

  const handleExportPng = async () => {
    if (!chartRef.current) return
    setExporting('png')
    setExportStatus(null)
    try {
      await chartRef.current.downloadPng(
        `${sanitizeExportFilename(state.title)}-${dpiNumber}dpi`,
        state.exportDpi,
      )
      setExportStatus(`${dpiNumber}-DPI PNG exported`)
    } catch (err: unknown) {
      setExportStatus(err instanceof Error ? err.message : 'PNG export failed')
    } finally {
      setExporting(null)
    }
  }

  const handleExportJson = () => {
    if (!chartRef.current) return
    setExporting('json')
    setExportStatus(null)
    try {
      const serialized = chartRef.current.exportPlotlyJson()
      downloadJsonBlob(sanitizeExportFilename(state.title), serialized)
      setExportStatus('Plotly JSON exported')
    } catch (err: unknown) {
      setExportStatus(err instanceof Error ? err.message : 'JSON export failed')
    } finally {
      setExporting(null)
    }
  }

  return (
    <div className={open ? 'figure-inspector open' : 'figure-inspector'}>
      <div className='figure-inspector-bar'>
        <div className='figure-inspector-bar-left'>
          <button
            type='button'
            className={open ? 'inspector-toggle-button active' : 'inspector-toggle-button'}
            aria-expanded={open}
            onClick={onToggleOpen}
          >
            {open ? 'Hide inspector' : 'Figure inspector'}
          </button>
          {modified ? <span className='inspector-badge modified'>Customized</span> : null}
          {onSave && hasUnsavedChanges ? (
            <button
              type='button'
              className='inspector-save-btn'
              disabled={saving}
              onClick={() => void onSave()}
            >
              {saving ? 'Saving…' : 'Save chart settings'}
            </button>
          ) : null}
          {usesWebGL ? <span className='inspector-badge webgl'>WebGL</span> : null}
          {saveStatus ? <span className='inspector-status' role='status'>{saveStatus}</span> : null}
          {exportStatus ? <span className='inspector-status' role='status'>{exportStatus}</span> : null}
        </div>
        <div className='figure-inspector-exports' role='group' aria-label='Figure export actions'>
          <button
            type='button'
            className='inspector-export-btn'
            disabled={exporting !== null}
            onClick={() => void handleExportSvg()}
          >
            Export SVG
          </button>
          <button
            type='button'
            className='inspector-export-btn'
            disabled={exporting !== null}
            onClick={() => void handleExportPng()}
          >
            {`Export ${dpiNumber}-DPI PNG`}
          </button>
          <button
            type='button'
            className='inspector-export-btn'
            disabled={exporting !== null}
            onClick={handleExportJson}
          >
            Export Plotly JSON
          </button>
        </div>
      </div>

      {open ? (
        <div className='figure-inspector-drawer' role='region' aria-label='Figure customization controls'>
          <div className='inspector-section'>
            <span className='inspector-section-title'>Labels and Typography</span>
            <div className='inspector-grid'>
              <label className='inspector-field'>
                <span>Title</span>
                <input
                  type='text'
                  value={state.title}
                  onChange={(e) => update({ title: e.target.value })}
                />
              </label>
              <label className='inspector-field'>
                <span>Subtitle</span>
                <input
                  type='text'
                  value={state.subtitle}
                  placeholder='Optional subtitle'
                  onChange={(e) => update({ subtitle: e.target.value })}
                />
              </label>
              <label className='inspector-field inspector-field-wide'>
                <span>Figure caption</span>
                <input
                  type='text'
                  value={state.caption}
                  placeholder='Optional saved caption shown below this figure'
                  maxLength={2000}
                  onChange={(e) => update({ caption: e.target.value })}
                />
              </label>
              <label className='inspector-field'>
                <span>X-axis label</span>
                <input
                  type='text'
                  value={state.xLabel}
                  onChange={(e) => update({ xLabel: e.target.value })}
                />
              </label>
              <label className='inspector-field'>
                <span>Y-axis label</span>
                <input
                  type='text'
                  value={state.yLabel}
                  onChange={(e) => update({ yLabel: e.target.value })}
                />
              </label>
              <label className='inspector-field'>
                <span>Font size ({state.fontSize}px)</span>
                <input
                  type='range'
                  min={10}
                  max={18}
                  step={1}
                  value={state.fontSize}
                  onChange={(e) => update({ fontSize: Number(e.target.value) })}
                />
              </label>
            </div>
          </div>

          <div className='inspector-section'>
            <span className='inspector-section-title'>Appearance and Geometry</span>
            <div className='inspector-grid'>
              <label className='inspector-field'>
                <span>Colorblind-safe palette</span>
                <select
                  value={state.palette}
                  onChange={(e) => update({ palette: e.target.value as PaletteId })}
                >
                  {PALETTE_IDS.map((id) => (
                    <option key={id} value={id}>{PALETTES[id].label}</option>
                  ))}
                </select>
                <span className='inspector-swatches' aria-hidden='true'>
                  {activePalette.colors.slice(0, 6).map((hex, idx) => (
                    <i key={`${activePalette.id}-${idx}`} style={{ backgroundColor: hex }} />
                  ))}
                </span>
              </label>

              {capabilities.supportsXScale ? (
                <label className='inspector-field'>
                  <span>X scale</span>
                  <select
                    value={state.xScale}
                    onChange={(e) => update({ xScale: e.target.value as ScaleMode })}
                  >
                    <option value='linear'>Linear</option>
                    <option value='log'>Log10</option>
                  </select>
                </label>
              ) : null}

              {capabilities.supportsYScale ? (
                <label className='inspector-field'>
                  <span>Y scale</span>
                  <select
                    value={state.yScale}
                    onChange={(e) => update({ yScale: e.target.value as ScaleMode })}
                  >
                    <option value='linear'>Linear</option>
                    <option value='log'>Log10</option>
                  </select>
                </label>
              ) : null}

              {capabilities.supportsBins ? (
                <label className='inspector-field'>
                  <span>Histogram bins</span>
                  <input
                    type='number'
                    min={2}
                    max={100}
                    step={1}
                    placeholder='Auto'
                    value={state.binCount ?? ''}
                    onChange={(e) => {
                      const raw = e.target.value.trim()
                      if (!raw) {
                        update({ binCount: null })
                        return
                      }
                      const parsed = Number(raw)
                      if (Number.isFinite(parsed) && parsed >= 2) {
                        update({ binCount: Math.min(200, Math.round(parsed)) })
                      }
                    }}
                  />
                </label>
              ) : null}

              {capabilities.supportsGroupStyle ? (
                <label className='inspector-field'>
                  <span>Group style</span>
                  <select
                    value={state.groupStyle}
                    onChange={(e) => update({ groupStyle: e.target.value as GroupStyle })}
                  >
                    {GROUP_STYLES.map((opt) => (
                      <option key={opt.value} value={opt.value}>{opt.label}</option>
                    ))}
                  </select>
                </label>
              ) : null}

              {capabilities.supportsErrorBarMode ? (
                <label className='inspector-field'>
                  <span>Error bars</span>
                  <select
                    value={state.errorBarMode}
                    onChange={(e) => update({ errorBarMode: e.target.value as ErrorBarMode })}
                  >
                    {ERROR_BAR_MODES.map((opt) => (
                      <option key={opt.value} value={opt.value}>{opt.label}</option>
                    ))}
                  </select>
                </label>
              ) : null}

              {capabilities.supportsSurfaceMode ? (
                <label className='inspector-field'>
                  <span>Surface view</span>
                  <select
                    value={state.surfaceMode}
                    onChange={(e) => update({ surfaceMode: e.target.value as SurfaceMode })}
                  >
                    {SURFACE_MODES.map((opt) => (
                      <option key={opt.value} value={opt.value}>{opt.label}</option>
                    ))}
                  </select>
                </label>
              ) : null}

              {capabilities.supportsHeatmapOrder ? (
                <label className='inspector-field'>
                  <span>Matrix ordering</span>
                  <select
                    value={state.heatmapOrder}
                    onChange={(e) => update({ heatmapOrder: e.target.value as HeatmapOrderMode })}
                  >
                    {HEATMAP_ORDER_MODES.map((opt) => (
                      <option key={opt.value} value={opt.value}>{opt.label}</option>
                    ))}
                  </select>
                </label>
              ) : null}

              <label className='inspector-field'>
                <span>PNG export DPI</span>
                <select
                  value={state.exportDpi}
                  onChange={(e) => update({ exportDpi: Number(e.target.value) as ExportDpiScale })}
                >
                  {EXPORT_DPI_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>{opt.label}</option>
                  ))}
                </select>
              </label>

              {capabilities.supportsSignificanceBrackets ? (
                <label className='inspector-checkbox'>
                  <input
                    type='checkbox'
                    checked={state.showSignificanceBrackets}
                    onChange={(e) => update({ showSignificanceBrackets: e.target.checked })}
                  />
                  <span>Show significance brackets</span>
                </label>
              ) : null}
            </div>
          </div>

          <div className='inspector-footer'>
            {onSave ? (
              <button
                type='button'
                className='inspector-save-btn'
                disabled={saving || !hasUnsavedChanges}
                onClick={() => void onSave()}
              >
                {saving ? 'Saving…' : 'Save chart settings'}
              </button>
            ) : null}
            <button
              type='button'
              className='inspector-reset-btn'
              disabled={!modified}
              onClick={onReset}
            >
              Reset to defaults
            </button>
          </div>
        </div>
      ) : null}

      {warnings.length > 0 ? (
        <div className='plotly-warning-banner' role='note'>
          {warnings.join(' ')}
        </div>
      ) : null}
    </div>
  )
}
