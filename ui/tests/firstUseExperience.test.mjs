import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import test from 'node:test'

const mainSource = readFileSync(resolve('src/main.tsx'), 'utf8')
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
  assert.doesNotMatch(mainSource, /window\.location/)
  assert.match(cssSource, /\.shell\.compact \.hero/)
  assert.match(cssSource, /\.shell\.compact h1/)
})

test('standalone toolkit does not invent a second BioModStack navigation system', () => {
  assert.doesNotMatch(mainSource, /Back to BioModStack/)
  assert.doesNotMatch(mainSource, /bms-return-link/)
  assert.doesNotMatch(cssSource, /\.bms-return-link/)
})
