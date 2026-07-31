import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import test from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import {
  ApiError,
  DurableApi,
  parseRunResponse,
} from '../node_modules/.tmp/status-tests/durableApi.js'
import { RunProvenanceReceipt } from '../node_modules/.tmp/status-tests/RunProvenanceReceipt.js'

function jsonResponse(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
  }
}

function fixture(name) {
  return JSON.parse(readFileSync(resolve('tests', 'fixtures', name), 'utf8'))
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
  dataset_version_id: null,
  status: 'completed',
  deployment: { source_revision: 'abc', image_digest: 'sha256:def' },
  tool: { id: 'inference.one_sample_t', version: '1.0.0' },
  tool_id: 'inference.one_sample_t',
  tool_version: '1.0.0',
  dataset: null,
  request: { dataset_version_id: null, inputs: { values: [1, 2, 3], population_mean: 1 } },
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
  const inlineRun = await api.createRun({
    workspaceId: 'ws_default',
    toolId: 'inference.one_sample_t',
    inputs: { values: [1, 2, 3], population_mean: 1 },
  })
  const datasetRun = await api.createRun({
    workspaceId: 'ws_default',
    toolId: 'inference.one_sample_t',
    datasetVersionId: 'dsv_measurements',
    variables: { values: ['col_measurement'] },
    parameters: { population_mean: 1 },
  })

  assert.equal(inlineRun.run_id, 'run_123')
  assert.equal(datasetRun.provenance.engine.package, 'scipy')
  assert.deepEqual(JSON.parse(calls[1].init.body), {
    name: 'Process development',
    description: 'DOE history',
  })
  assert.deepEqual(JSON.parse(calls[2].init.body), {
    schema_version: '1.0',
    workspace_id: 'ws_default',
    tool_id: 'inference.one_sample_t',
    inputs: { values: [1, 2, 3], population_mean: 1 },
  })
  assert.deepEqual(JSON.parse(calls[3].init.body), {
    schema_version: '1.0',
    workspace_id: 'ws_default',
    tool_id: 'inference.one_sample_t',
    dataset_version_id: 'dsv_measurements',
    variables: { values: ['col_measurement'] },
    parameters: { population_mean: 1 },
  })
  assert.equal(calls[3].init.method, 'POST')
  assert.equal(calls[3].init.headers['Content-Type'], 'application/json')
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

test('real API terminal outcome fixtures preserve exact deployment authority without fabricating execution provenance', async () => {
  const responses = new Map([
    ['run_completed_fixture', fixture('run-completed.json')],
    ['run_runtime_rejected_fixture', fixture('run-runtime-rejected.json')],
    ['run_admission_rejected_fixture', fixture('run-admission-rejected.json')],
    ['run_failed_fixture', fixture('run-failed.json')],
    ['run_recovery_required_fixture', fixture('run-recovery-required.json')],
  ])
  const api = new DurableApi(async (url) => {
    const runId = url.split('/').at(-1)
    return jsonResponse(200, responses.get(runId))
  })
  const expectedDeployment = {
    source_revision: '0123456789abcdef0123456789abcdef01234567',
    image_digest: `sha256:${'89abcdef'.repeat(8)}`,
  }

  const completed = await api.getRun('run_completed_fixture')
  assert.equal(completed.status, 'completed')
  assert.deepEqual(completed.deployment, expectedDeployment)
  assert.equal(completed.provenance.kernel.callable, 'one_sample_t')
  assert.equal(completed.provenance.engine.method, 'scipy.stats.ttest_1samp')
  assert.equal(completed.provenance.runtime.python, '3.12.13')
  assert.equal(completed.artifacts[0].size_bytes, 115)

  for (const runId of ['run_runtime_rejected_fixture', 'run_admission_rejected_fixture']) {
    const rejected = await api.getRun(runId)
    assert.equal(rejected.status, 'rejected')
    assert.deepEqual(rejected.deployment, expectedDeployment)
    assert.deepEqual(rejected.provenance, { runtime: expectedDeployment })
    assert.equal(rejected.tool_id, null)
    assert.equal(rejected.result, undefined)
  }

  const failed = await api.getRun('run_failed_fixture')
  assert.equal(failed.status, 'failed')
  assert.deepEqual(failed.deployment, expectedDeployment)
  assert.deepEqual(failed.provenance, { runtime: expectedDeployment })
  assert.equal(failed.error.code, 'execution_error')
  assert.equal(failed.error.message, 'The statistical execution could not be completed.')
  assert.equal(failed.error_storage_receipt.artifact_id, 'art_failed_error_fixture')

  const recovery = await api.getRun('run_recovery_required_fixture')
  assert.equal(recovery.status, 'recovery_required')
  assert.deepEqual(recovery.deployment, expectedDeployment)
  assert.equal(recovery.recovery.summary, 'Recorded execution evidence requires operator recovery.')
  assert.equal(recovery.recovery.explanation, 'A persisted result artifact failed integrity verification.')
})

test('accepted and early-recovery server envelopes preserve unavailable deployment authority', async () => {
  const responses = new Map([
    ['run_accepted_fixture', fixture('run-accepted.json')],
    ['run_recovery_required_early_fixture', fixture('run-recovery-required-early.json')],
  ])
  const api = new DurableApi(async (url) => jsonResponse(200, responses.get(url.split('/').at(-1))))

  const accepted = await api.getRun('run_accepted_fixture')
  assert.equal(accepted.status, 'accepted')
  assert.equal(accepted.deployment, null)

  const recovery = await api.getRun('run_recovery_required_early_fixture')
  assert.equal(recovery.status, 'recovery_required')
  assert.equal(recovery.deployment, null)
  assert.equal(recovery.recovery.summary, 'Recorded execution evidence requires operator recovery.')
  assert.equal(recovery.recovery.explanation, 'Execution stopped before result materialization began.')

  const acceptedMarkup = renderToStaticMarkup(createElement(RunProvenanceReceipt, { run: accepted }))
  const recoveryMarkup = renderToStaticMarkup(createElement(RunProvenanceReceipt, { run: recovery }))
  assert.doesNotMatch(acceptedMarkup, /Deployment runtime|Source revision|Image digest|unavailable/i)
  assert.match(recoveryMarkup, /Recovery required/)
  assert.match(recoveryMarkup, /Execution stopped before result materialization began\./)
  assert.doesNotMatch(recoveryMarkup, /Deployment runtime|Source revision|Image digest|unavailable/i)
})

test('lifecycle envelopes reject contradictory deployment availability', () => {
  const acceptedWithDeployment = fixture('run-accepted.json')
  acceptedWithDeployment.deployment = fixture('run-recovery-required.json').deployment
  assert.throws(() => parseRunResponse(acceptedWithDeployment), /Malformed run response/)

  const completedWithoutDeployment = fixture('run-completed.json')
  completedWithoutDeployment.deployment = null
  assert.throws(() => parseRunResponse(completedWithoutDeployment), /Malformed run response/)

  const partialRecoveryDeployment = fixture('run-recovery-required.json')
  partialRecoveryDeployment.deployment.image_digest = null
  assert.throws(() => parseRunResponse(partialRecoveryDeployment), /Malformed run response/)
})

test('completed dataset identities and request authority must be explicit and mutually consistent', () => {
  const inline = fixture('run-completed.json')
  assert.equal(parseRunResponse(inline).dataset_version_id, null)

  const dataset = fixture('run-completed-dataset.json')
  const parsed = parseRunResponse(dataset)
  assert.equal(parsed.dataset_version_id, 'dsv_regression_fixture')
  assert.equal(parsed.dataset.dataset_version_id, 'dsv_regression_fixture')
  assert.equal(parsed.request.dataset_version_id, 'dsv_regression_fixture')
  assert.equal(parsed.request.inputs, undefined)

  for (const mutate of [
    (run) => { delete run.dataset_version_id },
    (run) => { run.dataset_version_id = null },
    (run) => { run.dataset = null },
    (run) => { run.dataset.dataset_version_id = 'dsv_other' },
    (run) => { delete run.request.dataset_version_id },
    (run) => { run.request.dataset_version_id = 'dsv_other' },
    (run) => { delete run.request.variables },
    (run) => { run.request.variables = null },
    (run) => { run.request.inputs = { x_values: [1], y_values: [2] } },
  ]) {
    const response = fixture('run-completed-dataset.json')
    mutate(response)
    assert.throws(() => parseRunResponse(response), /Malformed run response/)
  }

  for (const mutate of [
    (run) => { delete run.dataset_version_id },
    (run) => { delete run.dataset },
    (run) => { delete run.request.dataset_version_id },
    (run) => { run.dataset = { dataset_version_id: 'dsv_unexpected' } },
    (run) => { run.request.dataset_version_id = 'dsv_unexpected' },
    (run) => { delete run.request.inputs },
    (run) => { run.request.variables = {} },
  ]) {
    const response = fixture('run-completed.json')
    mutate(response)
    assert.throws(() => parseRunResponse(response), /Malformed run response/)
  }
})

test('completed terminal outcome without a result cannot become UI authority', () => {
  const response = fixture('run-completed.json')
  delete response.result
  assert.throws(() => parseRunResponse(response), /Malformed run response/)
})

test('contradictory runtime and deployment identity cannot become UI authority', () => {
  const response = fixture('run-completed.json')
  response.provenance.runtime.source_revision = 'different-revision'
  assert.throws(() => parseRunResponse(response), /Malformed run response/)
})

test('every nonterminal status uses an explicit envelope and rejects terminal evidence', () => {
  for (const status of ['accepted', 'validating', 'prepared', 'running', 'materializing']) {
    const response = fixture('run-recovery-required.json')
    response.status = status
    response.deployment = status === 'accepted' ? null : response.deployment
    delete response.recovery
    response.failed_at = null
    const parsed = parseRunResponse(response)
    assert.equal(parsed.status, status)

    response.result = { fabricated: true }
    assert.throws(() => parseRunResponse(response), /Malformed run response/)
  }
})

test('terminal envelopes reject missing or contradictory durable evidence', () => {
  const mutations = [
    ['run-completed.json', (run) => { delete run.storage_receipt }],
    ['run-completed.json', (run) => { run.error = { code: 'execution_error', message: 'contradiction' } }],
    ['run-runtime-rejected.json', (run) => { delete run.error_storage_receipt }],
    ['run-runtime-rejected.json', (run) => { run.result = { fabricated: true } }],
    ['run-failed.json', (run) => { delete run.error }],
    ['run-failed.json', (run) => { delete run.error_storage_receipt }],
    ['run-failed.json', (run) => { run.provenance.kernel = { module: 'x', callable: 'x', version: 'x' } }],
    ['run-recovery-required.json', (run) => { delete run.recovery }],
    ['run-recovery-required.json', (run) => { run.error = { code: 'execution_error', message: 'contradiction' } }],
    ['run-recovery-required.json', (run) => { run.result = { fabricated: true } }],
  ]
  for (const [fixtureName, mutate] of mutations) {
    const response = fixture(fixtureName)
    mutate(response)
    assert.throws(() => parseRunResponse(response), /Malformed run response/, fixtureName)
  }
})

test('failed terminal errors must be bounded safe persisted strings', () => {
  for (const mutate of [
    (run) => { run.error.code = '../private-path' },
    (run) => { run.error.message = '' },
    (run) => { run.error.message = 'x'.repeat(1001) },
  ]) {
    const response = fixture('run-failed.json')
    mutate(response)
    assert.throws(() => parseRunResponse(response), /Malformed run response/)
  }
})

test('real API terminal outcomes render exact deployment identity and completed-only execution provenance', () => {
  const completed = renderToStaticMarkup(createElement(RunProvenanceReceipt, {
    run: parseRunResponse(fixture('run-completed.json')),
  }))
  const rejected = [
    fixture('run-runtime-rejected.json'),
    fixture('run-admission-rejected.json'),
  ].map((response) => renderToStaticMarkup(createElement(RunProvenanceReceipt, {
    run: parseRunResponse(response),
  })))
  const failed = renderToStaticMarkup(createElement(RunProvenanceReceipt, {
    run: parseRunResponse(fixture('run-failed.json')),
  }))
  const recovery = renderToStaticMarkup(createElement(RunProvenanceReceipt, {
    run: parseRunResponse(fixture('run-recovery-required.json')),
  }))

  for (const receipt of [completed, ...rejected, failed, recovery]) {
    assert.match(receipt, /Source revision/)
    assert.match(receipt, /0123456789abcdef0123456789abcdef01234567/)
    assert.match(receipt, /Image digest/)
    assert.match(receipt, /sha256:89abcdef89abcdef89abcdef89abcdef89abcdef89abcdef89abcdef89abcdef/)
  }
  assert.match(completed, /Kernel implementation/)
  assert.match(completed, /one_sample_t/)
  assert.match(completed, /Engine package/)
  assert.match(completed, /scipy\.stats\.ttest_1samp/)
  assert.match(completed, /Python/)
  assert.match(completed, /3\.12\.13/)
  for (const receipt of rejected) {
    assert.doesNotMatch(receipt, /Kernel implementation|Engine package|Python|NumPy|Application/)
    assert.doesNotMatch(receipt, /unavailable/)
  }
  assert.match(failed, /Persisted terminal error/)
  assert.match(failed, /execution_error/)
  assert.match(failed, /The statistical execution could not be completed\./)
  assert.match(recovery, /Recovery required/)
  assert.match(recovery, /Recorded execution evidence requires operator recovery\./)
  assert.match(recovery, /A persisted result artifact failed integrity verification\./)
})
