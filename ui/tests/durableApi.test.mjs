import assert from 'node:assert/strict'
import test from 'node:test'

import {
  ApiError,
  DurableApi,
} from '../node_modules/.tmp/status-tests/durableApi.js'

function jsonResponse(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
  }
}

const workspace = {
  workspace_id: 'ws_default',
  name: 'Default workspace',
  description: '',
  status: 'active',
  revision: 1,
  created_at: '2026-07-31T12:00:00Z',
  updated_at: '2026-07-31T12:00:00Z',
}

const completedRun = {
  schema_version: '1.0',
  run_id: 'run_123',
  workspace_id: 'ws_default',
  status: 'completed',
  tool: { id: 'inference.one_sample_t', version: '1.0.0' },
  tool_id: 'inference.one_sample_t',
  tool_version: '1.0.0',
  dataset: null,
  request: { inputs: { values: [1, 2, 3], population_mean: 1 } },
  parameters: { alpha: { value: 0.05, source: 'defaulted' } },
  population: { rows_total: 3, rows_used: 3, rows_excluded: 0, exclusion_reasons: {} },
  result: { statistic: 1.5 },
  diagnostics: [],
  warnings: [],
  provenance: {
    kernel: { module: 'kernel.module', callable: 'one_sample_t', version: '1.0.0' },
    engine: { package: 'scipy', method: 'scipy.stats.ttest_1samp', version: '1.18.0' },
    runtime: { python: '3.12.0', numpy: '2.5.1', application: '1.0.0', source_revision: 'abc', image_digest: 'sha256:def' },
  },
  outputs: [],
  artifacts: [],
  storage_receipt: { artifact_id: 'art_result', sha256: 'a'.repeat(64), size_bytes: 120 },
  started_at: '2026-07-31T12:00:00Z',
  completed_at: '2026-07-31T12:00:01Z',
}

test('durable API uses bounded same-origin workspace and canonical run requests', async () => {
  const calls = []
  const api = new DurableApi(async (url, init = {}) => {
    calls.push({ url, init })
    if (url === 'api/v1/workspaces?offset=0&limit=100') {
      return jsonResponse(200, { offset: 0, limit: 100, workspaces: [workspace] })
    }
    if (url === 'api/v1/workspaces') {
      return jsonResponse(201, { ...workspace, workspace_id: 'ws_created', name: 'Process development' })
    }
    if (url === 'api/v1/runs') return jsonResponse(200, completedRun)
    throw new Error(`unexpected URL ${url}`)
  })

  const workspaces = await api.listWorkspaces()
  assert.equal(workspaces.workspaces[0].name, 'Default workspace')
  await api.createWorkspace({ name: 'Process development', description: 'DOE history' })
  const run = await api.createRun({
    workspaceId: 'ws_default',
    toolId: 'inference.one_sample_t',
    inputs: { values: [1, 2, 3], population_mean: 1 },
    datasetVersionId: 'dsv_measurements',
  })

  assert.equal(run.run_id, 'run_123')
  assert.equal(run.provenance.engine.package, 'scipy')
  assert.deepEqual(JSON.parse(calls[1].init.body), {
    name: 'Process development',
    description: 'DOE history',
  })
  assert.deepEqual(JSON.parse(calls[2].init.body), {
    schema_version: '1.0',
    workspace_id: 'ws_default',
    tool_id: 'inference.one_sample_t',
    inputs: { values: [1, 2, 3], population_mean: 1 },
    dataset_version_id: 'dsv_measurements',
  })
  assert.equal(calls[2].init.method, 'POST')
  assert.equal(calls[2].init.headers['Content-Type'], 'application/json')
})

test('history request encodes workspace tool status inclusive UTC bounds and bounded pagination', async () => {
  const calls = []
  const api = new DurableApi(async (url, init = {}) => {
    calls.push({ url, init })
    return jsonResponse(200, { offset: 20, limit: 10, runs: [] })
  })

  await api.listRuns({
    workspaceId: 'ws_default',
    toolId: 'models.simple_ols',
    status: 'recovery_required',
    createdFrom: '2026-07-30T10:00:00.123Z',
    createdTo: '2026-07-31T11:30:00Z',
    offset: 20,
    limit: 10,
  })

  assert.equal(
    calls[0].url,
    'api/v1/runs?workspace_id=ws_default&tool_id=models.simple_ols&status=recovery_required&created_from=2026-07-30T10%3A00%3A00.123Z&created_to=2026-07-31T11%3A30%3A00Z&offset=20&limit=10',
  )
  assert.equal(calls[0].init.method, 'GET')
  assert.throws(() => api.listRuns({ offset: 0, limit: 501 }), /limit must be between 1 and 100/)
  assert.throws(() => api.listRuns({ createdFrom: '2026-07-31T10:00:00+00:00' }), /strict UTC/)
  assert.throws(
    () => api.listRuns({ createdFrom: '2026-07-31T12:00:00Z', createdTo: '2026-07-31T11:00:00Z' }),
    /createdFrom must not be after createdTo/,
  )
})

