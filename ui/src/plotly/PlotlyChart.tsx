import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from 'react'
import type { Config, Data, Layout } from 'plotly.js'

export type PlotlyChartHandle = {
  downloadSvg: (filename: string, width?: number, height?: number) => Promise<void>
  downloadPng: (filename: string, scale?: number, width?: number, height?: number) => Promise<void>
  exportPlotlyJson: () => string
}

export type PlotlyChartProps = {
  data: Data[]
  layout: Partial<Layout>
  config?: Partial<Config>
  className?: string
  ariaLabel?: string
  height?: number
  fallback?: React.ReactNode
}

type PlotlyModule = {
  react: (root: HTMLElement, data: Data[], layout?: Partial<Layout>, config?: Partial<Config>) => Promise<unknown>
  purge: (root: HTMLElement) => void
  Plots?: { resize?: (root: HTMLElement) => void }
  downloadImage: (root: HTMLElement, opts: Record<string, unknown>) => Promise<string>
}

type ThemeTokens = {
  bg: string
  paper: string
  text: string
  muted: string
  grid: string
  border: string
  hoverBg: string
  hoverText: string
}

let plotlyPromise: Promise<PlotlyModule> | null = null

async function loadPlotly(): Promise<PlotlyModule> {
  if (!plotlyPromise) {
    plotlyPromise = import('plotly.js-dist-min').then((mod) => {
      const resolved = (mod as { default?: PlotlyModule }).default ?? (mod as unknown as PlotlyModule)
      return resolved
    })
  }
  return plotlyPromise
}

function readThemeTokens(): ThemeTokens {
  if (typeof window === 'undefined' || typeof document === 'undefined') {
    return {
      bg: 'rgba(0,0,0,0)',
      paper: 'rgba(0,0,0,0)',
      text: '#e2e8f0',
      muted: '#94a3b8',
      grid: 'rgba(148,163,184,0.18)',
      border: 'rgba(148,163,184,0.35)',
      hoverBg: '#0f172a',
      hoverText: '#f8fafc',
    }
  }
  const root = document.documentElement
  const style = window.getComputedStyle(root)
  const pick = (names: string[], fallback: string): string => {
    for (const name of names) {
      const value = style.getPropertyValue(name).trim()
      if (value) return value
    }
    return fallback
  }
  const text = pick(['--text-primary', '--ink'], '#1e293b')
  const muted = pick(['--text-secondary', '--text-muted', '--muted'], '#64748b')
  const grid = pick(['--border-primary', '--border-subtle'], 'rgba(148, 163, 184, 0.22)')
  const border = pick(['--border-secondary', '--border-color', '--border-primary'], 'rgba(148, 163, 184, 0.38)')
  const hoverBg = pick(['--bg-secondary', '--card-bg'], '#0f172a')
  return {
    bg: 'rgba(0,0,0,0)',
    paper: 'rgba(0,0,0,0)',
    text,
    muted,
    grid,
    border,
    hoverBg,
    hoverText: text,
  }
}

function mergeThemedLayout(layout: Partial<Layout>, height: number, tokens: ThemeTokens): Partial<Layout> {
  const effectiveHeight = typeof layout.height === 'number' && Number.isFinite(layout.height) ? layout.height : height
  const baseFont = {
    color: tokens.text,
    family: 'Inter, system-ui, -apple-system, sans-serif',
    size: 12,
  }
  const rawLayout = layout as Record<string, unknown>
  const hasSceneOnly = Boolean(rawLayout.scene) && !rawLayout.xaxis && !rawLayout.yaxis

  const merged: Record<string, unknown> = {
    autosize: true,
    paper_bgcolor: tokens.paper,
    plot_bgcolor: tokens.bg,
    ...rawLayout,
    height: effectiveHeight,
    font: {
      ...baseFont,
      ...(layout.font ?? {}),
      color: layout.font?.color ?? tokens.text,
    },
    margin: {
      l: 60,
      r: 26,
      t: 48,
      b: 54,
      ...(layout.margin ?? {}),
    },
    hoverlabel: {
      bgcolor: tokens.hoverBg,
      bordercolor: tokens.border,
      font: { color: tokens.hoverText, size: layout.font?.size ?? 12 },
      ...(layout.hoverlabel ?? {}),
    },
    legend: layout.legend
      ? {
          bgcolor: 'rgba(0,0,0,0)',
          font: { color: tokens.text, size: Math.max(10, (layout.font?.size ?? 12) - 1) },
          ...layout.legend,
        }
      : undefined,
  }

  if (!hasSceneOnly) {
    merged.xaxis = {
      gridcolor: tokens.grid,
      zerolinecolor: tokens.border,
      linecolor: tokens.border,
      tickfont: { color: tokens.muted },
      ...(layout.xaxis ?? {}),
    }
    merged.yaxis = {
      gridcolor: tokens.grid,
      zerolinecolor: tokens.border,
      linecolor: tokens.border,
      tickfont: { color: tokens.muted },
      ...(layout.yaxis ?? {}),
    }
  }

  for (const key of Object.keys(rawLayout)) {
    if (/^[xy]axis[2-9][0-9]*$/.test(key) && rawLayout[key] && typeof rawLayout[key] === 'object') {
      merged[key] = {
        gridcolor: tokens.grid,
        zerolinecolor: tokens.border,
        linecolor: tokens.border,
        tickfont: { color: tokens.muted },
        ...(rawLayout[key] as Record<string, unknown>),
      }
    }
  }

  if (rawLayout.scene && typeof rawLayout.scene === 'object') {
    const scene = rawLayout.scene as Record<string, unknown>
    const themeSceneAxis = (axis: unknown) => ({
      gridcolor: tokens.grid,
      zerolinecolor: tokens.border,
      linecolor: tokens.border,
      backgroundcolor: 'rgba(0,0,0,0)',
      showbackground: false,
      ...(axis && typeof axis === 'object' ? (axis as Record<string, unknown>) : {}),
    })
    merged.scene = {
      ...scene,
      bgcolor: 'rgba(0,0,0,0)',
      xaxis: themeSceneAxis(scene.xaxis),
      yaxis: themeSceneAxis(scene.yaxis),
      zaxis: themeSceneAxis(scene.zaxis),
    }
  }

  return merged as Partial<Layout>
}

