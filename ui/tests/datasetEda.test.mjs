import assert from 'node:assert/strict'
import test from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import {
  DurableApi,
  parseDatasetProfile,
} from '../node_modules/.tmp/status-tests/durableApi.js'
import { DurableWorkbenchController } from '../node_modules/.tmp/status-tests/durableWorkbench.js'
import {
  MAX_SPLOM_COLUMNS,
  buildColumnCards,
  buildColumnDistributionSpec,
  buildFilterTransformSpec,
  buildMissingnessOverviewSpec,
  buildScatterSpec,
  buildSelectTransformSpec,
  buildSplomSpec,
} from '../node_modules/.tmp/status-tests/eda/datasetEdaModel.js'
import { DatasetEdaExplorer } from '../node_modules/.tmp/status-tests/eda/DatasetEdaExplorer.js'

function jsonResponse(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
  }
}

function deferred() {
  let resolve
  let reject
  const promise = new Promise((onResolve, onReject) => {
    resolve = onResolve
    reject = onReject
  })
  return { promise, resolve, reject }
}

const defaultWorkspace = {
  workspace_id: 'ws_default',
  name: 'Default workspace',
  description: '',
  status: 'active',
  revision: 1,
  created_at: '2026-11-29T00:00:00Z',
  updated_at: '2026-11-29T00:00:00Z',
}

const secondWorkspace = {
  ...defaultWorkspace,
  workspace_id: 'ws_second',
  name: 'Second workspace',
}

const sampleDataset = {
  workspace_id: 'ws_default',
  dataset_id: 'ds_bio',
  dataset_version_id: 'dsv_v1',
  name: 'Protein stability measurements',
  shape: { rows: 4, columns: 4 },
  columns: [
    {
      column_id: 'col_temp',
      source_name: 'temperature_c',
      display_name: 'Temperature (C)',
      physical_type: 'DOUBLE',
      semantic_type: 'continuous',
      nullable: false,
      missing_count: 0,
    },
    {
      column_id: 'col_yield',
      source_name: 'yield_mg',
      display_name: 'Yield (mg)',
      physical_type: 'DOUBLE',
      semantic_type: 'continuous',
      nullable: true,
      missing_count: 1,
    },
    {
      column_id: 'col_cohort',
      source_name: 'cohort',
      display_name: 'Cohort',
      physical_type: 'VARCHAR',
      semantic_type: 'categorical',
      nullable: false,
      missing_count: 0,
    },
    {
      column_id: 'col_flag',
      source_name: 'passed_qc',
      display_name: 'Passed QC',
      physical_type: 'BOOLEAN',
      semantic_type: 'boolean',
      nullable: false,
      missing_count: 0,
    },
  ],
  parent_version_id: null,
  created_at: '2026-11-29T00:00:00Z',
}

const sampleProfile = {
  dataset_version_id: 'dsv_v1',
  row_count: 4,
  columns: [
    {
      column_id: 'col_temp',
      name: 'temperature_c',
      physical_type: 'DOUBLE',
      missing_count: 0,
      distinct_count: 4,
      summary: { min: 25, max: 55, mean: 40, stddev: 12.9099 },
    },
    {
      column_id: 'col_yield',
      name: 'yield_mg',
      physical_type: 'DOUBLE',
      missing_count: 1,
      distinct_count: 3,
      summary: { min: 1.2, max: 4.8, mean: 3.0, stddev: 1.8 },
    },
    {
      column_id: 'col_cohort',
      name: 'cohort',
      physical_type: 'VARCHAR',
      missing_count: 0,
      distinct_count: 2,
      top_values: [
        { value: 'Control', count: 2 },
        { value: 'Variant', count: 2 },
      ],
    },
    {
      column_id: 'col_flag',
      name: 'passed_qc',
      physical_type: 'BOOLEAN',
      missing_count: 0,
      distinct_count: 2,
      top_values: [
        { value: 'true', count: 3 },
        { value: 'false', count: 1 },
      ],
    },
  ],
}

