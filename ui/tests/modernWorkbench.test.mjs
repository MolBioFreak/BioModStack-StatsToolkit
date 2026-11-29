import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import test from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import {
  buildAnalysisCsv,
  buildVisualization,
} from '../node_modules/.tmp/status-tests/analysisWorkbench.js'
import { ScientificVisualization } from '../node_modules/.tmp/status-tests/ScientificVisualization.js'
import { parseRunResponse } from '../node_modules/.tmp/status-tests/durableApi.js'
import {
  buildDatasetRunSpec,
  canVisualizeRun,
  describeDatasetBinding,
  FAMILY_ORDER,
  groupToolsByFamily,
  TOOL_PRESENTATION,
  visualizationRequestFromRun,
} from '../node_modules/.tmp/status-tests/toolCatalog.js'

function fixture(name) {
  return JSON.parse(readFileSync(resolve('tests', 'fixtures', name), 'utf8'))
}

function assertValidVisualization(model, expectedFamily) {
  assert.equal(model.family, expectedFamily)
  assert.ok(typeof model.title === 'string' && model.title.length > 0)
  assert.ok(model.metrics.length > 0, `${model.title} should include metrics`)
  assert.ok(model.panels.length > 0, `${model.title} should include panels`)
  for (const panel of model.panels) {
    assert.ok(
      typeof panel.purpose === 'string' && panel.purpose.length > 30,
      `Panel ${panel.kind} in ${model.title} must state its scientific purpose`,
    )
  }
  const markup = renderToStaticMarkup(createElement(ScientificVisualization, { model }))
  assert.ok(!markup.includes('No visual renderer is registered'), `Unregistered panel renderer in ${model.title}`)
  assert.ok(!/\bNaN\b/.test(markup), `Rendered NaN in ${model.title}`)
}

test('sidebar family grouping places all 34 registered tools in clean non-duplicate families', () => {
  const expectedFamilies = [
    'Descriptive statistics',
    'Statistical inference',
    'Regression & Models',
    'Multivariate',
    'Ranking & Screening',
    'Time Series',
    'Quality engineering',
    'Design of experiments',
  ]
  assert.deepEqual([...FAMILY_ORDER], expectedFamilies)

  const allToolIds = Object.keys(TOOL_PRESENTATION)
  assert.equal(allToolIds.length, 34)

  const grouped = groupToolsByFamily([...allToolIds].reverse().map((id) => ({ id })))
  const familyNames = grouped.map(([family]) => family)
  assert.deepEqual(familyNames, expectedFamilies)
  assert.ok(!familyNames.includes('Inference'))
  assert.ok(!familyNames.includes('Regression'))
  assert.ok(!familyNames.includes('Ranking'))
  assert.ok(!familyNames.includes('Other'))

  const byFamily = Object.fromEntries(grouped.map(([family, tools]) => [family, tools.map((t) => t.id)]))
  assert.ok(byFamily['Statistical inference'].includes('inference.one_sample_t'))
  assert.ok(byFamily['Statistical inference'].includes('inference.correlation_matrix'))
  assert.ok(byFamily['Statistical inference'].includes('inference.binomial_exact'))
  assert.ok(byFamily['Regression & Models'].includes('models.simple_ols'))
  assert.ok(byFamily['Regression & Models'].includes('models.logistic_regression'))
  assert.ok(byFamily['Ranking & Screening'].includes('ranking.classification_metrics'))
  assert.ok(byFamily['Ranking & Screening'].includes('ranking.pareto_front'))
})

