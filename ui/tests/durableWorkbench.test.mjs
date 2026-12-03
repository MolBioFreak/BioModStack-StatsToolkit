import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import test from 'node:test'

import { ApiError, parseRunResponse } from '../node_modules/.tmp/status-tests/durableApi.js'
import {DurableWorkbenchController, readInitialRunIdFromLocation, readInitialViewModeFromLocation} from '../node_modules/.tmp/status-tests/durableWorkbench.js'

const defaultWorkspace = {
  workspace_id: 'ws_default',
  name: 'Default workspace',
  description: '',
  status: 'active',
  revision: 1,
  created_at: '2026-07-31T12:00:00Z',
  updated_at: '2026-07-31T12:00:00Z',
}
const projectWorkspace = {
  ...defaultWorkspace,
  workspace_id: 'ws_project',
  name: 'Project workspace',
}

function fixture(name) {
  return JSON.parse(readFileSync(resolve('tests', 'fixtures', name), 'utf8'))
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

function runSummary(id, workspaceId = 'ws_default', toolId = 'models.simple_ols', status = 'completed') {
  return {
    schema_version: '1.0',
    run_id: id,
    workspace_id: workspaceId,
    dataset_version_id: null,
    rerun_of_run_id: null,
    tool_id: toolId,
    tool_version: '1.0.0',
    status,
    created_at: '2026-07-31T12:00:00Z',
    started_at: '2026-07-31T12:00:00Z',
    completed_at: status === 'completed' ? '2026-07-31T12:00:01Z' : null,
    failed_at: status === 'completed' ? null : '2026-07-31T12:00:01Z',
  }
}

function runDetail(id, workspaceId = 'ws_default') {
  return {
    ...runSummary(id, workspaceId),
    tool: { id: 'models.simple_ols', version: '1.0.0' },
    dataset: null,
    request: { inputs: { x_values: [1, 2], y_values: [3, 5] } },
    parameters: { intercept: { value: true, source: 'method_fixed' } },
    population: { rows_total: 2, rows_used: 2, rows_excluded: 0, exclusion_reasons: {} },
    result: { method: 'statsmodels_ols', slope: 2 },
    diagnostics: [],
    warnings: [],
    provenance: {
      kernel: { module: 'models.linear', callable: 'simple_ols', version: '1.0.0' },
      engine: { package: 'statsmodels', method: 'statsmodels.api.OLS', version: '0.14.5' },
      runtime: { python: '3.12.0', numpy: '2.5.1', application: '1.0.0', source_revision: 'abc', image_digest: 'sha256:def' },
    },
    outputs: [],
    artifacts: [],
    storage_receipt: { artifact_id: `art_${id}`, sha256: 'a'.repeat(64), size_bytes: 10 },
  }
}

function baseApi(overrides = {}) {
  return {
    listWorkspaces: async () => ({ offset: 0, limit: 100, workspaces: [defaultWorkspace, projectWorkspace] }),
    createWorkspace: async ({ name, description }) => ({ ...projectWorkspace, name, description }),
    listDatasets: async (workspaceId) => ({ offset: 0, limit: 100, datasets: [] }),
    importDataset: async () => { throw new Error('not implemented') },
    getDataset: async () => { throw new Error('not implemented') },
    getDatasetPreview: async () => { throw new Error('not implemented') },
    createRun: async ({ workspaceId }) => runDetail('run_created', workspaceId),
    listRuns: async ({ workspaceId, offset = 0, limit = 10 }) => ({ offset, limit, runs: [] }),
    getRun: async (id) => runDetail(id),
    rerunRun: async (id) => runDetail(`${id}_rerun`),
    listRunArtifacts: async (id) => ({ run_id: id, artifacts: [] }),
    artifactUrl: (id) => `api/v1/artifacts/${id}`,
    ...overrides,
  }
}

test('initialization selects the explicit server default and loads its datasets and history', async () => {
  const calls = []
  const controller = new DurableWorkbenchController(baseApi({
    listDatasets: async (workspaceId) => {
      calls.push(['datasets', workspaceId])
      return { offset: 0, limit: 100, datasets: [] }
    },
    listRuns: async (filters) => {
      calls.push(['runs', filters.workspaceId])
      return { offset: filters.offset, limit: filters.limit, runs: [] }
    },
  }), { historyPageSize: 2 })

  await controller.initialize()

  assert.equal(controller.snapshot.workspaces.status, 'ready')
  assert.equal(controller.snapshot.activeWorkspaceId, 'ws_default')
  assert.equal(controller.snapshot.activeWorkspace?.name, 'Default workspace')
  assert.deepEqual(calls, [['datasets', 'ws_default'], ['runs', 'ws_default']])
  assert.equal(controller.snapshot.history.status, 'ready')
  assert.deepEqual(controller.snapshot.history.items, [])
})

test('workspace selection is server-backed and resets dataset run and history scope', async () => {
  const calls = []
  const controller = new DurableWorkbenchController(baseApi({
    listDatasets: async (workspaceId) => {
      calls.push(['datasets', workspaceId])
      return { offset: 0, limit: 100, datasets: [] }
    },
    listRuns: async (filters) => {
      calls.push(['runs', filters.workspaceId])
      return { offset: filters.offset, limit: filters.limit, runs: [] }
    },
  }))
  await controller.initialize()
  await controller.selectWorkspace('ws_project')

  assert.equal(controller.snapshot.activeWorkspaceId, 'ws_project')
  assert.equal(controller.snapshot.selectedDatasetVersionId, null)
  assert.equal(controller.snapshot.selectedRun, null)
  assert.equal(controller.snapshot.history.filters.workspaceId, 'ws_project')
  assert.deepEqual(calls.slice(-2), [['datasets', 'ws_project'], ['runs', 'ws_project']])
})

test('late dataset-import success is cancelled and cannot mutate an activated workspace', async () => {
  const pendingImport = deferred()
  let importSignal
  const controller = new DurableWorkbenchController(baseApi({
    importDataset: async ({ workspaceId }, signal) => {
      assert.equal(workspaceId, 'ws_default')
      importSignal = signal
      return pendingImport.promise
    },
  }))
  await controller.initialize()

  const importing = controller.importDataset('Old workspace data', { name: 'old.csv' })
  await new Promise((resolve) => setImmediate(resolve))
  assert.equal(controller.snapshot.datasetActionStatus, 'loading')

  await controller.selectWorkspace('ws_project')
  assert.equal(importSignal.aborted, true)
  assert.equal(controller.snapshot.datasetActionStatus, 'idle')
  assert.equal(controller.snapshot.datasetError, null)

  pendingImport.resolve({
    workspace_id: 'ws_default',
    dataset_id: 'ds_old',
    dataset_version_id: 'dsv_old',
    name: 'Old workspace data',
    shape: { rows: 1, columns: 1 },
    columns: [{ column_id: 'value', display_name: 'value' }],
    created_at: '2026-07-31T12:00:00Z',
  })
  await importing

  assert.equal(controller.snapshot.activeWorkspaceId, 'ws_project')
  assert.equal(controller.snapshot.datasetActionStatus, 'idle')
  assert.equal(controller.snapshot.selectedDatasetVersionId, null)
  assert.deepEqual(controller.snapshot.datasets.items, [])
})

test('late dataset-import failure is cancelled and cannot publish an error into an activated workspace', async () => {
  const pendingImport = deferred()
  let importSignal
  const controller = new DurableWorkbenchController(baseApi({
    importDataset: async (_input, signal) => {
      importSignal = signal
      return pendingImport.promise
    },
  }))
  await controller.initialize()

  const importing = controller.importDataset('Old workspace data', { name: 'old.csv' })
  await new Promise((resolve) => setImmediate(resolve))
  await controller.selectWorkspace('ws_project')
  pendingImport.reject(new Error('late failure from ws_default'))

  await assert.doesNotReject(importing)
  assert.equal(importSignal.aborted, true)
  assert.equal(controller.snapshot.activeWorkspaceId, 'ws_project')
  assert.equal(controller.snapshot.datasetActionStatus, 'idle')
  assert.equal(controller.snapshot.datasetError, null)
  assert.deepEqual(controller.snapshot.datasets.items, [])
})

test('guided execution creates a durable run in the active workspace and selects server artifacts', async () => {
  const calls = []
  const created = runDetail('run_created')
  const controller = new DurableWorkbenchController(baseApi({
    createRun: async (input) => {
      calls.push(['create', input])
      return created
    },
    listRunArtifacts: async (runId) => {
      calls.push(['artifacts', runId])
      return {
        run_id: runId,
        artifacts: [{ artifact_id: 'art_saved', kind: 'result', media_type: 'application/json', sha256: 'b'.repeat(64), size_bytes: 20 }],
      }
    },
    listRuns: async ({ workspaceId, offset, limit }) => {
      calls.push(['history', workspaceId])
      return { offset, limit, runs: [runSummary('run_created')] }
    },
  }))
  await controller.initialize()
  calls.length = 0

  const selected = await controller.createRun(
    'models.simple_ols',
    { x_values: [1, 2], y_values: [3, 5] },
  )

  assert.equal(selected.run_id, 'run_created')
  assert.equal(controller.snapshot.selectedRun.run_id, 'run_created')
  assert.equal(controller.snapshot.runArtifacts[0].artifact_id, 'art_saved')
  assert.deepEqual(calls, [
    ['create', {
      workspaceId: 'ws_default',
      toolId: 'models.simple_ols',
      inputs: { x_values: [1, 2], y_values: [3, 5] },
    }],
    ['artifacts', 'run_created'],
    ['history', 'ws_default'],
  ])
})

test('selected dataset inspection never masquerades inline guided values as dataset-backed execution', async () => {
  const imported = {
    workspace_id: 'ws_default', dataset_id: 'ds_large', dataset_version_id: 'dsv_large', name: 'Large values',
    shape: { rows: 3, columns: 1 }, columns: [{ column_id: 'value', display_name: 'value' }], created_at: '2026-07-31T12:00:00Z',
  }
  const submissions = []
  const controller = new DurableWorkbenchController(baseApi({
    listDatasets: async () => ({ offset: 0, limit: 100, datasets: [imported] }),
    getDataset: async () => imported,
    getDatasetPreview: async () => ({
      dataset_version_id: imported.dataset_version_id,
      offset: 0,
      limit: 10,
      total: 3,
      rows: [{ value: 1000 }, { value: 2000 }, { value: 3000 }],
    }),
    createRun: async (input) => {
      submissions.push(input)
      return runDetail('run_inline')
    },
  }))
  await controller.initialize()
  await controller.selectDataset(imported.dataset_version_id)

  await controller.createRun(
    'inference.one_sample_t',
    { values: [1, 2, 3, 4], reference_mean: 0 },
    imported.dataset_version_id,
  )

  assert.deepEqual(controller.snapshot.datasetPreview.rows, [
    { value: 1000 }, { value: 2000 }, { value: 3000 },
  ])
  assert.deepEqual(submissions, [{
    workspaceId: 'ws_default',
    toolId: 'inference.one_sample_t',
    inputs: { values: [1, 2, 3, 4], reference_mean: 0 },
  }])
})

test('dataset-bound execution submits a canonical DatasetCreateRunRequest without inline inputs', async () => {
  const calls = []
  const created = parseRunResponse(fixture('run-completed-dataset.json'))
  const controller = new DurableWorkbenchController(baseApi({
    createRun: async (input) => {
      calls.push(['create', input])
      return created
    },
    listRunArtifacts: async (runId) => {
      calls.push(['artifacts', runId])
      return {
        run_id: runId,
        artifacts: [{ artifact_id: 'art_ds', kind: 'result', media_type: 'application/json', sha256: 'c'.repeat(64), size_bytes: 42 }],
      }
    },
    listRuns: async ({ workspaceId, offset, limit }) => {
      calls.push(['history', workspaceId])
      return { offset, limit, runs: [runSummary(created.run_id, workspaceId, created.tool_id)] }
    },
  }))
  await controller.initialize()
  calls.length = 0

  const selected = await controller.createDatasetRun(
    'models.simple_ols',
    'dsv_regression_fixture',
    { x_values: ['col_x_fixture'], y_values: ['col_y_fixture'] },
    { missing_policy: 'error' },
  )

  assert.equal(selected.run_id, 'run_completed_dataset_fixture')
  assert.equal(controller.snapshot.selectedRun.dataset_version_id, 'dsv_regression_fixture')
  assert.equal(controller.snapshot.runArtifacts[0].artifact_id, 'art_ds')
  assert.deepEqual(calls, [
    ['create', {
      workspaceId: 'ws_default',
      toolId: 'models.simple_ols',
      datasetVersionId: 'dsv_regression_fixture',
      variables: { x_values: ['col_x_fixture'], y_values: ['col_y_fixture'] },
      parameters: { missing_policy: 'error' },
    }],
    ['artifacts', 'run_completed_dataset_fixture'],
    ['history', 'ws_default'],
  ])
  assert.equal('inputs' in calls[0][1], false)
})

test('guided durable rejection retains run identity status and safe message', async () => {
  const rejection = new ApiError('zero variance is not valid', 422, {
    run_id: 'run_rejected',
    status: 'rejected',
  })
  const rejected = { ...runDetail('run_rejected'), status: 'rejected', result: undefined, error: { code: 'validation_error', message: 'zero variance is not valid' } }
  const controller = new DurableWorkbenchController(baseApi({
    createRun: async () => { throw rejection },
    getRun: async () => rejected,
  }))
  await controller.initialize()

  await assert.rejects(
    controller.createRun('inference.one_sample_t', { values: [1, 1] }),
    /zero variance is not valid/,
  )

  assert.equal(controller.snapshot.selectedRun.run_id, 'run_rejected')
  assert.equal(controller.snapshot.selectedRun.status, 'rejected')
  assert.equal(controller.snapshot.executionFailure.runId, 'run_rejected')
  assert.equal(controller.snapshot.executionFailure.status, 'rejected')
  assert.equal(controller.snapshot.executionFailure.message, 'zero variance is not valid')
})

test('history filters and pagination issue new bounded server queries with UTC bounds', async () => {
  const queries = []
  const controller = new DurableWorkbenchController(baseApi({
    listRuns: async (filters) => {
      queries.push({ ...filters })
      const runs = filters.offset === 0
        ? [runSummary('run_1'), runSummary('run_2')]
        : [runSummary('run_3')]
      return { offset: filters.offset, limit: filters.limit, runs }
    },
  }), { historyPageSize: 2 })
  await controller.initialize()
  await controller.setHistoryFilters({
    toolId: 'models.simple_ols',
    status: 'completed',
    createdFrom: '2026-07-30T10:00:00Z',
    createdTo: '2026-07-31T10:00:00Z',
  })

  assert.equal(controller.snapshot.history.filters.toolId, 'models.simple_ols')
  assert.equal(controller.snapshot.history.filters.status, 'completed')
  assert.equal(controller.snapshot.history.filters.createdFrom, '2026-07-30T10:00:00Z')
  assert.equal(controller.snapshot.history.filters.createdTo, '2026-07-31T10:00:00Z')
  assert.equal(controller.snapshot.history.hasNext, true)
  await controller.nextHistoryPage()
  assert.equal(controller.snapshot.history.filters.offset, 2)
  assert.equal(controller.snapshot.history.items[0].run_id, 'run_3')
  assert.equal(controller.snapshot.history.hasNext, false)
  await controller.previousHistoryPage()
  assert.equal(controller.snapshot.history.filters.offset, 0)
  assert.deepEqual(queries.at(-1), {
    workspaceId: 'ws_default', toolId: 'models.simple_ols', status: 'completed',
    createdFrom: '2026-07-30T10:00:00Z', createdTo: '2026-07-31T10:00:00Z',
    offset: 0, limit: 2,
  })
})

test('a fresh controller reproduces a selected run only through GET run detail', async () => {
  const getCalls = []
  const api = baseApi({
    getRun: async (runId) => {
      getCalls.push(runId)
      return runDetail(runId)
    },
    listRunArtifacts: async (runId) => ({
      run_id: runId,
      artifacts: [{ artifact_id: `art_${runId}`, kind: 'result', media_type: 'application/json', sha256: 'a'.repeat(64), size_bytes: 10 }],
    }),
  })

  const first = new DurableWorkbenchController(api)
  await first.loadRun('run_saved')
  const reloaded = new DurableWorkbenchController(api)
  await reloaded.loadRun('run_saved')

  assert.deepEqual(getCalls, ['run_saved', 'run_saved'])
  assert.deepEqual(reloaded.snapshot.selectedRun, first.snapshot.selectedRun)
  assert.equal(reloaded.snapshot.runArtifacts[0].artifact_id, 'art_run_saved')
})

test('fresh controllers reload every real terminal outcome with identical deployment authority', async () => {
  for (const fixtureName of [
    'run-accepted.json',
    'run-completed.json',
    'run-completed-dataset.json',
    'run-runtime-rejected.json',
    'run-admission-rejected.json',
    'run-failed.json',
    'run-recovery-required-early.json',
    'run-recovery-required.json',
  ]) {
    const expected = parseRunResponse(fixture(fixtureName))
    const api = baseApi({ getRun: async () => parseRunResponse(fixture(fixtureName)) })
    const first = new DurableWorkbenchController(api)
    const reloaded = new DurableWorkbenchController(api)

    await first.loadRun(expected.run_id)
    await reloaded.loadRun(expected.run_id)

    assert.equal(reloaded.snapshot.selectedRun.status, expected.status)
    assert.deepEqual(reloaded.snapshot.selectedRun.deployment, expected.deployment)
    assert.deepEqual(reloaded.snapshot.selectedRun.provenance, expected.provenance)
    assert.deepEqual(reloaded.snapshot.selectedRun.error, expected.error)
    assert.deepEqual(reloaded.snapshot.selectedRun.recovery, expected.recovery)
  }
})

test('rerun posts to the server then reloads the returned run instead of recalculating', async () => {
  const calls = []
  const api = baseApi({
    getRun: async (runId) => {
      calls.push(['get', runId])
      return runDetail(runId)
    },
    rerunRun: async (runId, signal) => {
      calls.push(['rerun', runId])
      assert.ok(signal instanceof AbortSignal)
      return runDetail('run_new')
    },
  })
  const controller = new DurableWorkbenchController(api)
  await controller.loadRun('run_original')
  await controller.rerunSelected()

  assert.deepEqual(calls, [
    ['get', 'run_original'],
    ['rerun', 'run_original'],
    ['get', 'run_new'],
  ])
  assert.equal(controller.snapshot.selectedRun.run_id, 'run_new')
})

test('dataset-backed UI rerun reloads the authoritative child without creating a mixed request', async () => {
  const original = parseRunResponse(fixture('run-completed-dataset.json'))
  const childFixture = fixture('run-completed-dataset.json')
  childFixture.run_id = 'run_completed_dataset_rerun_fixture'
  childFixture.rerun_of_run_id = original.run_id
  const child = parseRunResponse(childFixture)
  const calls = []
  const controller = new DurableWorkbenchController(baseApi({
    getRun: async (runId) => {
      calls.push(['get', runId])
      return runId === original.run_id ? original : child
    },
    rerunRun: async (runId) => {
      calls.push(['rerun', runId])
      return child
    },
  }))

  await controller.loadRun(original.run_id)
  const selected = await controller.rerunSelected()

  assert.equal(selected.run_id, child.run_id)
  assert.equal(selected.rerun_of_run_id, original.run_id)
  assert.equal(selected.dataset_version_id, 'dsv_regression_fixture')
  assert.equal(selected.request.dataset_version_id, 'dsv_regression_fixture')
  assert.equal(selected.request.inputs, undefined)
  assert.deepEqual(calls, [
    ['get', original.run_id],
    ['rerun', original.run_id],
    ['get', child.run_id],
  ])
})

test('opening run B fences a late rerun response for run A from selection state', async () => {
  let resolveRerun
  const rerunResponse = new Promise((resolve) => { resolveRerun = resolve })
  const getCalls = []
  const controller = new DurableWorkbenchController(baseApi({
    getRun: async (runId) => {
      getCalls.push(runId)
      return runDetail(runId)
    },
    rerunRun: async () => rerunResponse,
  }))
  await controller.loadRun('run_A')

  const rerunning = controller.rerunSelected()
  await new Promise((resolve) => setImmediate(resolve))
  await controller.loadRun('run_B')
  assert.equal(controller.snapshot.selectedRun.run_id, 'run_B')

  resolveRerun(runDetail('run_A_rerun'))
  const staleResult = await rerunning

  assert.equal(staleResult, null)
  assert.equal(controller.snapshot.selectedRun.run_id, 'run_B')
  assert.equal(controller.snapshot.rerunStatus, 'idle')
  assert.deepEqual(getCalls, ['run_A', 'run_B'])
})

test('file import refreshes datasets and selects server-returned dataset identity', async () => {
  const calls = []
  const imported = {
    workspace_id: 'ws_default', dataset_id: 'ds_1', dataset_version_id: 'dsv_1', name: 'Measurements',
    shape: { rows: 2, columns: 2 }, columns: [], created_at: '2026-07-31T12:00:00Z',
  }
  const api = baseApi({
    importDataset: async ({ workspaceId, name, file }) => {
      calls.push(['import', workspaceId, name, file.name])
      return imported
    },
    listDatasets: async (workspaceId) => {
      calls.push(['list', workspaceId])
      return { offset: 0, limit: 100, datasets: [imported] }
    },
    getDataset: async (id) => ({ ...imported, dataset_version_id: id }),
    getDatasetPreview: async (id) => ({ dataset_version_id: id, offset: 0, limit: 10, total: 2, rows: [{ group: 'A', value: 1 }] }),
  })
  const controller = new DurableWorkbenchController(api)
  await controller.initialize()
  const file = new File(['group,value\nA,1\n'], 'measurements.csv', { type: 'text/csv' })
  await controller.importDataset('Measurements', file)

  assert.deepEqual(calls.slice(-3), [
    ['list', 'ws_default'],
    ['import', 'ws_default', 'Measurements', 'measurements.csv'],
    ['list', 'ws_default'],
  ])
  assert.equal(controller.snapshot.selectedDatasetVersionId, 'dsv_1')
  assert.equal(controller.snapshot.datasetDetail.dataset_version_id, 'dsv_1')
  assert.equal(controller.snapshot.datasetPreview.total, 2)
})

test('older workspace responses cannot overwrite a newer selected workspace', async () => {
  const pending = new Map()
  const deferred = (key) => new Promise((resolve) => pending.set(key, resolve))
  const api = baseApi({
    listDatasets: async (workspaceId) => deferred(`datasets:${workspaceId}`),
    listRuns: async ({ workspaceId, offset, limit }) => deferred(`runs:${workspaceId}`).then((runs) => ({ offset, limit, runs })),
  })
  const controller = new DurableWorkbenchController(api)
  const initializing = controller.initialize()
  await new Promise((resolve) => setImmediate(resolve))
  const switching = controller.selectWorkspace('ws_project')
  pending.get('datasets:ws_project')({ offset: 0, limit: 100, datasets: [] })
  pending.get('runs:ws_project')([runSummary('run_project', 'ws_project')])
  await switching
  pending.get('datasets:ws_default')({ offset: 0, limit: 100, datasets: [] })
  pending.get('runs:ws_default')([runSummary('run_old', 'ws_default')])
  await initializing

  assert.equal(controller.snapshot.activeWorkspaceId, 'ws_project')
  assert.equal(controller.snapshot.history.items[0].run_id, 'run_project')
})

test('controller refresh and remount never access browser persistence', async () => {
  const localStorageDescriptor = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
  const indexedDbDescriptor = Object.getOwnPropertyDescriptor(globalThis, 'indexedDB')
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, get() { throw new Error('localStorage accessed') } })
  Object.defineProperty(globalThis, 'indexedDB', { configurable: true, get() { throw new Error('indexedDB accessed') } })
  try {
    const first = new DurableWorkbenchController(baseApi())
    await first.initialize()
    const remounted = new DurableWorkbenchController(baseApi())
    await remounted.initialize()
    assert.equal(remounted.snapshot.activeWorkspaceId, 'ws_default')
  } finally {
    if (localStorageDescriptor) Object.defineProperty(globalThis, 'localStorage', localStorageDescriptor)
    else delete globalThis.localStorage
    if (indexedDbDescriptor) Object.defineProperty(globalThis, 'indexedDB', indexedDbDescriptor)
    else delete globalThis.indexedDB
  }
})

test('readInitialViewModeFromLocation enables focused run preview only when both run_id and view=run are set', () => {
  const prior = Object.getOwnPropertyDescriptor(globalThis, 'location')
  const setSearch = (search) => {
    Object.defineProperty(globalThis, 'location', { value: { search }, configurable: true })
  }
  try {
    setSearch('?run_id=run_abc123&view=run')
    assert.equal(readInitialRunIdFromLocation(), 'run_abc123')
    assert.equal(readInitialViewModeFromLocation(), 'run')

    setSearch('?run_id=run_abc123')
    assert.equal(readInitialViewModeFromLocation(), 'workbench')

    setSearch('?view=run')
    assert.equal(readInitialViewModeFromLocation(), 'workbench')

    setSearch('')
    assert.equal(readInitialViewModeFromLocation(), 'workbench')
  } finally {
    if (prior) Object.defineProperty(globalThis, 'location', prior)
    else delete globalThis.location
  }
})
