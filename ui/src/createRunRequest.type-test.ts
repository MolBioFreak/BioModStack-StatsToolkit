import type { CreateRunRequest } from './durableApi.js'

const inline: CreateRunRequest = {
  workspaceId: 'ws_default',
  toolId: 'inference.one_sample_t',
  inputs: { values: [9, 10, 11], population_mean: 10 },
}

const dataset: CreateRunRequest = {
  workspaceId: 'ws_default',
  toolId: 'inference.one_sample_t',
  datasetVersionId: 'dsv_measurements',
  variables: { values: ['col_measurement'] },
  parameters: { population_mean: 10 },
}

// @ts-expect-error inline authority cannot carry dataset authority
const mixedInline: CreateRunRequest = { ...inline, datasetVersionId: 'dsv_measurements' }

// @ts-expect-error dataset authority cannot carry inline inputs
const mixedDataset: CreateRunRequest = { ...dataset, inputs: { values: [9, 10, 11] } }

void [inline, dataset, mixedInline, mixedDataset]