test('dataset file import uses multipart fields and refreshable dataset URLs', async () => {
  const calls = []
  const dataset = {
    workspace_id: 'ws_default',
    dataset_id: 'ds_1',
    dataset_version_id: 'dsv_1',
    name: 'Measurements',
    shape: { rows: 2, columns: 2 },
    columns: [],
    created_at: '2026-07-31T12:00:00Z',
  }
  const api = new DurableApi(async (url, init = {}) => {
    calls.push({ url, init })
    if (init.method === 'POST') return jsonResponse(201, dataset)
    return jsonResponse(200, { offset: 0, limit: 100, datasets: [dataset] })
  })

  const file = new File(['group,value\nA,1\n'], 'measurements.csv', { type: 'text/csv' })
  const imported = await api.importDataset({ workspaceId: 'ws_default', name: 'Measurements', file })
  const listed = await api.listDatasets('ws_default')

  assert.equal(imported.dataset_version_id, 'dsv_1')
  assert.equal(calls[0].url, 'api/v1/datasets/import')
  assert.equal(calls[0].init.method, 'POST')
  assert.ok(calls[0].init.body instanceof FormData)
  assert.equal(calls[0].init.body.get('workspace_id'), 'ws_default')
  assert.equal(calls[0].init.body.get('name'), 'Measurements')
  assert.equal(calls[0].init.body.get('file').name, 'measurements.csv')
  assert.equal(calls[1].url, 'api/v1/datasets?workspace_id=ws_default&offset=0&limit=100')
  assert.equal(listed.datasets.length, 1)
})

test('run reload rerun artifact metadata and export URLs stay on exact API paths', async () => {
  const calls = []
  const api = new DurableApi(async (url, init = {}) => {
    calls.push({ url, init })
    if (url === 'api/v1/runs/run_123') return jsonResponse(200, completedRun)
    if (url === 'api/v1/runs/run_123/rerun') {
      return jsonResponse(200, { ...completedRun, run_id: 'run_456' })
    }
    if (url === 'api/v1/runs/run_123/artifacts') {
      return jsonResponse(200, {
        run_id: 'run_123',
        artifacts: [{ artifact_id: 'art_result', kind: 'result', media_type: 'application/json', sha256: 'a'.repeat(64), size_bytes: 120 }],
      })
    }
    throw new Error(`unexpected URL ${url}`)
  })

  assert.equal((await api.getRun('run_123')).run_id, 'run_123')
  assert.equal((await api.rerunRun('run_123')).run_id, 'run_456')
  assert.equal((await api.listRunArtifacts('run_123')).artifacts[0].artifact_id, 'art_result')
  assert.equal(api.artifactUrl('art_result'), 'api/v1/artifacts/art_result')
  assert.deepEqual(calls.map(({ url, init }) => [url, init.method]), [
    ['api/v1/runs/run_123', 'GET'],
    ['api/v1/runs/run_123/rerun', 'POST'],
    ['api/v1/runs/run_123/artifacts', 'GET'],
  ])
  assert.throws(() => api.artifactUrl('../outside'), /invalid artifact ID/)
})

test('structured failures retain safe detail durable run identity and terminal status', async () => {
  const api = new DurableApi(async () => jsonResponse(422, {
    detail: 't-test is undefined for zero-variance data',
    run_id: 'run_rejected',
    status: 'rejected',
    error: { code: 'validation_error', message: 't-test is undefined for zero-variance data' },
  }))

  await assert.rejects(
    api.createRun({ workspaceId: 'ws_default', toolId: 'inference.one_sample_t', inputs: { values: [1, 1] } }),
    (error) => {
      assert.ok(error instanceof ApiError)
      assert.equal(error.statusCode, 422)
      assert.equal(error.runId, 'run_rejected')
      assert.equal(error.runStatus, 'rejected')
      assert.equal(error.message, 't-test is undefined for zero-variance data')
      return true
    },
  )
})

test('malformed successful JSON is rejected instead of becoming UI authority', async () => {
  const api = new DurableApi(async () => jsonResponse(200, { workspaces: [{ name: 'Missing ID' }] }))
  await assert.rejects(() => api.listWorkspaces(), /Malformed workspace list response/)
})
