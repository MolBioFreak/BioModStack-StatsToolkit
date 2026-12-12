import assert from 'node:assert/strict'
import test from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import {
  buildAnalysisCsv,
  buildVisualization,
} from '../node_modules/.tmp/status-tests/analysisWorkbench.js'
import { ScientificVisualization } from '../node_modules/.tmp/status-tests/ScientificVisualization.js'
import {
  DurableWorkbenchController,
  readInitialRunIdFromLocation,
  readInitialViewModeFromLocation,
} from '../node_modules/.tmp/status-tests/durableWorkbench.js'
import {
  canVisualizeRun,
  visualizationRequestFromRun,
} from '../node_modules/.tmp/status-tests/toolCatalog.js'
import {
  panelToPlotly,
} from '../node_modules/.tmp/status-tests/plotly/panelToPlotly.js'

function assertNoNonFinite(value, path = 'root') {
  if (typeof value === 'number') {
    assert.ok(Number.isFinite(value), `Non-finite number (${value}) at ${path}`)
    return
  }
  if (Array.isArray(value)) {
    for (let i = 0; i < value.length; i += 1) assertNoNonFinite(value[i], `${path}[${i}]`)
    return
  }
  if (value !== null && typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) assertNoNonFinite(v, `${path}.${k}`)
  }
}

function buildTaggedSentinelResult() {
  // Raw counts (3/5 = 60.00%, 1/5 = 20.00%, raw diff = -51.74 pp) deliberately differ
  // from the persisted Toolkit sentinel answers so any client recomputation fails loudly.
  return {
    sampling_basis: 'independent',
    event_mode: 'binary',
    unit_of_independence: 'observation',
    target_state: 'open',
    categories: ['open'],
    unknown_labels: ['Unknown'],
    replica_aggregation: 'equal_replica',
    interval_method_requested: 'wilson',
    alpha: 0.05,
    coverage: 0.95,
    n_resamples: 2000,
    seed: 0,
    time_unit: null,
    weight_source: null,
    weight_normalization: 'sum_to_one',
    missing_weight_policy: 'unavailable',
    confirmatory_family: null,
    requested_count: 12,
    returned_count: 11,
    duplicate_observation_count: 1,
    selected_unique_count: 10,
    eligible_count: 10,
    excluded_count: 0,
    group_count: 2,
    contrast_count: 1,
    reconciliation: {
      requested_count: 12,
      returned_count: 11,
      duplicate_observation_count: 1,
      selected_unique_count: 10,
      eligible_count: 10,
      excluded_count: 0,
      excluded_by_reason: {},
      additional_flag_counts: { high_conf: 4 },
      eligible_duration: null,
      excluded_duration: null,
      excluded_duration_by_reason: {},
      unbridged_gap_duration: null,
      total_covered_duration: null,
      gap_count: 0,
      restart_break_count: 0,
      overlapping_interval_count: 0,
    },
    group_order: ['WT', 'MUT'],
    groups: [
      {
        group: 'WT',
        reconciliation: { selected_unique_count: 5, eligible_count: 5, excluded_count: 0 },
        support: {
          independent_unit: 'observation',
          independent_unit_count: 5,
          eligible_observation_count: 5,
          point_estimate_support: '5 eligible observations',
          uncertainty_support: '5 observation (wilson)',
        },
        exclusive_fraction_sum: null,
        overlapping_summary: null,
        weighting: null,
        states: [
          {
            state: 'open',
            positive_count: 3,
            negative_count: 2,
            eligible_count: 5,
            excluded_count: 0,
            numerator_mass: null,
            denominator_mass: null,
            fraction: 0.7319,
            unavailable_reason: null,
            is_measured_zero: false,
            frame_fraction: 0.7319,
            equal_replica_fraction: null,
            pooled_time_fraction: null,
            interval: {
              low: 0.4123,
              high: 0.9187,
              coverage: 0.95,
              alpha: 0.05,
              method: 'wilson',
              scope: 'single_state',
              independent_unit: 'observation',
              unit_count: 5,
              unavailable_reason: null,
            },
          },
        ],
      },
      {
        group: 'MUT',
        reconciliation: { selected_unique_count: 5, eligible_count: 5, excluded_count: 0 },
        support: {
          independent_unit: 'observation',
          independent_unit_count: 5,
          eligible_observation_count: 5,
          point_estimate_support: '5 eligible observations',
          uncertainty_support: '5 observation (wilson)',
        },
        exclusive_fraction_sum: null,
        overlapping_summary: null,
        weighting: null,
        states: [
          {
            state: 'open',
            positive_count: 1,
            negative_count: 4,
            eligible_count: 5,
            excluded_count: 0,
            numerator_mass: null,
            denominator_mass: null,
            fraction: 0.2145,
            unavailable_reason: null,
            is_measured_zero: false,
            frame_fraction: 0.2145,
            equal_replica_fraction: null,
            pooled_time_fraction: null,
            interval: {
              low: 0.0812,
              high: 0.4433,
              coverage: 0.95,
              alpha: 0.05,
              method: 'wilson',
              scope: 'single_state',
              independent_unit: 'observation',
              unit_count: 5,
              unavailable_reason: null,
            },
          },
        ],
      },
    ],
    contrasts: [
      {
        label: 'MUT_minus_WT',
        state: 'open',
        left_group: 'WT',
        right_group: 'MUT',
        direction: 'right_minus_left',
        estimand: 'independent_proportion_difference',
        left_fraction: 0.7319,
        right_fraction: 0.2145,
        difference: -0.3456,
        unavailable_reason: null,
        interval: {
          low: -0.5678,
          high: -0.1234,
          coverage: 0.95,
          alpha: 0.05,
          method: 'newcombe_wilson',
          scope: 'contrast',
          independent_unit: 'observation',
          unit_count: 10,
          unavailable_reason: null,
        },
        confirmatory_family: null,
      },
    ],
    diagnostics: ['sentinel_diagnostic_verbatim'],
    warnings: ['sentinel_warning_verbatim'],
    assumptions: [],
  }
}

