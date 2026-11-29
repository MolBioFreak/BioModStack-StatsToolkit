import assert from 'node:assert/strict'
import test from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import { buildVisualization } from '../node_modules/.tmp/status-tests/analysisWorkbench.js'
import { ScientificVisualization } from '../node_modules/.tmp/status-tests/ScientificVisualization.js'
import { FigureInspector } from '../node_modules/.tmp/status-tests/plotly/FigureInspector.js'
import {
  PALETTE_IDS,
  computeGroupSummary,
  defaultInspectorState,
  formatPValue,
  getInspectorCapabilities,
  isInspectorModified,
  mergeInspectorState,
  significanceStars,
  tCritical95,
} from '../node_modules/.tmp/status-tests/plotly/figureInspector.js'
import {
  GRAPHICAL_PANEL_KINDS,
  WEBGL_POINT_THRESHOLD,
  panelToPlotly,
  rebinHistogram,
  seriateCorrelationOrder,
} from '../node_modules/.tmp/status-tests/plotly/panelToPlotly.js'

function assertNoNonFiniteNumbers(value, path = 'root') {
  if (typeof value === 'number') {
    assert.ok(Number.isFinite(value), `Non-finite number (${value}) at ${path}`)
    return
  }
  if (Array.isArray(value)) {
    for (let i = 0; i < value.length; i += 1) {
      assertNoNonFiniteNumbers(value[i], `${path}[${i}]`)
    }
    return
  }
  if (value !== null && typeof value === 'object') {
    for (const [key, nested] of Object.entries(value)) {
      assertNoNonFiniteNumbers(nested, `${path}.${key}`)
    }
  }
}

function assertTracesHaveTooltips(spec, label) {
  assert.ok(Array.isArray(spec.data) && spec.data.length > 0, `${label} must produce at least one trace`)
  const interactiveTraces = spec.data.filter((trace) => trace.hoverinfo !== 'skip')
  assert.ok(interactiveTraces.length > 0, `${label} must have interactive traces`)
  for (const trace of interactiveTraces) {
    assert.ok(
      typeof trace.hovertemplate === 'string' && trace.hovertemplate.length > 0,
      `${label} trace (${String(trace.name ?? trace.type)}) missing hovertemplate`,
    )
  }
}