test('dataset-backed completed runs with absent inputs still render visualizations', () => {
  const datasetRun = parseRunResponse(fixture('run-completed-dataset.json'))
  assert.equal(datasetRun.request.inputs, undefined)
  assert.equal(datasetRun.dataset_version_id, 'dsv_regression_fixture')
  assert.equal(canVisualizeRun(datasetRun), true)

  const req = visualizationRequestFromRun(datasetRun)
  assert.deepEqual(req, { missing_policy: 'error' })

  const vizFlat = buildVisualization(datasetRun.tool_id, req, datasetRun.result)
  const vizWrapped = buildVisualization(datasetRun.tool_id, req, { result: datasetRun.result })
  assert.equal(vizFlat.family, 'regression')
  assert.equal(vizFlat.metrics.find((m) => m.label === 'Slope')?.value, '2.01')
  assert.deepEqual(vizFlat, vizWrapped)

  const csv = buildAnalysisCsv(datasetRun.tool_id, req, datasetRun.result)
  assert.match(csv, /slope,2\.01/)

  assert.equal(canVisualizeRun(parseRunResponse(fixture('run-completed.json'))), true)
  assert.equal(canVisualizeRun(parseRunResponse(fixture('run-accepted.json'))), false)
  assert.equal(canVisualizeRun(parseRunResponse(fixture('run-failed.json'))), false)
  assert.equal(canVisualizeRun(parseRunResponse(fixture('run-runtime-rejected.json'))), false)
})

test('dataset column binding classifies single-column, multi-column, matrix, record, and scalar-only schemas', () => {
  const summaryBinding = describeDatasetBinding(
    'descriptive.summary',
    {
      required: ['columns'],
      properties: {
        columns: { type: 'object', additionalProperties: { type: 'array', items: { type: ['number', 'null'] } } },
        histogram_bins: { type: ['integer', 'null'] },
        shared_bins: { type: 'boolean' },
      },
    },
    { histogram_bins: 10, shared_bins: false },
  )
  assert.deepEqual(summaryBinding.roles.map(({ key, mode, required }) => ({ key, mode, required })), [
    { key: 'columns', mode: 'multi', required: true },
  ])
  assert.deepEqual(summaryBinding.parameterFields.map((f) => ({ key: f.key, kind: f.kind })), [
    { key: 'histogram_bins', kind: 'number' },
    { key: 'shared_bins', kind: 'boolean' },
  ])
  const summarySpec = buildDatasetRunSpec(
    summaryBinding.roles,
    { columns: ['col_a', 'col_b', 'col_a'] },
    { histogram_bins: 12, shared_bins: true },
  )
  assert.deepEqual(summarySpec, {
    variables: { columns: ['col_a', 'col_b'] },
    parameters: { histogram_bins: 12, shared_bins: true },
  })

  const logitBinding = describeDatasetBinding(
    'models.logistic_regression',
    {
      required: ['x', 'y'],
      properties: {
        x: { type: 'array', items: { type: 'array', items: { type: 'number' } } },
        y: { type: 'array', items: { type: 'integer' } },
        fit_intercept: { type: 'boolean' },
        alpha: { type: 'number' },
      },
    },
    { fit_intercept: true, alpha: 0.05 },
  )
  assert.deepEqual(logitBinding.roles.map(({ key, mode, required }) => ({ key, mode, required })), [
    { key: 'x', mode: 'multi', required: true },
    { key: 'y', mode: 'single', required: true },
  ])
  assert.throws(
    () => buildDatasetRunSpec(logitBinding.roles, { x: ['col_1'] }, { fit_intercept: true }),
    /Binary outcome/i,
  )

  const paretoBinding = describeDatasetBinding(
    'ranking.pareto_front',
    {
      required: ['rows', 'objectives'],
      properties: {
        rows: { type: 'array', items: { type: 'object', additionalProperties: { type: 'number' } } },
        objectives: {
          type: 'array',
          items: {
            type: 'object',
            additionalProperties: false,
            properties: { key: { type: 'string' }, direction: { type: 'string', enum: ['min', 'max'] } },
          },
        },
      },
    },
    { objectives: [{ key: 'ddg', direction: 'min' }] },
  )
  assert.deepEqual(paretoBinding.roles.map(({ key, mode }) => ({ key, mode })), [{ key: 'rows', mode: 'multi' }])
  assert.deepEqual(paretoBinding.parameterFields.map((f) => f.key), ['objectives'])

  const binomialBinding = describeDatasetBinding(
    'inference.binomial_exact',
    {
      required: ['successes', 'trials', 'null_probability'],
      properties: {
        successes: { type: 'integer' },
        trials: { type: 'integer' },
        null_probability: { type: 'number' },
      },
    },
  )
  assert.equal(binomialBinding.roles.length, 0)
  assert.equal(binomialBinding.parameterFields.length, 3)
})