test('saved ?run_id=<id>&view=run renders persisted state_occupancy sentinel without recomputation', async () => {
  const previousLocation = globalThis.location
  const sentinelResult = buildTaggedSentinelResult()
  const savedRun = {
    schema_version: '1.0',
    run_id: 'run_occ_sentinel_01',
    workspace_id: 'ws_default',
    dataset_version_id: 'dsv_parquet_15k',
    rerun_of_run_id: null,
    tool_id: 'descriptive.state_occupancy',
    tool_version: '1.0.0',
    tool: { id: 'descriptive.state_occupancy', version: '1.0.0' },
    dataset: { dataset_version_id: 'dsv_parquet_15k' },
    status: 'completed',
    created_at: '2026-12-12T00:00:00Z',
    started_at: '2026-12-12T00:00:00Z',
    completed_at: '2026-12-12T00:00:01Z',
    failed_at: null,
    request: {
      schema_version: '1.0',
      workspace_id: 'ws_default',
      dataset_version_id: 'dsv_parquet_15k',
      tool_id: 'descriptive.state_occupancy',
      variables: { states: ['col_states'], groups: ['col_groups'] },
      parameters: { sampling_basis: 'independent', event_mode: 'binary', unit_of_independence: 'observation' },
    },
    parameters: {
      states: { value: { dataset_version_id: 'dsv_parquet_15k', item_count: 15000 }, source: 'dataset_bound' },
    },
    population: { rows_total: 10, rows_used: 10, rows_excluded: 0, exclusion_reasons: {} },
    result: sentinelResult,
    diagnostics: sentinelResult.diagnostics,
    warnings: sentinelResult.warnings,
    provenance: {
      kernel: { module: 'bms_stats_toolkit.tools.descriptive.state_occupancy', callable: 'state_occupancy', version: '1.0.0' },
      engine: { package: 'scipy', method: 'state occupancy', version: '1.15.0' },
      runtime: { python: '3.12.13', numpy: '2.2.0', application: '1.0.0', source_revision: 'a'.repeat(40), image_digest: `sha256:${'b'.repeat(64)}` },
    },
    outputs: [],
    artifacts: [],
    storage_receipt: { artifact_id: 'art_occ_01', sha256: 'c'.repeat(64), size_bytes: 1234 },
  }

  const getRunCalls = []
  try {
    Object.defineProperty(globalThis, 'location', {
      configurable: true,
      value: { search: '?run_id=run_occ_sentinel_01&view=run' },
    })
    assert.equal(readInitialRunIdFromLocation(), 'run_occ_sentinel_01')
    assert.equal(readInitialViewModeFromLocation(), 'run')

    const controller = new DurableWorkbenchController({
      listWorkspaces: async () => ({
        offset: 0,
        limit: 100,
        workspaces: [{
          workspace_id: 'ws_default',
          name: 'Default',
          description: '',
          status: 'active',
          revision: 1,
          created_at: '2026-12-12T00:00:00Z',
          updated_at: '2026-12-12T00:00:00Z',
        }],
      }),
      createWorkspace: async () => { throw new Error('must not create workspace on view=run') },
      listDatasets: async () => ({ offset: 0, limit: 100, datasets: [] }),
      importDataset: async () => { throw new Error('must not import dataset on view=run') },
      getDataset: async () => { throw new Error('must not fetch dataset detail on view=run') },
      getDatasetPreview: async () => { throw new Error('must not fetch dataset preview on view=run') },
      createRun: async () => { throw new Error('must NOT recompute via createRun on saved view') },
      rerunRun: async () => { throw new Error('must NOT recompute via rerunRun on saved view') },
      listRuns: async () => ({ offset: 0, limit: 10, runs: [] }),
      getRun: async (id) => {
        getRunCalls.push(id)
        return savedRun
      },
      listRunArtifacts: async (id) => ({ run_id: id, artifacts: [] }),
      artifactUrl: (id) => `api/v1/artifacts/${id}`,
    })

    await controller.initialize('run_occ_sentinel_01')
    assert.deepEqual(getRunCalls, ['run_occ_sentinel_01'])

    const selected = controller.snapshot.selectedRun
    assert.equal(canVisualizeRun(selected), true)
    const visReq = visualizationRequestFromRun(selected)
    assert.equal('states' in visReq, false)

    const model = buildVisualization(selected.tool_id, visReq, selected.result)
    assert.equal(model.family, 'descriptive statistics')
    assert.ok(model.notes.includes('sentinel_warning_verbatim'))
    assert.ok(model.notes.includes('sentinel_diagnostic_verbatim'))

    // Metrics propagate sentinel answers verbatim (never recomputed 60.00% or -51.74 pp)
    const metricValues = model.metrics.map((m) => `${m.label}: ${m.value} ${m.detail ?? ''}`).join(' | ')
    assert.ok(metricValues.includes('73.19%'))
    assert.ok(metricValues.includes('-34.56 pp'))
    assert.ok(!metricValues.includes('60.00%'))
    assert.ok(!metricValues.includes('-51.74 pp'))

    // 1. Occupancy Plotly chart: 0-100% range with CI & exact sentinel coordinates
    const occPanel = model.panels.find((p) => p.kind === 'range-intervals' && p.unitSuffix === '%')
    assert.ok(occPanel, 'expected 0-100% occupancy range-intervals panel')
    const occSpec = panelToPlotly(occPanel)
    assertNoNonFinite(occSpec)
    assert.deepEqual(occSpec.layout.xaxis.range, [0, 100])
    assert.equal(occSpec.layout.xaxis.ticksuffix, '%')
    assert.equal(occSpec.layout.paper_bgcolor, undefined, 'must inherit theme bridge paper_bgcolor')
    assert.equal(occSpec.layout.plot_bgcolor, undefined, 'must inherit theme bridge plot_bgcolor')
    assert.equal(occSpec.layout.font?.family, undefined, 'must inherit theme bridge font')
    assert.equal(occSpec.data.length, 1)
    assert.ok(Math.abs(occSpec.data[0].x[0] - 73.19) < 1e-9)
    assert.ok(Math.abs(occSpec.data[0].x[1] - 21.45) < 1e-9)
    assert.ok(Math.abs(occSpec.data[0].error_x.array[0] - (91.87 - 73.19)) < 1e-9)
    assert.ok(Math.abs(occSpec.data[0].error_x.arrayminus[0] - (73.19 - 41.23)) < 1e-9)
    assert.equal(occSpec.data[0].customdata[0][0], '[41.23%, 91.87%]')

    // 2. Contrast Plotly chart: strictly zero-centered signed percentage points
    const conPanel = model.panels.find((p) => p.kind === 'range-intervals' && p.zeroCentered === true)
    assert.ok(conPanel, 'expected zero-centered contrast range-intervals panel')
    const conSpec = panelToPlotly(conPanel)
    assertNoNonFinite(conSpec)
    assert.equal(conSpec.layout.xaxis.ticksuffix, ' pp')
    assert.equal(conSpec.layout.xaxis.zeroline, true)
    assert.ok(Array.isArray(conSpec.layout.xaxis.range) && conSpec.layout.xaxis.range.length === 2)
    assert.ok(Math.abs(conSpec.layout.xaxis.range[0] + conSpec.layout.xaxis.range[1]) < 1e-9, 'contrast axis must be strictly zero-centered')
    assert.ok(conSpec.layout.xaxis.range[1] >= 56.78)
    assert.ok(conSpec.layout.shapes.some((s) => s.x0 === 0 && s.x1 === 0))
    assert.ok(Math.abs(conSpec.data[0].x[0] - (-34.56)) < 1e-9)
    assert.ok(Math.abs(conSpec.data[0].error_x.array[0] - (-12.34 - (-34.56))) < 1e-9)
    assert.ok(Math.abs(conSpec.data[0].error_x.arrayminus[0] - (-34.56 - (-56.78))) < 1e-9)
    assert.equal(conSpec.data[0].customdata[0][0], '[-56.78 pp, -12.34 pp]')

    // 3. Accessible HTML data tables via SSR without recomputation
    const markup = renderToStaticMarkup(createElement(ScientificVisualization, { model }))
    assert.ok(!markup.includes('No visual renderer is registered'))
    assert.ok(!markup.includes('NaN'))
    assert.ok(markup.includes('<table class="data-table">'))
    assert.ok(markup.includes('<th scope="col">Occupancy (%)</th>'))
    assert.ok(markup.includes('<th scope="col">Difference (pp)</th>'))
    assert.ok(markup.includes('73.19%'))
    assert.ok(markup.includes('[41.23%, 91.87%]'))
    assert.ok(markup.includes('21.45%'))
    assert.ok(markup.includes('-34.56 pp'))
    assert.ok(markup.includes('[-56.78 pp, -12.34 pp]'))
    assert.ok(!markup.includes('60.00%'), 'must not recompute 3/5 locally')
    assert.ok(!markup.includes('-51.74 pp'), 'must not recompute right_fraction - left_fraction locally')

    // 4. CSV export reproduces sentinel values verbatim even with empty request
    const csv = buildAnalysisCsv('descriptive.state_occupancy', {}, selected.result)
    assert.ok(csv.startsWith('record_type,group_or_contrast,state,left_group,right_group,'))
    assert.ok(csv.includes('occupancy,WT,open,,,independent,binary,observation,0.7319,73.19,%,0.4123,0.9187,41.23,91.87,'))
    assert.ok(csv.includes('occupancy,MUT,open,,,independent,binary,observation,0.2145,21.45,%,0.0812,0.4433,8.12,44.33,'))
    assert.ok(csv.includes('contrast,MUT_minus_WT,open,WT,MUT,independent,binary,observation,-0.3456,-34.56,pp,-0.5678,-0.1234,-56.78,-12.34,'))
    assert.equal(csv, buildAnalysisCsv('descriptive.state_occupancy', { states: ['wrong'] }, { result: selected.result }))
  } finally {
    if (previousLocation === undefined) delete globalThis.location
    else Object.defineProperty(globalThis, 'location', { configurable: true, value: previousLocation })
  }
})