function buildAll24Panels() {
  return [
    {
      kind: 'distribution',
      title: 'Observed distributions',
      purpose: 'Compare group spread and central tendency across conditions.',
      xLabel: 'Binding affinity (nM)',
      p_value: 0.0042,
      groups: [
        { label: 'Control', values: [10.1, 10.8, 11.2, 9.9, 10.5], mean: 10.5 },
        { label: 'Treated', values: [14.2, 15.1, 13.8, 14.9, 15.5], mean: 14.7 },
      ],
      referenceLines: [{ value: 12, label: 'Target' }],
    },
    {
      kind: 'comparison',
      title: 'Group mean comparison',
      purpose: 'Contrast estimated group means against reference baseline.',
      yLabel: 'Estimated mean',
      reference: 10,
      p_value: 0.018,
      bars: [
        { label: 'Control', value: 10.5, sd: 0.52, sem: 0.23 },
        { label: 'Treated', value: 14.7, sd: 0.68, sem: 0.30 },
      ],
    },
    {
      kind: 'paired-lines',
      title: 'Within-pair change',
      purpose: 'Connect matched before and after observations by subject.',
      yLabel: 'Response',
      p_value: 0.0008,
      pairs: [
        { index: 1, before: 10, after: 12.5 },
        { index: 2, before: 11, after: 13.2 },
        { index: 3, before: 9.5, after: 11.8 },
      ],
    },
    {
      kind: 'design-matrix',
      title: 'Coded design matrix',
      purpose: 'Display coded factor settings across planned DOE runs.',
      factorNames: ['Temp', 'pH'],
      matrix: [[-1, -1], [-1, 1], [1, -1], [1, 1], [0, 0]],
    },
    {
      kind: 'capability-strip',
      title: 'Process capability strip',
      purpose: 'Locate process measurements within LSL and USL.',
      xLabel: 'Purity (%)',
      lower: 92,
      upper: 98,
      target: 95,
      mean: 95.1,
      values: [91.5, 94.2, 95.0, 95.6, 96.2, 98.4],
    },
    {
      kind: 'surface-map',
      title: 'Response surface map',
      purpose: 'Map quadratic response predictions across coded factors.',
      xLabel: 'Temp (coded)',
      yLabel: 'pH (coded)',
      xFactor: 'Temp',
      yFactor: 'pH',
      responseLabel: 'Yield',
      cells: [
        { x: -1, y: -1, value: 4.0 }, { x: 0, y: -1, value: 6.2 }, { x: 1, y: -1, value: 5.0 },
        { x: -1, y: 0, value: 6.1 }, { x: 0, y: 0, value: 8.8 }, { x: 1, y: 0, value: 7.4 },
        { x: -1, y: 1, value: 5.2 }, { x: 0, y: 1, value: 7.1 }, { x: 1, y: 1, value: 6.0 },
      ],
      observed: [{ x: -1, y: -1, value: 4.1 }, { x: 0, y: 0, value: 8.9 }, { x: 1, y: 1, value: 5.9 }],
      stationaryPoint: { Temp: 0.1, pH: 0.05 },
      stationaryPointStatus: 'maximum_inside_region',
    },
    {
      kind: 'coefficient-bars',
      title: 'Model coefficient estimates',
      purpose: 'Evaluate signed regression effects and statistical significance.',
      xLabel: 'Coefficient (beta)',
      bars: [
        { label: 'Intercept', value: 2.1, pValue: 0.001, significant: true, ci_low: 1.5, ci_high: 2.7 },
        { label: 'Dose', value: -0.85, pValue: 0.02, significant: true, ci_low: -1.4, ci_high: -0.3 },
        { label: 'Batch', value: 0.12, pValue: 0.45, significant: false, ci_low: -0.2, ci_high: 0.44 },
      ],
    },
    {
      kind: 'histogram-grid',
      title: 'Column histograms',
      purpose: 'Inspect server-binned column distributions simultaneously.',
      histograms: [
        { label: 'Score A', edges: [0, 2, 4, 6, 8], counts: [5, 14, 18, 7], mean: 4.1, median: 4.0 },
        { label: 'Score B', edges: [10, 20, 30, 40], counts: [8, 22, 10], mean: 25.5, median: 25.0 },
      ],
    },
    {
      kind: 'dual-histogram',
      title: 'Overlaid distribution histograms',
      purpose: 'Compare Sample A and Sample B counts on shared bin edges.',
      edges: [0, 1, 2, 3, 4, 5],
      countsA: [2, 8, 16, 9, 3],
      countsB: [1, 4, 10, 15, 8],
      labelA: 'Baseline',
      labelB: 'Variant',
      xLabel: 'Activity',
      yLabel: 'Count',
    },
    {
      kind: 'correlation-heatmap',
      title: 'Pairwise correlation heatmap',
      purpose: 'Color-code signed correlations and adjusted significance.',
      keys: ['A', 'C', 'B', 'D'],
      matrix: [
        [1.0, 0.05, 0.94, -0.10],
        [0.05, 1.0, 0.02, 0.91],
        [0.94, 0.02, 1.0, -0.08],
        [-0.10, 0.91, -0.08, 1.0],
      ],
      pMatrix: [
        [0, 0.72, 0.0002, 0.55],
        [0.72, 0, 0.89, 0.0005],
        [0.0002, 0.89, 0, 0.62],
        [0.55, 0.0005, 0.62, 0],
      ],
      alpha: 0.05,
    },
    {
      kind: 'range-intervals',
      title: 'Forest confidence intervals',
      purpose: 'Display effect estimates and confidence intervals against null.',
      xLabel: 'Log-odds (beta)',
      reference: 0,
      referenceLabel: 'Null (0)',
      items: [
        { label: 'Feature 1', estimate: 1.25, low: 0.6, high: 1.9, significant: true, badge: 'OR 3.49' },
        { label: 'Feature 2', estimate: -0.15, low: -0.7, high: 0.4, significant: false, badge: 'OR 0.86' },
      ],
    },
    {
      kind: 'bar-chart',
      title: 'Observed vs expected hits',
      purpose: 'Contrast observed enrichment counts with null expectation.',
      yLabel: 'Hit count',
      bars: [
        { label: 'Observed', value: 18, tone: 'accent', detail: '36.0%' },
        { label: 'Expected', value: 6.5, tone: 'secondary', detail: '13.0%' },
      ],
    },
    {
      kind: 'cluster-scatter',
      title: 'MDS embedding by cluster',
      purpose: 'Evaluate cluster cohesion and representative medoids.',
      xLabel: 'MDS 1 (72%)',
      yLabel: 'MDS 2 (18%)',
      points: [
        { x: -1.2, y: 0.2, group: 'Cluster 1', isMedoid: true, label: 'Item 0' },
        { x: -1.0, y: 0.1, group: 'Cluster 1', isMedoid: false, label: 'Item 1' },
        { x: 1.5, y: -0.2, group: 'Cluster 2', isMedoid: true, label: 'Item 2' },
        { x: 0.1, y: 1.9, group: 'Noise', isMedoid: false, label: 'Item 3' },
      ],
    },
    {
      kind: 'scree-chart',
      title: 'PCA scree plot',
      purpose: 'Inspect explained and cumulative variance by principal component.',
      components: [
        { label: 'PC1', ratio: 0.62, cumulative: 0.62, singularValue: 8.2 },
        { label: 'PC2', ratio: 0.25, cumulative: 0.87, singularValue: 5.1 },
        { label: 'PC3', ratio: 0.13, cumulative: 1.0, singularValue: 3.7 },
      ],
    },
    {
      kind: 'block-sem',
      title: 'Flyvbjerg-Petersen block SEM',
      purpose: 'Diagnose correlated error convergence across block sizes.',
      xLabel: 'Block size',
      yLabel: 'Block SEM',
      naiveSem: 0.011,
      points: [
        { x: 1, y: 0.011, err: 0.002, nBlocks: 16 },
        { x: 2, y: 0.015, err: 0.003, nBlocks: 8 },
        { x: 4, y: 0.016, err: 0.004, nBlocks: 4 },
      ],
    },
    {
      kind: 'acf-bars',
      title: 'Autocorrelation function',
      purpose: 'Assess lag dependence against white-noise bounds.',
      xLabel: 'Lag',
      yLabel: 'Autocorrelation',
      bound: 0.24,
      lags: [
        { lag: 0, value: 1.0 },
        { lag: 1, value: 0.58 },
        { lag: 2, value: -0.22 },
        { lag: 3, value: 0.08 },
      ],
    },
    {
      kind: 'roc-curve',
      title: 'ROC curve',
      purpose: 'Evaluate ranking discrimination across score thresholds.',
      xLabel: 'FPR',
      yLabel: 'TPR',
      aucLabel: 'ROC-AUC 0.94',
      points: [
        { x: 0, y: 0, threshold: 1 },
        { x: 0.2, y: 0.85, threshold: 0.6 },
        { x: 1, y: 1, threshold: 0 },
      ],
    },
    {
      kind: 'pr-curve',
      title: 'Precision-recall curve',
      purpose: 'Track screening precision across recall against base rate.',
      xLabel: 'Recall',
      yLabel: 'Precision',
      baseRate: 0.25,
      aucLabel: 'PR-AUC 0.88',
      points: [
        { x: 0, y: 1, threshold: 1 },
        { x: 0.6, y: 0.88, threshold: 0.5 },
        { x: 1, y: 0.25, threshold: 0 },
      ],
    },
    {
      kind: 'pareto-scatter',
      title: 'Pareto frontier',
      purpose: 'Highlight non-dominated candidates in 2D objective space.',
      xLabel: 'ddG (min)',
      yLabel: 'ipTM (max)',
      frontierPoints: [{ x: -12, y: 0.84, index: 1 }, { x: -10, y: 0.92, index: 2 }],
      dominatedPoints: [{ x: -8, y: 0.71, index: 3 }, { x: -7, y: 0.65, index: 4 }],
    },
    {
      kind: 'scatter-fit',
      title: 'Observed with linear fit',
      purpose: 'Check linear model alignment against raw observations.',
      xLabel: 'Concentration',
      yLabel: 'Signal',
      observed: [{ x: 1, y: 3.1 }, { x: 2, y: 5.0 }, { x: 3, y: 7.2 }],
      fitted: [{ x: 1, y: 3.0 }, { x: 2, y: 5.1 }, { x: 3, y: 7.2 }],
    },
    {
      kind: 'residuals',
      title: 'Residuals vs fitted',
      purpose: 'Inspect model residuals for structure or heteroscedasticity.',
      xLabel: 'Fitted',
      yLabel: 'Residual',
      points: [
        { x: 3.0, y: 0.1, index: 1 },
        { x: 5.1, y: -0.1, index: 2 },
        { x: 7.2, y: 0.0, index: 3, flagged: true },
      ],
      referenceLines: [{ axis: 'y', value: 0, label: 'Zero residual' }],
    },
    {
      kind: 'control-chart',
      title: 'Individuals control chart',
      purpose: 'Monitor process stability and flag out-of-control points.',
      xLabel: 'Run',
      yLabel: 'Value',
      points: [
        { x: 1, y: 10.0, flagged: false },
        { x: 2, y: 10.6, flagged: false },
        { x: 3, y: 14.2, flagged: true },
      ],
      referenceLines: [
        { axis: 'y', value: 13, label: 'UCL' },
        { axis: 'y', value: 10.5, label: 'Center' },
        { axis: 'y', value: 8, label: 'LCL' },
      ],
    },
    {
      kind: 'factor-space',
      title: 'Factor space coverage',
      purpose: 'Verify experimental coverage and center-point replication.',
      xLabel: 'Factor A',
      yLabel: 'Factor B',
      points: [
        { x: -1, y: -1, run: 1 },
        { x: 1, y: 1, run: 2 },
        { x: 0, y: 0, run: 3 },
        { x: 0, y: 0, run: 4 },
      ],
    },
    {
      kind: 'observed-fitted',
      title: 'Observed vs fitted',
      purpose: 'Check predictive agreement relative to identity diagonal.',
      xLabel: 'Observed',
      yLabel: 'Fitted',
      points: [
        { observed: 3.5, fitted: 3.4, run: 1 },
        { observed: 5.2, fitted: 5.3, run: 2 },
        { observed: 7.9, fitted: 7.8, run: 3 },
      ],
    },
  ]
}