test('descriptive.summary builds histograms and quartile summary table with and without histograms', () => {
  const withHist = buildVisualization(
    'descriptive.summary',
    {},
    {
      keys: ['plddt', 'iptm'],
      columns: {
        plddt: {
          count: 5, missing_count: 1, mean: 87.44, median: 88.0, std: 3.54,
          q1: 85.4, q3: 90.1, iqr: 4.7, min: 82.5, max: 91.2,
          histogram: { bins: 3, counts: [1, 2, 2], edges: [82.5, 85.4, 88.3, 91.2] },
        },
        iptm: {
          count: 6, missing_count: 0, mean: 0.80, median: 0.805, std: 0.046,
          q1: 0.79, q3: 0.83, iqr: 0.04, min: 0.72, max: 0.85,
          histogram: null,
        },
      },
      histogram_bins: 3,
    },
  )
  assertValidVisualization(withHist, 'descriptive statistics')
  assert.ok(withHist.panels.some((p) => p.kind === 'histogram-grid'))
  assert.ok(withHist.panels.some((p) => p.kind === 'summary-table'))

  const noHist = buildVisualization('descriptive.summary', {}, {
    keys: ['iptm'],
    columns: { iptm: { count: 6, missing_count: 0, mean: 0.8, median: 0.8, std: 0.04, q1: 0.78, q3: 0.83, iqr: 0.05, min: 0.72, max: 0.85 } },
  })
  assertValidVisualization(noHist, 'descriptive statistics')
  assert.ok(!noHist.panels.some((p) => p.kind === 'histogram-grid'))
  assert.ok(noHist.panels.some((p) => p.kind === 'summary-table'))

  const csv = buildAnalysisCsv('descriptive.summary', {}, {
    keys: ['iptm'],
    columns: { iptm: { count: 6, missing_count: 0, mean: 0.8, median: 0.8, std: 0.04, q1: 0.78, q3: 0.83, iqr: 0.05, min: 0.72, max: 0.85 } },
  })
  assert.match(csv, /^column,count,missing_count,mean,median,std,q1,q3,iqr,min,max/m)
})

test('descriptive.hierarchical_summary supports both single strata and multi-series results', () => {
  const single = buildVisualization('descriptive.hierarchical_summary', {}, {
    outer_keys: ['state_a', 'state_b'],
    value_mode: 'numeric',
    mean: 2.025,
    outer_support_fraction: 1.0,
    coordinate_support_fraction: 0.8333,
    valid_outer_count: 2,
    expected_outer_count: 2,
    valid_coordinate_count: 5,
    expected_coordinate_count: 6,
    between_variance: 0.55,
    strata: {
      state_a: { valid_count: 3, expected_count: 3, mean: 1.5, variance: 0.09, range: [1.2, 1.8], median: 1.5 },
      state_b: { valid_count: 2, expected_count: 3, mean: 2.55, variance: 0.045, range: [2.4, 2.7], median: 2.55 },
    },
  })
  assertValidVisualization(single, 'descriptive statistics')
  assert.ok(single.panels.some((p) => p.kind === 'range-intervals'))
  assert.ok(single.panels.some((p) => p.kind === 'summary-table'))

  const series = buildVisualization('descriptive.hierarchical_summary', {}, {
    outer_keys: ['g1'],
    value_mode: 'numeric',
    expected_outer_count: 1,
    expected_coordinate_count: 2,
    series_keys: ['s1', 's2'],
    series_results: {
      s1: { strata: { g1: { valid_count: 2, expected_count: 2, mean: 2.0, variance: 1.0, range: [1.0, 3.0], median: 2.0 } } },
      s2: { strata: { g1: { valid_count: 1, expected_count: 2, mean: 4.0, variance: null, range: [4.0, 4.0], median: 4.0 } } },
    },
  })
  assertValidVisualization(series, 'descriptive statistics')
  assert.ok(series.panels.some((p) => p.kind === 'range-intervals'))
  assert.match(buildAnalysisCsv('descriptive.hierarchical_summary', {}, {
    series_keys: ['s1'],
    series_results: { s1: { strata: { g1: { valid_count: 2, expected_count: 2, mean: 2.0, median: 2.0, variance: 1.0, range: [1, 3] } } } },
  }), /^series,stratum,valid_count/m)
})