const samplePreview = {
  dataset_version_id: 'dsv_v1',
  offset: 0,
  limit: 100,
  total: 4,
  rows: [
    { temperature_c: 25, yield_mg: 1.2, cohort: 'Control', passed_qc: true },
    { temperature_c: 35, yield_mg: 3.0, cohort: 'Control', passed_qc: true },
    { temperature_c: 45, yield_mg: 4.8, cohort: 'Variant', passed_qc: true },
    { temperature_c: 55, yield_mg: null, cohort: 'Variant', passed_qc: false },
  ],
}

test('DurableApi.getDatasetProfile, getDatasetPreview sort params, and transformDataset match backend contracts', async () => {
  const calls = []
  const derived = {
    ...sampleDataset,
    dataset_version_id: 'dsv_v2',
    parent_version_id: 'dsv_v1',
    shape: { rows: 3, columns: 4 },
  }
  const api = new DurableApi(async (url, init = {}) => {
    calls.push({ url, init })
    if (url === 'api/v1/datasets/dsv_v1/profile') return jsonResponse(200, sampleProfile)
    if (url.startsWith('api/v1/datasets/dsv_v1/preview?')) return jsonResponse(200, samplePreview)
    if (url === 'api/v1/datasets/dsv_v1/transform') return jsonResponse(201, derived)
    throw new Error(`unexpected URL ${url}`)
  })

  const profile = await api.getDatasetProfile('dsv_v1')
  assert.equal(profile.row_count, 4)
  assert.equal(profile.columns[0].summary.mean, 40)
  assert.equal(profile.columns[2].top_values[0].value, 'Control')

  await api.getDatasetPreview('dsv_v1', { offset: 20, limit: 50, sortColumnId: 'col_temp', descending: true })
  assert.equal(
    calls[1].url,
    'api/v1/datasets/dsv_v1/preview?offset=20&limit=50&sort_column_id=col_temp&descending=true',
  )

  const filtered = await api.transformDataset('dsv_v1', {
    type: 'filter',
    column_id: 'col_yield',
    operator: 'not_null',
  })
  assert.equal(filtered.dataset_version_id, 'dsv_v2')
  assert.equal(calls[2].init.method, 'POST')
  const sentBody = JSON.parse(calls[2].init.body)
  assert.deepEqual(sentBody, {
    type: 'filter',
    column_id: 'col_yield',
    operator: 'not_null',
  })
  assert.equal('value' in sentBody, false)

  assert.throws(() => parseDatasetProfile({ dataset_version_id: 'dsv_v1', row_count: -1, columns: [] }), /Malformed dataset profile/)
  assert.throws(() => api.transformDataset('dsv_v1', { type: 'select', column_ids: [] }), /at least one column/)
})