test('all 24 graphical panel kinds map cleanly to Plotly with tooltips and zero NaN/Infinity', () => {
  const panels = buildAll24Panels()
  assert.equal(GRAPHICAL_PANEL_KINDS.length, 24)
  assert.deepEqual(
    new Set(panels.map((p) => p.kind)),
    new Set(GRAPHICAL_PANEL_KINDS),
  )

  for (const panel of panels) {
    const spec = panelToPlotly(panel)
    assertTracesHaveTooltips(spec, panel.kind)
    assertNoNonFiniteNumbers(spec.data, `${panel.kind}.data`)
    assertNoNonFiniteNumbers(spec.layout, `${panel.kind}.layout`)
    assertNoNonFiniteNumbers(spec.config, `${panel.kind}.config`)
    assert.ok(spec.height >= 240, `${panel.kind} height should be positive`)
  }
})

test('guards against NaN, Infinity, and non-positive log-scale coordinates', () => {
  const dirtyScatter = {
    kind: 'scatter-fit',
    title: 'Dirty scatter',
    purpose: 'Verify finite filtering and log scale safety.',
    xLabel: 'X',
    yLabel: 'Y',
    observed: [
      { x: -5, y: 2 },
      { x: 0, y: 4 },
      { x: 1, y: -1 },
      { x: 2, y: 8 },
      { x: 4, y: 16 },
      { x: Number.NaN, y: 10 },
      { x: Number.POSITIVE_INFINITY, y: 12 },
      { x: 3, y: Number.NEGATIVE_INFINITY },
    ],
    fitted: [
      { x: 0, y: 1 },
      { x: 2, y: 8 },
      { x: 4, y: 16 },
    ],
  }

  const logSpec = panelToPlotly(dirtyScatter, { xScale: 'log', yScale: 'log' })
  assertNoNonFiniteNumbers(logSpec.data, 'dirtyScatter.data')
  assertNoNonFiniteNumbers(logSpec.layout, 'dirtyScatter.layout')
  assert.equal(logSpec.layout.xaxis?.type, 'log')
  assert.equal(logSpec.layout.yaxis?.type, 'log')
  assert.ok(logSpec.warnings.length > 0)
  for (const trace of logSpec.data) {
    for (const x of trace.x ?? []) assert.ok(x > 0, `Expected strictly positive x on log axis, got ${x}`)
    for (const y of trace.y ?? []) assert.ok(y > 0, `Expected strictly positive y on log axis, got ${y}`)
  }

  const allNegative = {
    kind: 'residuals',
    title: 'All negative residuals',
    purpose: 'Ensure log fallback when no positive values exist.',
    xLabel: 'Index',
    yLabel: 'Residual',
    points: [{ x: 1, y: -2 }, { x: 2, y: -5 }],
    referenceLines: [{ axis: 'y', value: 0, label: 'Zero' }],
  }
  const fallbackSpec = panelToPlotly(allNegative, { yScale: 'log' })
  assert.equal(fallbackSpec.layout.yaxis?.type, 'linear')
  assert.ok(fallbackSpec.warnings.some((w) => w.includes('reverted to linear')))
  assertNoNonFiniteNumbers(fallbackSpec.data, 'allNegative.data')
})

