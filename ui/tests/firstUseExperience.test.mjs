import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import test from 'node:test'

const mainSource = readFileSync(resolve('src/main.tsx'), 'utf8')
const provenanceSource = readFileSync(resolve('src/RunProvenanceReceipt.tsx'), 'utf8')
const cssSource = readFileSync(resolve('src/index.css'), 'utf8')

test('first visit waits for real user input instead of auto-running example data', () => {
  assert.doesNotMatch(mainSource, /autoExecutedTool\.current/)
  assert.doesNotMatch(mainSource, /Live example visualization/)
  assert.doesNotMatch(mainSource, /Restore example values/)
  assert.match(mainSource, /Enter real measurements to generate diagnostics/)
  assert.match(mainSource, /No analysis has been run/)
})

test('workflow selection and real-data actions are visually explicit', () => {
  assert.match(mainSource, /Open workflow/)
  assert.match(mainSource, /Run analysis/)
  assert.match(cssSource, /\.tool-action/)
  assert.doesNotMatch(cssSource, /\.example-result-banner/)
})

test('application layout compacts the oversized standalone hero without route sniffing', () => {
  assert.match(mainSource, /className="shell compact"/)
  assert.doesNotMatch(mainSource, /window\.location\.(pathname|hostname)/)
  assert.match(cssSource, /\.shell\.compact \.hero/)
  assert.match(cssSource, /\.shell\.compact h1/)
})

test('standalone toolkit does not invent a second BioModStack navigation system', () => {
  assert.doesNotMatch(mainSource, /Back to BioModStack/)
  assert.doesNotMatch(mainSource, /bms-return-link/)
  assert.doesNotMatch(cssSource, /\.bms-return-link/)
})

test('durable workbench exposes workspace dataset history provenance and saved artifacts', () => {
  for (const label of [
    'Active workspace',
    'Create workspace',
    'Import dataset',
    'Run history',
    'Saved run receipt',
    'Saved artifacts',
    'Parameter provenance',
    'Source revision',
    'Image digest',
  ]) {
    assert.match(`${mainSource}\n${provenanceSource}`, new RegExp(label))
  }
  assert.match(mainSource, /DurableWorkbenchController/)
  assert.match(mainSource, /createRun/)
  assert.match(mainSource, /rerunSelected/)
  assert.match(mainSource, /artifactUrl/)
})

test('browser state is not persisted and local visualization export is clearly secondary', () => {
  assert.doesNotMatch(mainSource, /localStorage|indexedDB/)
  assert.match(mainSource, /Local visualization CSV/)
  assert.doesNotMatch(mainSource, /Download result JSON/)
  assert.doesNotMatch(mainSource, /Download request JSON/)
})

test('dataset upload supports Parquet/tabular formats and explicit column binding alongside direct guided inputs', () => {
  assert.match(mainSource, /accept="\.parquet,\.csv,\.tsv,\.jsonl,\.xlsx/)
  assert.match(mainSource, /Parquet, CSV, TSV, JSONL, or XLSX file/)
  assert.match(mainSource, /DatasetBindingForm/)
  assert.match(mainSource, /createDatasetRun/)
  assert.match(mainSource, /canVisualizeRun/)
  assert.match(mainSource, /Direct guided inputs/)
})

test('focused run preview mode renders saved run directly without workspace home chrome', () => {
  assert.match(mainSource, /readInitialViewModeFromLocation/)
  assert.match(mainSource, /data-stats-view="run"/)
  assert.match(mainSource, /Open full workbench/)
  assert.match(cssSource, /\.run-preview-shell/)
})