test('DurableWorkbenchController fetches profile, pages preview, and transforms with stale-request fencing', async () => {
  const derived = {
    ...sampleDataset,
    dataset_version_id: 'dsv_v2',
    parent_version_id: 'dsv_v1',
    shape: { rows: 3, columns: 4 },
  }
  const datasetStore = { ws_default: [sampleDataset], ws_second: [] }
  const previewCalls = []
  const pendingTransform = deferred()
  let transformSignal
  let holdTransform = false

  const api = {
    listWorkspaces: async () => ({ offset: 0, limit: 100, workspaces: [defaultWorkspace, secondWorkspace] }),
    getWorkspace: async (id) => (id === 'ws_second' ? secondWorkspace : defaultWorkspace),
    createWorkspace: async () => defaultWorkspace,
    listDatasets: async (wsId) => ({ offset: 0, limit: 100, datasets: datasetStore[wsId] ?? [] }),
    importDataset: async () => sampleDataset,
    getDataset: async (id) => (id === 'dsv_v2' ? derived : sampleDataset),
    getDatasetPreview: async (id, opts) => {
      previewCalls.push({ id, opts })
      return { ...samplePreview, dataset_version_id: id, offset: opts.offset ?? 0, limit: opts.limit ?? 100 }
    },
    getDatasetProfile: async (id) => ({ ...sampleProfile, dataset_version_id: id }),
    transformDataset: async (_id, _spec, signal) => {
      transformSignal = signal
      if (holdTransform) return pendingTransform.promise
      datasetStore.ws_default = [derived, sampleDataset]
      return derived
    },
    createRun: async () => { throw new Error('unused') },
    listRuns: async () => ({ offset: 0, limit: 10, runs: [] }),
    getRun: async () => { throw new Error('unused') },
    rerunRun: async () => { throw new Error('unused') },
    listRunArtifacts: async () => ({ run_id: 'r', artifacts: [] }),
    artifactUrl: (id) => `api/v1/artifacts/${id}`,
  }

  const controller = new DurableWorkbenchController(api)
  await controller.initialize()
  await controller.selectDataset('dsv_v1')
  assert.equal(controller.snapshot.datasetProfileStatus, 'ready')
  assert.equal(controller.snapshot.datasetProfile.row_count, 4)

  await controller.loadDatasetPreview({ sortColumnId: 'col_temp', descending: true, limit: 25 })
  assert.equal(previewCalls.at(-1).opts.sortColumnId, 'col_temp')
  assert.equal(previewCalls.at(-1).opts.descending, true)
  assert.equal(controller.snapshot.datasetPreviewQuery.offset, 0)

  const created = await controller.transformSelectedDataset({
    type: 'filter',
    column_id: 'col_yield',
    operator: 'not_null',
  })
  assert.equal(created.dataset_version_id, 'dsv_v2')
  assert.equal(controller.snapshot.selectedDatasetVersionId, 'dsv_v2')
  assert.equal(controller.snapshot.datasetDetail.parent_version_id, 'dsv_v1')
  assert.equal(controller.snapshot.datasetProfile.dataset_version_id, 'dsv_v2')

  holdTransform = true
  const inflight = controller.transformSelectedDataset({ type: 'select', column_ids: ['col_temp'] })
  await new Promise((resolve) => setImmediate(resolve))
  await controller.selectWorkspace('ws_second')
  assert.equal(transformSignal.aborted, true)
  pendingTransform.resolve({ ...derived, dataset_version_id: 'dsv_stale' })
  const staleResult = await inflight
  assert.equal(staleResult, null)
  assert.equal(controller.snapshot.activeWorkspaceId, 'ws_second')
  assert.equal(controller.snapshot.selectedDatasetVersionId, null)
})

test('datasetEdaModel builds missingness, distribution, scatter, capped splom, and validated transforms', () => {
  const cards = buildColumnCards(sampleDataset, sampleProfile, samplePreview)
  assert.equal(cards.length, 4)
  const yieldCard = cards.find((c) => c.columnId === 'col_yield')
  assert.equal(yieldCard.nonNullCount, 3)
  assert.equal(yieldCard.missingPct, 25)
  assert.equal(yieldCard.median, 3.0)
  assert.equal(yieldCard.medianSource, 'preview')
  assert.equal(yieldCard.mean, 3.0)
  assert.equal(yieldCard.stddev, 1.8)

  const missingSpec = buildMissingnessOverviewSpec(cards, 4)
  assert.equal(missingSpec.data.length, 1)
  assert.equal(missingSpec.data[0].type, 'bar')
  assert.equal(missingSpec.data[0].orientation, 'h')
  assert.equal(missingSpec.data[0].y.at(-1), 'Yield (mg)')
  assert.equal(missingSpec.data[0].x.at(-1), 25)

  const histSpec = buildColumnDistributionSpec(yieldCard, samplePreview.rows)
  assert.equal(histSpec.data[0].type, 'histogram')
  assert.deepEqual(histSpec.data[0].x, [1.2, 3.0, 4.8])

  const cohortCard = cards.find((c) => c.columnId === 'col_cohort')
  const catSpec = buildColumnDistributionSpec(cohortCard, samplePreview.rows)
  assert.equal(catSpec.data[0].type, 'bar')
  assert.equal(catSpec.data[0].orientation, 'h')

  const tempCard = cards.find((c) => c.columnId === 'col_temp')
  const scatterGrouped = buildScatterSpec(samplePreview.rows, tempCard, yieldCard, cohortCard)
  assert.equal(scatterGrouped.data.length, 2)
  assert.equal(scatterGrouped.data[0].type, 'scatter')
  assert.equal(scatterGrouped.layout.showlegend, true)

  const scatterContinuous = buildScatterSpec(samplePreview.rows, tempCard, yieldCard, tempCard)
  assert.equal(scatterContinuous.data.length, 1)
  assert.equal(scatterContinuous.data[0].marker.colorscale, 'Viridis')

  const eightNumericCards = Array.from({ length: 8 }, (_, idx) => ({
    ...tempCard,
    columnId: `col_n${idx}`,
    displayName: `Metric ${idx}`,
    rowKey: 'temperature_c',
  }))
  const splomSpec = buildSplomSpec(samplePreview.rows, eightNumericCards, cohortCard)
  assert.equal(splomSpec.data.length, 1)
  assert.equal(splomSpec.data[0].type, 'splom')
  assert.equal(splomSpec.data[0].dimensions.length, MAX_SPLOM_COLUMNS)
  assert.equal(MAX_SPLOM_COLUMNS, 6)

  assert.deepEqual(
    buildFilterTransformSpec(sampleDataset.columns, {
      columnId: 'col_temp',
      operator: 'gte',
      rawValue: '35.5',
    }),
    { type: 'filter', column_id: 'col_temp', operator: 'gte', value: 35.5 },
  )
  assert.deepEqual(
    buildFilterTransformSpec(sampleDataset.columns, {
      columnId: 'col_cohort',
      operator: 'in',
      rawValue: 'Control, Variant',
    }),
    { type: 'filter', column_id: 'col_cohort', operator: 'in', value: ['Control', 'Variant'] },
  )
  const nullSpec = buildFilterTransformSpec(sampleDataset.columns, {
    columnId: 'col_yield',
    operator: 'not_null',
    rawValue: 'ignored',
  })
  assert.deepEqual(nullSpec, { type: 'filter', column_id: 'col_yield', operator: 'not_null' })
  assert.equal('value' in nullSpec, false)

  assert.throws(
    () => buildFilterTransformSpec(sampleDataset.columns, { columnId: 'col_temp', operator: 'gt', rawValue: 'abc' }),
    /finite numeric value/,
  )
  assert.deepEqual(
    buildSelectTransformSpec(sampleDataset.columns, ['col_temp', 'col_yield', 'col_temp']),
    { type: 'select', column_ids: ['col_temp', 'col_yield'] },
  )
  assert.throws(() => buildSelectTransformSpec(sampleDataset.columns, []), /at least one column/)
})