test('inspector transforms custom titles, labels, fonts, DPI, and all 6 colorblind-safe palettes', () => {
  const basePanel = buildAll24Panels().find((p) => p.kind === 'scatter-fit')
  const baseline = defaultInspectorState(basePanel)
  assert.equal(isInspectorModified(baseline, baseline), false)

  const customPatch = {
    title: 'Dose-Response Calibration',
    subtitle: 'Triplicate cohort run',
    xLabel: 'Dose (uM)',
    yLabel: 'Fluorescence (RFU)',
    fontSize: 15,
    exportDpi: 2,
    palette: 'cividis',
  }
  const merged = mergeInspectorState(baseline, customPatch)
  assert.equal(isInspectorModified(merged, baseline), true)

  const spec = panelToPlotly(basePanel, customPatch)
  assert.match(String(spec.layout.title?.text ?? ''), /Dose-Response Calibration/)
  assert.match(String(spec.layout.title?.text ?? ''), /Triplicate cohort run/)
  assert.equal(spec.layout.xaxis?.title?.text, 'Dose (uM)')
  assert.equal(spec.layout.yaxis?.title?.text, 'Fluorescence (RFU)')
  assert.equal(spec.layout.font?.size, 15)
  assert.equal(spec.config.toImageButtonOptions?.scale, 2)

  const seenColors = new Set()
  for (const palette of PALETTE_IDS) {
    const pSpec = panelToPlotly(basePanel, { palette })
    seenColors.add(pSpec.data[0].marker?.color)
  }
  assert.equal(seenColors.size, PALETTE_IDS.length)
})