test('state_occupancy workbench distinguishes measured zeros, unavailable estimates, weighted support, and duration reconciliation', () => {
  const result = {
    sampling_basis: 'weighted',
    event_mode: 'exclusive',
    unit_of_independence: 'unknown',
    target_state: 'open',
    categories: ['open', 'closed', 'rare'],
    alpha: 0.05,
    coverage: 0.95,
    time_unit: 'ns',
    reconciliation: {
      requested_count: 10,
      returned_count: 8,
      duplicate_observation_count: 0,
      selected_unique_count: 8,
      eligible_count: 6,
      excluded_count: 2,
      excluded_by_reason: { unknown_state: 2 },
      additional_flag_counts: {},
      eligible_duration: 12.5,
      excluded_duration: 3.0,
      unbridged_gap_duration: 1.5,
      gap_count: 1,
      restart_break_count: 0,
      overlapping_interval_count: 0,
    },
    groups: [
      {
        group: 'WT',
        support: {
          independent_unit: 'unknown',
          independent_unit_count: 0,
          eligible_observation_count: 6,
          point_estimate_support: 'evaluable_weight=4, concentration_count=1.6',
        },
        weighting: {
          weighted_available: true,
          evaluable_weight: 4.0,
          concentration_count: 1.6,
        },
        states: [
          {
            state: 'open',
            positive_count: 1,
            negative_count: 5,
            eligible_count: 6,
            excluded_count: 2,
            numerator_mass: 1.0,
            denominator_mass: 4.0,
            fraction: 0.25,
            unavailable_reason: null,
            is_measured_zero: false,
            interval: {
              low: null,
              high: null,
              coverage: 0.95,
              alpha: 0.05,
              method: 'none',
              scope: 'marginal',
              independent_unit: 'unknown',
              unit_count: null,
              unavailable_reason: 'weighted_effective_count_not_independent_interval',
            },
          },
          {
            state: 'rare',
            positive_count: 0,
            negative_count: 6,
            eligible_count: 6,
            excluded_count: 2,
            numerator_mass: 0.0,
            denominator_mass: 4.0,
            fraction: 0.0,
            unavailable_reason: null,
            is_measured_zero: true,
            interval: {
              low: null,
              high: null,
              coverage: 0.95,
              alpha: 0.05,
              method: 'none',
              scope: 'marginal',
              independent_unit: 'unknown',
              unit_count: null,
              unavailable_reason: 'unknown_dependence',
            },
          },
          {
            state: 'closed',
            positive_count: 0,
            negative_count: 0,
            eligible_count: 0,
            excluded_count: 8,
            numerator_mass: null,
            denominator_mass: null,
            fraction: null,
            unavailable_reason: 'missing_weights',
            is_measured_zero: false,
            interval: {
              low: null,
              high: null,
              coverage: 0.95,
              alpha: 0.05,
              method: 'none',
              scope: 'marginal',
              independent_unit: 'unknown',
              unit_count: null,
              unavailable_reason: 'missing_weights',
            },
          },
        ],
      },
    ],
    contrasts: [],
    diagnostics: ['concentration_count_distinct_from_temporal_ess'],
    warnings: [],
  }

  const model = buildVisualization('descriptive.state_occupancy', {}, result)
  const occPanel = model.panels.find((p) => p.kind === 'range-intervals')
  assert.ok(occPanel)
  // Unavailable state ('closed') is NOT fabricated as 0% on the chart; measured zero ('rare') IS plotted at 0%
  assert.equal(occPanel.items.length, 2)
  assert.deepEqual(occPanel.items.map((i) => i.estimate), [25, 0])
  const occSpec = panelToPlotly(occPanel)
  assertNoNonFinite(occSpec)
  assert.equal(occSpec.data[0].error_x.visible, false)
  assert.equal(occSpec.data[0].customdata[0][0], 'interval unavailable (weighted_effective_count_not_independent_interval)')
  assert.equal(occSpec.data[0].customdata[1][0], 'interval unavailable (unknown_dependence)')

  const markup = renderToStaticMarkup(createElement(ScientificVisualization, { model }))
  assert.ok(markup.includes('measured zero'))
  assert.ok(markup.includes('Unavailable (missing_weights)'))
  assert.ok(markup.includes('n_eff_w=1.6'))
  assert.ok(markup.includes('Covered duration (ns)'))
  assert.ok(!markup.includes('NaN'))

  const csv = buildAnalysisCsv('descriptive.state_occupancy', {}, result)
  assert.ok(csv.includes('missing_weights'))
  assert.ok(csv.includes(',1.6,'))
})