test('DatasetEdaExplorer renders all 3 tabs cleanly in SSR with table, profile cards, and explorer', () => {
  const baseProps = {
    dataset: { ...sampleDataset, parent_version_id: 'dsv_v0' },
    preview: samplePreview,
    profile: sampleProfile,
    previewStatus: 'ready',
    profileStatus: 'ready',
    profileError: null,
    previewQuery: { offset: 0, limit: 100, sortColumnId: null, descending: false },
    transformStatus: 'idle',
    transformError: null,
    onLoadPreview: () => undefined,
    onTransform: () => undefined,
  }

  const tableHtml = renderToStaticMarkup(createElement(DatasetEdaExplorer, { ...baseProps, initialTab: 'table' }))
  assert.ok(tableHtml.includes('Interactive Dataset EDA Explorer'))
  assert.ok(tableHtml.includes('Derived from'))
  assert.ok(tableHtml.includes('dsv_v0'))
  assert.ok(tableHtml.includes('Quick row search'))
  assert.ok(tableHtml.includes('Temperature (C)'))
  assert.ok(tableHtml.includes('25.0% null'))
  assert.ok(tableHtml.includes('Control'))

  const profileHtml = renderToStaticMarkup(createElement(DatasetEdaExplorer, { ...baseProps, initialTab: 'profiles' }))
  assert.ok(profileHtml.includes('Missingness overview bar chart across 4 columns'))
  assert.ok(profileHtml.includes('Histogram of Yield (mg)'))
  assert.ok(profileHtml.includes('Top values bar chart for Cohort'))
  assert.ok(profileHtml.includes('Median'))
  assert.ok(profileHtml.includes('Distinct'))

  const exploreHtml = renderToStaticMarkup(createElement(DatasetEdaExplorer, { ...baseProps, initialTab: 'explore' }))
  assert.ok(exploreHtml.includes('Scatter plot of Yield (mg) versus Temperature (C)'))
  assert.ok(exploreHtml.includes('Filter and slice into derived version'))
  assert.ok(exploreHtml.includes('Create filtered version'))
  assert.ok(exploreHtml.includes('Scatter matrix (SPLOM, up to 6 numeric)'))
})