test('distribution and comparison support groupStyle, exact SD/SEM/95% CI error bars, and significance brackets', () => {
  const smallValues = [10, 12, 14, 16, 18]
  const smallCi = computeGroupSummary(smallValues, 'ci95')
  assert.ok(Math.abs(smallCi.sd - Math.sqrt(10)) < 1e-9)
  assert.ok(Math.abs(smallCi.sem - Math.sqrt(10) / Math.sqrt(5)) < 1e-9)
  assert.ok(Math.abs(smallCi.ci95 - tCritical95(4) * smallCi.sem) < 1e-9)

  const valuesA = [10, 11, 12, 13, 14, 15, 16, 17, 18, 19]
  const valuesB = [22, 23, 24, 25, 26, 27, 28, 29, 30, 31]
  const summarySd = computeGroupSummary(valuesA, 'sd')
  const summarySem = computeGroupSummary(valuesA, 'sem')
  const summaryCi = computeGroupSummary(valuesA, 'ci95')
  assert.ok(summarySd.error > summaryCi.error && summaryCi.error > summarySem.error)

  const distPanel = {
    kind: 'distribution',
    title: 'Three-group study',
    purpose: 'Compare treatment arms with pairwise p-values.',
    xLabel: 'Signal',
    groups: [
      { label: 'Vehicle', values: valuesA },
      { label: 'Low', values: [15, 16, 17, 18, 19, 20, 21, 22, 23, 24] },
      { label: 'High', values: valuesB },
    ],
    pairs: [
      { groupA: 'Vehicle', groupB: 'High', p_value: 0.0004 },
      { groupA: 'Vehicle', groupB: 'Low', p_value: 0.032 },
    ],
  }

  const boxSpec = panelToPlotly(distPanel, { groupStyle: 'box-beeswarm', errorBarMode: 'sd', showSignificanceBrackets: true })
  assert.ok(boxSpec.data.some((t) => t.type === 'box'))
  assert.equal((boxSpec.layout.shapes ?? []).length, 6)
  assert.equal((boxSpec.layout.annotations ?? []).length, 2)
  assert.ok(boxSpec.layout.annotations.some((a) => String(a.text).includes('***')))
  assert.ok(boxSpec.layout.annotations.some((a) => String(a.text).includes('*') && String(a.text).includes('0.032')))

  const violinSpec = panelToPlotly(distPanel, { groupStyle: 'violin-box', showSignificanceBrackets: false })
  assert.ok(violinSpec.data.some((t) => t.type === 'violin'))
  assert.equal((violinSpec.layout.shapes ?? []).length, 0)
  assert.equal((violinSpec.layout.annotations ?? []).length, 0)

  const barSd = panelToPlotly(distPanel, { groupStyle: 'bar-error', errorBarMode: 'sd' })
  const barSem = panelToPlotly(distPanel, { groupStyle: 'bar-error', errorBarMode: 'sem' })
  const barCi = panelToPlotly(distPanel, { groupStyle: 'bar-error', errorBarMode: 'ci95' })
  assert.equal(barSd.data[0].type, 'bar')
  assert.ok(barSd.data[0].error_y.array[0] > barCi.data[0].error_y.array[0])
  assert.ok(barCi.data[0].error_y.array[0] > barSem.data[0].error_y.array[0])

  const compPanel = {
    kind: 'comparison',
    title: 'Condition means',
    purpose: 'Compare means with error bars and significance bracket.',
    yLabel: 'Activity',
    p_value: 0.008,
    bars: [
      { label: 'Control', value: 14.5, values: valuesA },
      { label: 'Treated', value: 26.5, values: valuesB },
    ],
  }
  const compBar = panelToPlotly(compPanel, { groupStyle: 'bar-error', errorBarMode: 'ci95', showSignificanceBrackets: true })
  assert.equal(compBar.data[0].type, 'bar')
  assert.ok((compBar.layout.shapes ?? []).length >= 3)
  assert.ok((compBar.layout.annotations ?? []).some((a) => String(a.text).includes('**')))
  const compViolin = panelToPlotly(compPanel, { groupStyle: 'violin-box', showSignificanceBrackets: false })
  assert.ok(compViolin.data.some((t) => t.type === 'violin'))
  assert.equal((compViolin.layout.shapes ?? []).length, 0)

  assert.equal(significanceStars(0.00005), '****')
  assert.equal(significanceStars(0.0005), '***')
  assert.equal(significanceStars(0.005), '**')
  assert.equal(significanceStars(0.03), '*')
  assert.equal(significanceStars(0.2), 'ns')
  assert.equal(formatPValue(0.00001), 'p < 0.0001')
})