test('inference.correlation_matrix builds heatmap, top pairs table, and CSV', () => {
  const payload = {
    keys: ['affinity', 'stability', 'noise'],
    method: 'pearson',
    p_adjust_method: 'benjamini_hochberg',
    n: 6,
    alpha: 0.05,
    correlation_matrix: [[1, 0.996, 0.08], [0.996, 1, 0.17], [0.08, 0.17, 1]],
    adjusted_p_value_matrix: [[0, 0.00006, 0.87], [0.00006, 0, 0.87], [0.87, 0.87, 0]],
    pairs: [
      { var_a: 'affinity', var_b: 'stability', statistic: 0.996, p_value: 0.00002, adjusted_p_value: 0.00006, ci_low: 0.96, ci_high: 0.999, significant: true },
      { var_a: 'affinity', var_b: 'noise', statistic: 0.08, p_value: 0.87, adjusted_p_value: 0.87, ci_low: -0.78, ci_high: 0.84, significant: false },
    ],
  }
  const viz = buildVisualization('inference.correlation_matrix', {}, payload)
  assertValidVisualization(viz, 'statistical inference')
  assert.ok(viz.panels.some((p) => p.kind === 'correlation-heatmap'))
  assert.ok(viz.panels.some((p) => p.kind === 'summary-table'))
  assert.match(buildAnalysisCsv('inference.correlation_matrix', {}, payload), /^var_a,var_b,statistic/m)
})

test('inference.distribution_comparison handles dual histogram fields and backward-compatible payloads', () => {
  const base = {
    mode: 'continuous',
    ks_statistic: 1.0,
    ks_p_value: 0.002,
    wasserstein_distance: 1.0,
    energy_distance: 1.27,
    js_divergence: 1.0,
    js_distance: 1.0,
    kl_a_to_b: 40.5,
    total_variation_distance: 1.0,
    log_base: 'bits',
    alpha: 0.05,
  }
  const withHist = buildVisualization('inference.distribution_comparison', {}, {
    ...base,
    histogram_edges: [1, 1.5, 2, 2.5, 3],
    histogram_a: [3, 3, 0, 0],
    histogram_b: [0, 0, 3, 3],
  })
  assertValidVisualization(withHist, 'statistical inference')
  assert.ok(withHist.panels.some((p) => p.kind === 'dual-histogram'))
  assert.match(buildAnalysisCsv('inference.distribution_comparison', {}, {
    ...base,
    histogram_edges: [1, 2, 3],
    histogram_a: [4, 0],
    histogram_b: [0, 4],
  }), /^bin_start,bin_end,count_a,count_b/m)

  const legacy = buildVisualization('inference.distribution_comparison', {}, base)
  assertValidVisualization(legacy, 'statistical inference')
  assert.ok(!legacy.panels.some((p) => p.kind === 'dual-histogram'))
  assert.ok(legacy.panels.some((p) => p.kind === 'summary-table'))
  assert.ok(legacy.metrics.some((m) => m.label === 'KS statistic'))
  assert.ok(legacy.metrics.some((m) => m.label === 'Wasserstein'))
})

