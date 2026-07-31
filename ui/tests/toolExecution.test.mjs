import assert from 'node:assert/strict'
import test from 'node:test'

import {
  createLatestRequestGuard,
  executeTool,
  formatJson,
  parseToolInput,
  toolApiUrl,
} from '../node_modules/.tmp/status-tests/toolExecution.js'

test('formats discovered examples as editable JSON', () => {
  assert.equal(formatJson({ values: [1, 2], alpha: 0.05 }), '{\n  "values": [\n    1,\n    2\n  ],\n  "alpha": 0.05\n}')
})

test('accepts only JSON objects as execution input', () => {
  assert.deepEqual(parseToolInput('{"values":[1,2]}'), { values: [1, 2] })
  assert.throws(() => parseToolInput('[1,2]'), /JSON object/)
  assert.throws(() => parseToolInput('null'), /JSON object/)
  assert.throws(() => parseToolInput('{broken'), /valid JSON/)
})

test('accepts only the exact same-origin URL for the selected tool', () => {
  const toolId = 'inference.one_sample_t'
  assert.equal(
    toolApiUrl(toolId, `/api/v1/tools/${toolId}`, 'contract'),
    `api/v1/tools/${toolId}`,
  )
  assert.equal(
    toolApiUrl(toolId, `/api/v1/tools/${toolId}/execute`, 'execute'),
    `api/v1/tools/${toolId}/execute`,
  )
  for (const unsafeUrl of [
    'https://attacker.example/collect',
    '//attacker.example/collect',
    '/api/v1/capabilities',
    `/api/v1/tools/${toolId}/execute?redirect=1`,
    '/api/v1/tools/inference.paired_t/execute',
  ]) {
    assert.throws(() => toolApiUrl(toolId, unsafeUrl, 'execute'), /invalid execution URL/)
  }
})

test('invalidating an in-flight request prevents stale scientific output', () => {
  const guard = createLatestRequestGuard()
  const firstRequestIsCurrent = guard.begin()
  assert.equal(firstRequestIsCurrent(), true)
  guard.invalidate()
  assert.equal(firstRequestIsCurrent(), false)
  const secondRequestIsCurrent = guard.begin()
  assert.equal(secondRequestIsCurrent(), true)
  assert.equal(firstRequestIsCurrent(), false)
})

test('posts the parsed object to the discovered execution URL', async () => {
  const calls = []
  const fetchImpl = async (url, init) => {
    calls.push({ url, init })
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({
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
        result: { statistic: 1.5 },
        provenance: {
          kernel: { module: 'kernel.module', callable: 'one_sample_t', version: '1.0.0' },
          engine: { package: 'scipy', method: 'scipy.stats.ttest_1samp', version: '1.18.0' },
          runtime: { python: '3.12', numpy: '2.5.1', application: '1.0.0', source_revision: 'abc', image_digest: 'sha256:def' },
        },
        artifacts: [],
        storage_receipt: { artifact_id: 'art_result', sha256: 'a'.repeat(64), size_bytes: 100 },
        started_at: '2026-07-31T12:00:00Z',
        completed_at: '2026-07-31T12:00:01Z',
      }),
    }
  }

  const result = await executeTool(
    'inference.one_sample_t',
    '/api/v1/tools/inference.one_sample_t/execute',
    '{"values":[1,2,3],"population_mean":1}',
    fetchImpl,
  )

  assert.equal(result.run_id, 'run_123')
  assert.equal(result.tool_id, 'inference.one_sample_t')
  assert.deepEqual(result.result, { statistic: 1.5 })
  assert.equal(result.storage_receipt.artifact_id, 'art_result')
  assert.equal(calls.length, 1)
  assert.equal(calls[0].url, 'api/v1/tools/inference.one_sample_t/execute')
  assert.equal(calls[0].init.method, 'POST')
  assert.equal(calls[0].init.headers.Accept, 'application/json')
  assert.equal(calls[0].init.headers['Content-Type'], 'application/json')
  assert.equal(calls[0].init.body, '{"values":[1,2,3],"population_mean":1}')
})

test('rejects a successful execution response that lacks durable run identity', async () => {
  const fetchImpl = async () => ({
    ok: true,
    status: 200,
    text: async () => JSON.stringify({ tool_id: 'inference.one_sample_t', result: { statistic: 1.5 } }),
  })

  await assert.rejects(
    executeTool(
      'inference.one_sample_t',
      '/api/v1/tools/inference.one_sample_t/execute',
      '{"values":[1,2,3],"population_mean":1}',
      fetchImpl,
    ),
    /Malformed run response/,
  )
})

test('surfaces structured API validation detail and durable rejected identity', async () => {
  const fetchImpl = async () => ({
    ok: false,
    status: 422,
    text: async () => JSON.stringify({
      detail: 't-test is undefined for zero-variance data',
      run_id: 'run_rejected',
      status: 'rejected',
    }),
  })

  await assert.rejects(
    executeTool(
      'inference.one_sample_t',
      '/api/v1/tools/inference.one_sample_t/execute',
      '{"values":[1,1]}',
      fetchImpl,
    ),
    (error) => {
      assert.match(error.message, /t-test is undefined for zero-variance data/)
      assert.equal(error.runId, 'run_rejected')
      assert.equal(error.runStatus, 'rejected')
      return true
    },
  )
})

test('preserves HTTP status when a proxy returns a non-JSON error', async () => {
  const fetchImpl = async () => ({
    ok: false,
    status: 413,
    text: async () => '<html>Request Entity Too Large</html>',
  })

  await assert.rejects(
    executeTool(
      'inference.one_sample_t',
      '/api/v1/tools/inference.one_sample_t/execute',
      '{"values":[1,2]}',
      fetchImpl,
    ),
    /Request failed with status 413 \(non-JSON response\)/,
  )
})