test('surface-map toggles cleanly between 2D contour and 3D WebGL surface', () => {
  const surfacePanel = buildAll24Panels().find((p) => p.kind === 'surface-map')
  const contourSpec = panelToPlotly(surfacePanel, { surfaceMode: 'contour', palette: 'viridis' })
  assert.equal(contourSpec.data[0].type, 'contour')
  assert.equal(contourSpec.layout.scene, undefined)
  assert.equal(contourSpec.usesWebGL, false)

  const surface3dSpec = panelToPlotly(surfacePanel, { surfaceMode: 'surface3d', palette: 'plasma' })
  assert.equal(surface3dSpec.data[0].type, 'surface')
  assert.ok(surface3dSpec.data.some((t) => t.type === 'scatter3d'))
  assert.ok(surface3dSpec.layout.scene?.zaxis?.title?.text)
  assert.equal(surface3dSpec.layout.xaxis, undefined)
  assert.equal(surface3dSpec.usesWebGL, true)
  assertNoNonFiniteNumbers(surface3dSpec.data, 'surface3d.data')
})

test('correlation-heatmap supports clustered seriation and significance annotations', () => {
  const panel = buildAll24Panels().find((p) => p.kind === 'correlation-heatmap')
  const originalSpec = panelToPlotly(panel, { heatmapOrder: 'original' })
  const clusteredSpec = panelToPlotly(panel, { heatmapOrder: 'clustered', palette: 'rdbu' })

  assert.deepEqual(originalSpec.data[0].x, ['A', 'C', 'B', 'D'])
  const order = seriateCorrelationOrder(panel.matrix)
  assert.equal(order.length, 4)
  const clusteredKeys = clusteredSpec.data[0].x
  const posA = clusteredKeys.indexOf('A')
  const posB = clusteredKeys.indexOf('B')
  const posC = clusteredKeys.indexOf('C')
  const posD = clusteredKeys.indexOf('D')
  assert.equal(Math.abs(posA - posB), 1, `Expected strongly correlated A and B adjacent in ${clusteredKeys}`)
  assert.equal(Math.abs(posC - posD), 1, `Expected strongly correlated C and D adjacent in ${clusteredKeys}`)
  assert.ok(clusteredSpec.layout.annotations.some((a) => String(a.text).includes('***')))
})

