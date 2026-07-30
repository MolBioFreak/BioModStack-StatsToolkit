import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import test from 'node:test'

const mainSource = readFileSync(resolve('src/main.tsx'), 'utf8')
const cssSource = readFileSync(resolve('src/index.css'), 'utf8')

test('first visit automatically renders a validated example visualization', () => {
  assert.match(mainSource, /autoExecutedTool\.current/)
  assert.match(mainSource, /void runSelectedTool\(\)/)
  assert.match(mainSource, /Live example visualization/)
  assert.ok(
    mainSource.indexOf('<ScientificVisualization') < mainSource.indexOf('<GuidedToolForm'),
    'visualization must be presented before the long configuration form',
  )
})

test('workflow selection and custom-data actions are visually explicit', () => {
  assert.match(mainSource, /Open workflow/)
  assert.match(mainSource, /Use my data/)
  assert.match(mainSource, /scrollIntoView/)
  assert.match(cssSource, /\.tool-action/)
  assert.match(cssSource, /\.example-result-banner/)
})

test('application layout compacts the oversized standalone hero without route sniffing', () => {
  assert.match(mainSource, /className="shell compact"/)
  assert.doesNotMatch(mainSource, /window\.location/)
  assert.match(cssSource, /\.shell\.compact \.hero/)
  assert.match(cssSource, /\.shell\.compact h1/)
})

test('standalone toolkit keeps a visible path back to the BioModStack plane', () => {
  assert.match(mainSource, /<a className="bms-return-link" href="\/">/)
  assert.match(mainSource, /Back to BioModStack/)
  assert.doesNotMatch(mainSource, /target="_blank"/)
  assert.match(cssSource, /\.bms-return-link/)
})