test('categorical inference tools build interval, bar, and enrichment visualizations', () => {
  const binom = buildVisualization('inference.binomial_exact', {}, {
    successes: 18, trials: 25, observed_proportion: 0.72, null_probability: 0.5,
    alternative: 'greater', p_value: 0.0216, ci_low: 0.538, ci_high: 1.0, alpha: 0.05, significant: true, fold_enrichment: 1.44,
  })
  assertValidVisualization(binom, 'statistical inference')
  assert.ok(binom.panels.some((p) => p.kind === 'range-intervals'))
  assert.ok(binom.panels.some((p) => p.kind === 'bar-chart'))

  const hyper = buildVisualization('inference.hypergeometric_enrichment', {}, {
    population_size: 200, population_successes: 20, sample_size: 30, observed_successes: 8,
    expected_successes: 3.0, fold_enrichment: 2.67, odds_ratio: 4.79, alternative: 'greater', p_value: 0.0036, alpha: 0.05, significant: true,
  })
  assertValidVisualization(hyper, 'statistical inference')
  assert.ok(hyper.panels.some((p) => p.kind === 'bar-chart'))
  assert.ok(hyper.panels.some((p) => p.kind === 'summary-table'))

  const twoProp = buildVisualization('inference.two_proportion_test', {}, {
    successes_a: 16, trials_a: 40, successes_b: 6, trials_b: 40, method: 'fisher_exact',
    alternative: 'two-sided', proportion_a: 0.4, proportion_b: 0.15, proportion_difference: 0.25,
    odds_ratio: 3.78, p_value: 0.023, ci_low: 0.054, ci_high: 0.423, alpha: 0.05, significant: true,
  })
  assertValidVisualization(twoProp, 'statistical inference')
  assert.ok(twoProp.panels.some((p) => p.kind === 'bar-chart'))
  assert.ok(twoProp.panels.some((p) => p.kind === 'range-intervals'))
})

test('models.logistic_regression builds forest plot, odds-ratio table, and model fit metrics', () => {
  const payload = {
    n: 12, n_features: 1, converged: true, mcfadden_r_squared: 0.688, aic: 9.19, bic: 10.16,
    llr_p_value: 0.0007, roc_auc: 0.972, alpha: 0.05,
    coefficients: [
      { name: 'intercept', estimate: 0, std_error: 1.1, z_statistic: 0, p_value: 1, odds_ratio: 1, ci_low: -2.18, ci_high: 2.18, or_ci_low: 0.11, or_ci_high: 8.84 },
      { name: 'score', estimate: 3.28, std_error: 1.2, z_statistic: 2.7, p_value: 0.007, odds_ratio: 26.6, ci_low: 0.9, ci_high: 5.6, or_ci_low: 2.46, or_ci_high: 270 },
    ],
  }
  const viz = buildVisualization('models.logistic_regression', {}, payload)
  assertValidVisualization(viz, 'regression & models')
  assert.ok(viz.panels.some((p) => p.kind === 'range-intervals'))
  assert.ok(viz.panels.some((p) => p.kind === 'summary-table'))
  assert.ok(viz.metrics.some((m) => m.label === 'ROC-AUC'))
  assert.ok(viz.metrics.some((m) => m.label === 'McFadden R²'))
  assert.match(buildAnalysisCsv('models.logistic_regression', {}, payload), /^name,estimate,std_error/m)
})