test('state_occupancy handles all-unavailable runs cleanly without chart NaN or crashes', () => {
  const emptyResult = {
    sampling_basis: 'independent',
    event_mode: 'binary',
    unit_of_independence: 'observation',
    target_state: 'open',
    categories: ['open'],
    alpha: 0.05,
    coverage: 0.95,
    reconciliation: {
      requested_count: 4,
      returned_count: 4,
      selected_unique_count: 4,
      eligible_count: 0,
      excluded_count: 4,
      excluded_by_reason: { unknown_state: 4 },
    },
    groups: [
      {
        group: 'all',
        support: { independent_unit: 'observation', independent_unit_count: 0, eligible_observation_count: 0 },
        states: [
          {
            state: 'open',
            positive_count: 0,
            negative_count: 0,
            eligible_count: 0,
            excluded_count: 4,
            fraction: null,
            unavailable_reason: 'no_eligible_data',
            is_measured_zero: false,
            interval: { low: null, high: null, method: 'none', scope: 'single_state', unavailable_reason: 'no_eligible_data' },
          },
        ],
      },
    ],
    contrasts: [],
    diagnostics: ['no_eligible_observations'],
    warnings: [],
  }
  const model = buildVisualization('descriptive.state_occupancy', {}, emptyResult)
  assert.equal(model.panels.some((p) => p.kind === 'range-intervals'), false)
  assert.ok(model.panels.some((p) => p.kind === 'summary-table'))
  const markup = renderToStaticMarkup(createElement(ScientificVisualization, { model }))
  assert.ok(markup.includes('Unavailable (no_eligible_data)'))
  assert.ok(!markup.includes('NaN'))
  const csv = buildAnalysisCsv('descriptive.state_occupancy', {}, emptyResult)
  assert.ok(csv.includes('no_eligible_data'))
})
