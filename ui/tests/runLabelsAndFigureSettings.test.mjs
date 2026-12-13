import assert from 'node:assert/strict'
import test from 'node:test'

import { DurableApi } from '../node_modules/.tmp/status-tests/durableApi.js'
import { DurableWorkbenchController } from '../node_modules/.tmp/status-tests/durableWorkbench.js'
import {
  defaultInspectorState,
  diffInspectorState,
  figurePanelKey,
  isInspectorModified,
  mergeInspectorState,
} from '../node_modules/.tmp/status-tests/plotly/figureInspector.js'

const SAMPLE_DEPLOYMENT = {
  source_revision: '0123456789abcdef0123456789abcdef01234567',
  image_digest: 'sha256:' + 'ab'.repeat(32),
}

function completedRun(overrides = {}) {
  return {
    schema_version: '1.0',
    run_id: 'run_label_1',
    workspace_id: 'ws_default',
    dataset_version_id: null,
    rerun_of_run_id: null,
    tool_id: 'inference.one_sample_t',
    tool_version: '1.0.0',
    status: 'completed',
    title: 'Baseline Check',
    notes: 'Initial comparison notes',
    figure_settings: {},
    revision: 2,
    created_at: '2026-12-13T10:00:00Z',
    started_at: '2026-12-13T10:00:00Z',
    completed_at: '2026-12-13T10:00:01Z',
    failed_at: null,
    deployment: SAMPLE_DEPLOYMENT,
    provenance: {
      kernel: { module: 't_tests', callable: 'one_sample_t', version: '1.0.0' },
      engine: { package: 'scipy', method: 'ttest_1samp', version: '1.14.0' },
      runtime: {
        python: '3.12.13',
        numpy: '2.1.0',
        application: '1.0.0',
        ...SAMPLE_DEPLOYMENT,
      },
    },
    request: { dataset_version_id: null, inputs: { values: [1, 2, 3], population_mean: 2 } },
    dataset: null,
    result: { statistic: 0, p_value: 1 },
    storage_receipt: { artifact_id: 'art_1', sha256: 'cd'.repeat(32), size_bytes: 128 },
    ...overrides,
  }
}

test('figureInspector diff, merge, and caption modification tracking work cleanly', () => {
  const panel = { kind: 'group-comparison', title: 'Auto Title', purpose: 'Compare groups' }
  assert.equal(figurePanelKey(panel, 0), '0:group-comparison')
  const baseline = defaultInspectorState(panel)
  assert.equal(baseline.caption, '')

  const custom = mergeInspectorState(baseline, {
    title: 'Saved Custom Title',
    caption: 'Figure 1B: two-sided comparison.',
    palette: 'viridis',
  })
  assert.equal(isInspectorModified(custom, baseline), true)
  const diff = diffInspectorState(custom, baseline)
  assert.deepEqual(diff, {
    title: 'Saved Custom Title',
    caption: 'Figure 1B: two-sided comparison.',
    palette: 'viridis',
  })
  assert.deepEqual(diffInspectorState(baseline, baseline), {})
})

test('DurableApi sends title/notes on createRun and PATCHes run metadata cleanly', async () => {
  const calls = []
  const api = new DurableApi(async (url, init) => {
    calls.push({ url, method: init?.method ?? 'GET', body: init?.body ? JSON.parse(String(init.body)) : null })
    if (init?.method === 'POST') {
      return { ok: true, status: 200, text: async () => JSON.stringify(completedRun()) }
    }
    if (init?.method === 'PATCH') {
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify(completedRun({
          title: 'Renamed Figure',
          notes: 'Updated caption',
          figure_settings: { '0:group-comparison': { title: 'Custom Plot', caption: 'Plot note' } },
          revision: 3,
        })),
      }
    }
    throw new Error(`unexpected call: ${url}`)
  })

  const created = await api.createRun({
    workspaceId: 'ws_default',
    toolId: 'inference.one_sample_t',
    inputs: { values: [1, 2, 3], population_mean: 2 },
    title: '  Baseline Check  ',
    notes: '  Initial comparison notes ',
  })
  assert.equal(created.title, 'Baseline Check')
  assert.equal(calls[0].body.title, 'Baseline Check')
  assert.equal(calls[0].body.notes, 'Initial comparison notes')

  const patched = await api.updateRunMetadata('run_label_1', {
    title: 'Renamed Figure',
    notes: 'Updated caption',
    figureSettingsPatch: { '0:group-comparison': { title: 'Custom Plot', caption: 'Plot note' } },
    expectedRevision: 2,
  })
  assert.equal(calls[1].method, 'PATCH')
  assert.equal(calls[1].url, 'api/v1/runs/run_label_1')
  assert.equal(calls[1].body.expected_revision, 2)
  assert.equal(patched.title, 'Renamed Figure')
  assert.deepEqual(patched.figure_settings, { '0:group-comparison': { title: 'Custom Plot', caption: 'Plot note' } })
})

test('DurableWorkbenchController.updateRunMetadata updates selectedRun and history row in sync', async () => {
  const initialRun = completedRun()
  const updatedRun = completedRun({ title: 'Synced Title', notes: 'Synced notes', revision: 3 })
  const controller = new DurableWorkbenchController({
    listWorkspaces: async () => ({
      offset: 0,
      limit: 100,
      workspaces: [{ workspace_id: 'ws_default', name: 'Default', description: '', status: 'active', revision: 1, created_at: '2026-12-13T00:00:00Z', updated_at: '2026-12-13T00:00:00Z' }],
    }),
    getWorkspace: async () => ({ workspace_id: 'ws_default', name: 'Default', description: '', status: 'active', revision: 1, created_at: '2026-12-13T00:00:00Z', updated_at: '2026-12-13T00:00:00Z' }),
    createWorkspace: async () => { throw new Error('unused') },
    listDatasets: async () => ({ offset: 0, limit: 100, datasets: [] }),
    importDataset: async () => { throw new Error('unused') },
    getDataset: async () => { throw new Error('unused') },
    getDatasetPreview: async () => { throw new Error('unused') },
    createRun: async () => initialRun,
    listRuns: async () => ({ offset: 0, limit: 10, runs: [initialRun] }),
    getRun: async () => initialRun,
    rerunRun: async () => initialRun,
    listRunArtifacts: async () => ({ run_id: 'run_label_1', artifacts: [] }),
    artifactUrl: (id) => `api/v1/artifacts/${id}`,
    updateRunMetadata: async () => updatedRun,
  })
  await controller.initialize('run_label_1')
  assert.equal(controller.snapshot.selectedRun?.title, 'Baseline Check')

  await controller.updateRunMetadata('run_label_1', { title: 'Synced Title', notes: 'Synced notes' })
  assert.equal(controller.snapshot.selectedRun?.title, 'Synced Title')
  assert.equal(controller.snapshot.history.items[0]?.title, 'Synced Title')
  assert.equal(controller.snapshot.history.items[0]?.notes, 'Synced notes')
  controller.dispose()
})