test('histogram-grid and dual-histogram support binCount override while conserving counts', () => {
  const rebinned = rebinHistogram([0, 2, 4, 6, 8], [10, 20, 30, 40], 10)
  assert.equal(rebinned.counts.length, 10)
  const total = rebinned.counts.reduce((acc, v) => acc + v, 0)
  assert.ok(Math.abs(total - 100) < 1e-4)

  const dualPanel = buildAll24Panels().find((p) => p.kind === 'dual-histogram')
  const spec = panelToPlotly(dualPanel, { binCount: 12 })
  assert.equal(spec.data[0].x.length, 12)
  assert.equal(spec.data[1].x.length, 12)
  const sumA = spec.data[0].y.reduce((a, b) => a + b, 0)
  assert.ok(Math.abs(sumA - 38) < 1e-4)

  const gridPanel = buildAll24Panels().find((p) => p.kind === 'histogram-grid')
  const gridSpec = panelToPlotly(gridPanel, { binCount: 8 })
  assert.equal(gridSpec.data[0].x.length, 8)
  assert.equal(gridSpec.data[1].x.length, 8)
})

test('automatically switches scatter traces to WebGL scattergl when point count exceeds 5000', () => {
  const makePoints = (n) => Array.from({ length: n }, (_, i) => ({ x: i * 0.1 + 1, y: Math.sin(i * 0.01) + 2, group: 'Cluster 1', label: `P${i}` }))

  const atThreshold = panelToPlotly({
    kind: 'cluster-scatter',
    title: 'Exact threshold',
    purpose: 'Verify 5000 points remain SVG scatter.',
    points: makePoints(WEBGL_POINT_THRESHOLD),
  })
  assert.equal(atThreshold.usesWebGL, false)
  assert.equal(atThreshold.data[0].type, 'scatter')

  const aboveThreshold = panelToPlotly({
    kind: 'cluster-scatter',
    title: 'Large scatter',
    purpose: 'Verify >5000 points switch to WebGL scattergl.',
    points: makePoints(WEBGL_POINT_THRESHOLD + 1),
  })
  assert.equal(aboveThreshold.usesWebGL, true)
  assert.equal(aboveThreshold.data[0].type, 'scattergl')

  const largeDist = panelToPlotly({
    kind: 'distribution',
    title: 'Large distribution',
    purpose: 'Verify >5000 beeswarm points use WebGL overlay.',
    groups: [{ label: 'Large', values: Array.from({ length: 5005 }, (_, i) => i * 0.01 + 1) }],
  })
  assert.equal(largeDist.usesWebGL, true)
  assert.ok(largeDist.data.some((t) => t.type === 'scattergl'))
})