export const PlotlyChart = forwardRef<PlotlyChartHandle, PlotlyChartProps>(function PlotlyChart(
  { data, layout, config, className, ariaLabel, height = 380, fallback },
  ref,
) {
  const hostRef = useRef<HTMLDivElement | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [themeRevision, setThemeRevision] = useState(0)
  const effectiveHeight = typeof layout.height === 'number' && Number.isFinite(layout.height) ? layout.height : height

  useEffect(() => {
    if (typeof document === 'undefined' || typeof MutationObserver === 'undefined') return
    const obs = new MutationObserver(() => setThemeRevision((v) => v + 1))
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'class', 'style'] })
    return () => obs.disconnect()
  }, [])

  useEffect(() => {
    if (typeof window === 'undefined') return
    const node = hostRef.current
    if (!node) return
    let active = true
    let resizeObserver: ResizeObserver | null = null

    void loadPlotly()
      .then(async (Plotly) => {
        if (!active || !hostRef.current) return
        const tokens = readThemeTokens()
        const mergedLayout = mergeThemedLayout(layout, effectiveHeight, tokens)
        const mergedConfig: Partial<Config> = {
          responsive: true,
          displaylogo: false,
          modeBarButtonsToRemove: ['sendDataToCloud'],
          toImageButtonOptions: { format: 'png', scale: 3, filename: 'bms-stats-figure' },
          ...config,
        }
        await Plotly.react(hostRef.current, data, mergedLayout, mergedConfig)
        if (active) setLoadError(null)
        if (typeof ResizeObserver !== 'undefined' && hostRef.current) {
          resizeObserver = new ResizeObserver(() => {
            if (hostRef.current && Plotly.Plots?.resize) Plotly.Plots.resize(hostRef.current)
          })
          resizeObserver.observe(hostRef.current)
        }
      })
      .catch((err: unknown) => {
        if (active) setLoadError(err instanceof Error ? err.message : 'Plotly failed to load')
      })

    return () => {
      active = false
      resizeObserver?.disconnect()
    }
  }, [data, layout, config, effectiveHeight, themeRevision])

  useEffect(() => {
    return () => {
      const node = hostRef.current
      if (!node || !plotlyPromise) return
      void plotlyPromise.then((Plotly) => Plotly.purge(node)).catch(() => undefined)
    }
  }, [])

  useImperativeHandle(ref, () => ({
    async downloadSvg(filename: string, width = 1200, heightPx = 760) {
      const node = hostRef.current
      if (!node) return
      const Plotly = await loadPlotly()
      await Plotly.downloadImage(node, { format: 'svg', filename, width, height: heightPx })
    },
    async downloadPng(filename: string, scale = 3, width = 1200, heightPx = 760) {
      const node = hostRef.current
      if (!node) return
      const Plotly = await loadPlotly()
      await Plotly.downloadImage(node, { format: 'png', filename, width, height: heightPx, scale })
    },
    exportPlotlyJson() {
      return JSON.stringify({ data, layout }, null, 2)
    },
  }), [data, layout])

  if (typeof window === 'undefined' || loadError) {
    return (
      <div
        className={className ? 'plotly-chart-fallback ' + className : 'plotly-chart-fallback'}
        data-plotly-traces={data.length}
        aria-label={ariaLabel}
      >
        {fallback ?? null}
      </div>
    )
  }

  return (
    <div
      ref={hostRef}
      className={className ? 'plotly-chart-host ' + className : 'plotly-chart-host'}
      style={{ width: '100%', minHeight: effectiveHeight }}
      role='img'
      aria-label={ariaLabel ?? 'Interactive statistical chart'}
      data-plotly-traces={data.length}
    />
  )
})