test('multivariate.distance_clustering and multivariate.pca build MDS/PCA scatters, scree, and loadings', () => {
  const clust = buildVisualization('multivariate.distance_clustering', {}, {
    n_items: 5, method: 'hierarchical', linkage: 'average', n_clusters: 2, noise_count: 0,
    labels: [1, 1, 1, 2, 2],
    clusters: [
      { cluster_id: 1, size: 3, medoid_index: 1, mean_intra_distance: 0.25 },
      { cluster_id: 2, size: 2, medoid_index: 3, mean_intra_distance: 0.2 },
    ],
    silhouette_mean: 0.925,
    mds_coordinates: [[-1.2, 0.15], [-1.1, 0], [-1.3, -0.14], [1.78, 0], [1.88, 0]],
    mds_explained_variance_ratio: [0.995, 0.004],
  })
  assertValidVisualization(clust, 'multivariate')
  const scatter = clust.panels.find((p) => p.kind === 'cluster-scatter')
  assert.ok(scatter)
  assert.equal(scatter.points.filter((pt) => pt.isMedoid).length, 2)

  const pcaWithPlotScores = buildVisualization('multivariate.pca', {}, {
    n_samples: 5000, n_features: 3, n_components: 2, standardize: true,
    feature_names: ['a', 'b', 'c'],
    plot_scores: [[-2, 0.1], [0, -0.2], [2, 0.3]],
    loadings: [[0.44, 0.89, 0.01], [-0.05, 0.01, 0.99]],
    singular_values: [7.16, 0.30],
    explained_variance: [12.8, 0.02],
    explained_variance_ratio: [0.998, 0.002],
    cumulative_explained_variance_ratio: [0.998, 1.0],
  })
  assertValidVisualization(pcaWithPlotScores, 'multivariate')
  assert.equal(pcaWithPlotScores.panels.find((p) => p.kind === 'cluster-scatter').points.length, 3)
  assert.ok(pcaWithPlotScores.panels.some((p) => p.kind === 'scree-chart'))
  assert.ok(pcaWithPlotScores.panels.some((p) => p.kind === 'summary-table'))

  const bigScores = Array.from({ length: 2500 }, (_, i) => [i * 0.01, -i * 0.005])
  const pcaFallback = buildVisualization('multivariate.pca', {}, {
    n_samples: 2500, n_features: 2, n_components: 2, standardize: false,
    feature_names: ['x', 'y'],
    scores: bigScores,
    loadings: [[0.8, 0.6], [-0.6, 0.8]],
    explained_variance_ratio: [0.85, 0.15],
    cumulative_explained_variance_ratio: [0.85, 1.0],
  })
  assert.ok(pcaFallback.panels.find((p) => p.kind === 'cluster-scatter').points.length <= 1000)
})

test('ranking.classification_metrics handles ROC/PR curves and backward-compatible payloads', () => {
  const base = {
    n: 8, n_positive: 4, n_negative: 4, base_rate: 0.5,
    roc_auc: 0.9375, roc_auc_se: 0.088, roc_auc_ci_low: 0.764, roc_auc_ci_high: 1.0,
    pr_auc: 0.95, youden_threshold: 0.72, youden_j: 0.75, alpha: 0.05,
    enrichment_factors: [{ fraction: 0.25, top_n: 2, hits: 2, ef: 2.0, recall: 0.5 }],
    top_k_metrics: [{ k: 2, effective_k: 2, hits: 2, precision: 1.0, recall: 0.5 }],
  }
  const withCurves = buildVisualization('ranking.classification_metrics', {}, {
    ...base,
    roc_curve: [{ fpr: 0, tpr: 0, threshold: 1 }, { fpr: 0.25, tpr: 0.75, threshold: 0.6 }, { fpr: 1, tpr: 1, threshold: 0 }],
    pr_curve: [{ recall: 0, precision: 1, threshold: 1 }, { recall: 0.75, precision: 0.9, threshold: 0.6 }, { recall: 1, precision: 0.5, threshold: 0 }],
  })
  assertValidVisualization(withCurves, 'ranking & screening')
  assert.ok(withCurves.panels.some((p) => p.kind === 'roc-curve'))
  assert.ok(withCurves.panels.some((p) => p.kind === 'pr-curve'))
  assert.equal(withCurves.panels.filter((p) => p.kind === 'summary-table').length, 2)

  const fallback = buildVisualization('ranking.classification_metrics', {}, base)
  assertValidVisualization(fallback, 'ranking & screening')
  assert.ok(fallback.panels.some((p) => p.kind === 'range-intervals'))
  assert.match(buildAnalysisCsv('ranking.classification_metrics', {}, base), /^fraction,top_n,hits,enrichment_factor,recall/m)
})