test('ScientificVisualization and FigureInspector render cleanly in Node SSR with fallback SVG and controls', () => {
  const model = {
    family: 'comprehensive',
    title: 'Complete 24-panel suite',
    subtitle: 'Decision at α = 0.05 across every panel kind.',
    metrics: [
      { label: 'p-value', value: '0.0031', tone: 'positive' },
      { label: 'Panels', value: '25', tone: 'neutral' },
    ],
    panels: [
      ...buildAll24Panels(),
      {
        kind: 'summary-table',
        title: 'Summary statistics',
        purpose: 'Verify summary-table remains a clean styled HTML table.',
        columns: ['Metric', 'Value'],
        rows: [['Mean', 12.4], ['SD', 1.2]],
      },
    ],
    notes: ['All_checks_passed'],
  }

  const markup = renderToStaticMarkup(createElement(ScientificVisualization, { model }))
  assert.ok(!markup.includes('No visual renderer is registered'))
  assert.equal(/(^|[^A-Za-z])NaN([^A-Za-z]|$)/.test(markup), false)
  assert.ok(markup.includes('Interactive (Plotly)'))
  assert.ok(markup.includes('Static SVG'))
  assert.ok(markup.includes('Figure inspector'))
  assert.ok(markup.includes('Export SVG'))
  assert.ok(markup.includes('Export 300-DPI PNG'))
  assert.ok(markup.includes('Export Plotly JSON'))
  assert.ok(markup.includes('plotly-chart-fallback'))
  assert.ok(markup.includes('data-table'))

  const surfacePanel = buildAll24Panels().find((p) => p.kind === 'surface-map')
  const baseState = defaultInspectorState(surfacePanel)
  assert.equal(getInspectorCapabilities('surface-map').supportsSurfaceMode, true)
  const openInspectorHtml = renderToStaticMarkup(
    createElement(FigureInspector, {
      panelKind: 'surface-map',
      state: baseState,
      baseline: baseState,
      onChange: () => undefined,
      onReset: () => undefined,
      chartRef: { current: null },
      open: true,
      onToggleOpen: () => undefined,
      usesWebGL: false,
      warnings: [],
    }),
  )
  assert.ok(openInspectorHtml.includes('Surface view'))
  assert.ok(openInspectorHtml.includes('Colorblind-safe palette'))
  assert.ok(openInspectorHtml.includes('Reset to defaults'))
  assert.ok(openInspectorHtml.includes('PNG export DPI'))
})

test('real buildVisualization outputs map cleanly through panelToPlotly', () => {
  const welch = buildVisualization(
    'inference.welch_t',
    { group1: [1, 2, 3, 4], group2: [6, 7, 8, 9], alpha: 0.05 },
    {
      result: {
        statistic: -5.4, p_value: 0.0018, significant: true, effect_size: -3.8,
        estimates: { mean_group1: 2.5, mean_group2: 7.5 }, sample_sizes: [4, 4],
      },
    },
  )
  const distPanel = welch.panels.find((p) => p.kind === 'distribution')
  const spec = panelToPlotly(distPanel, {}, { pValue: 0.0018, alpha: 0.05 })
  assert.ok((spec.layout.annotations ?? []).some((a) => String(a.text).includes('**')))
  assertNoNonFiniteNumbers(spec.data, 'welch.dist.data')
  assertNoNonFiniteNumbers(spec.layout, 'welch.dist.layout')

  const rsm = buildVisualization(
    'doe.fit_quadratic_response_surface',
    {
      design_rows: [{ A: -1, B: -1 }, { A: 0, B: 0 }, { A: 1, B: 1 }],
      response: [3.5, 3.0, 5.5],
    },
    {
      result: {
        coefficients: { Intercept: 3, A: 1.8, B: -0.8, 'A^2': 0.5, 'B^2': 0.1, 'A:B': 0.8 },
        p_values: { Intercept: 0.01, A: 0.02, B: 0.04, 'A^2': 0.2, 'B^2': 0.8, 'A:B': 0.03 },
        r_squared: 0.99,
        adjusted_r_squared: 0.98,
        stationary_point: { A: 0.2, B: -0.3 },
        stationary_point_status: 'inside_coded_region',
        fitted: [3.4, 3.0, 5.4],
        residuals: [0.1, 0.0, 0.1],
      },
    },
  )
  for (const panel of rsm.panels) {
    const pSpec = panelToPlotly(panel)
    assertTracesHaveTooltips(pSpec, `rsm.${panel.kind}`)
    assertNoNonFiniteNumbers(pSpec.data, `rsm.${panel.kind}.data`)
    assertNoNonFiniteNumbers(pSpec.layout, `rsm.${panel.kind}.layout`)
  }
  const coeffNoCi = panelToPlotly(rsm.panels.find((p) => p.kind === 'coefficient-bars'))
  assert.equal(coeffNoCi.data[0].type, 'bar')
  assert.equal(coeffNoCi.data[0].orientation, 'h')
})