test('ranking.pareto_front consumes plot_points and falls back to inline rows on older payloads', () => {
  const withPlotPoints = buildVisualization('ranking.pareto_front', {
    objectives: [{ key: 'ddg', direction: 'min' }, { key: 'iptm', direction: 'max' }],
  }, {
    n_rows: 10000,
    pareto_count: 2,
    plot_points: [
      { ddg: -12.0, iptm: 0.85, is_pareto_front: true, front_rank: 1, index: 10 },
      { ddg: -10.0, iptm: 0.90, is_pareto_front: true, front_rank: 1, index: 42 },
      { ddg: -8.0, iptm: 0.70, is_pareto_front: false, front_rank: 2, index: 99 },
    ],
  })
  assertValidVisualization(withPlotPoints, 'ranking & screening')
  const scatter = withPlotPoints.panels.find((p) => p.kind === 'pareto-scatter')
  assert.ok(scatter)
  assert.equal(scatter.frontierPoints.length, 2)
  assert.equal(scatter.dominatedPoints.length, 1)

  const legacy = buildVisualization('ranking.pareto_front', {
    rows: [{ ddg: -12, iptm: 0.85 }, { ddg: -10, iptm: 0.9 }, { ddg: -8, iptm: 0.7 }],
    objectives: [{ key: 'ddg', direction: 'min' }, { key: 'iptm', direction: 'max' }],
  }, {
    n_rows: 3, pareto_count: 2, is_pareto_front: [true, true, false],
    front_ranks: [1, 1, 2], crowding_distances: [null, null, 0], desirability_scores: [0.875, 0.75, 0], pareto_indices: [0, 1],
  })
  assertValidVisualization(legacy, 'ranking & screening')
  assert.equal(legacy.panels.find((p) => p.kind === 'pareto-scatter').frontierPoints.length, 2)
  assert.match(buildAnalysisCsv('ranking.pareto_front', {}, {
    is_pareto_front: [true, false], front_ranks: [1, 2], crowding_distances: [null, 0], desirability_scores: [0.9, 0.1],
  }), /^row_index,is_pareto_front,front_rank/m)
})

test('timeseries.convergence_diagnostics builds block-SEM curve, ACF lag bars, and convergence summary', () => {
  const payload = {
    n: 16, mean: 1.0, std: 0.044, naive_sem: 0.011, block_sem: 0.011,
    tau_int: 0.0, statistical_inefficiency: 1.0, effective_sample_size: 16.0,
    acf_lags: [1.0, -0.78, 0.51, -0.37, 0.24],
    block_curve: [
      { block_size: 1, n_blocks: 16, block_sem: 0.011, sem_error: 0.002 },
      { block_size: 2, n_blocks: 8, block_sem: 0.008, sem_error: 0.002 },
      { block_size: 4, n_blocks: 4, block_sem: 0.005, sem_error: 0.002 },
    ],
    geweke_z: 1.01, geweke_p_value: 0.31, changepoint_index: 2, changepoint_time: 2.0,
    pre_mean: 1.05, post_mean: 0.99, equilibrated_after_index: 0,
    drift_slope: -0.0007, drift_r_squared: 0.006, drift_p_value: 0.78, converged: true, alpha: 0.05,
  }
  const viz = buildVisualization('timeseries.convergence_diagnostics', {}, payload)
  assertValidVisualization(viz, 'time series')
  assert.ok(viz.panels.some((p) => p.kind === 'block-sem'))
  assert.ok(viz.panels.some((p) => p.kind === 'acf-bars'))
  assert.ok(viz.panels.some((p) => p.kind === 'summary-table'))
  assert.equal(viz.metrics.find((m) => m.label === 'Converged')?.value, 'Yes')
  assert.match(buildAnalysisCsv('timeseries.convergence_diagnostics', {}, payload), /^block_size,n_blocks,block_sem,sem_error/m)
})
