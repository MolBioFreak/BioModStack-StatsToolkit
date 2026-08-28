import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import test from 'node:test'

const bridgeSource = readFileSync(resolve('src/themeBridge.ts'), 'utf8')
const cssSource = readFileSync(resolve('src/index.css'), 'utf8')
const mainSource = readFileSync(resolve('src/main.tsx'), 'utf8')
const visualizationSource = readFileSync(resolve('src/ScientificVisualization.tsx'), 'utf8')

test('embedded toolkit validates a parent-owned semantic theme payload', () => {
  assert.match(bridgeSource, /event\.source !== targetWindow\.parent/)
  assert.match(bridgeSource, /event\.origin !== parentOrigin/)
  assert.match(bridgeSource, /css\.supports\('color'/)
  assert.match(bridgeSource, /BMS_THEME_TOKEN_NAMES/)
  assert.match(bridgeSource, /dataset\.bmsThemeSource = 'parent'/)
})

test('toolkit installs and removes the theme listener with the React lifecycle', () => {
  assert.match(mainSource, /installBmsThemeBridge/)
  assert.match(mainSource, /useEffect\(\(\) => installBmsThemeBridge\(\), \[\]\)/)
})

test('toolkit visual system is driven by BMS semantic variables', () => {
  for (const token of [
    '--bg-primary',
    '--bg-secondary',
    '--text-primary',
    '--text-secondary',
    '--accent-primary',
    '--border-primary',
    '--card-bg',
    '--success',
    '--warning',
    '--error',
  ]) assert.match(cssSource, new RegExp(`var\\(${token.replaceAll('-', '\\-')}`))
})

test('validated tool count remains server-authoritative rather than hard-coded', () => {
  assert.match(mainSource, /state\?\.catalog\.tools\.length/)
  assert.doesNotMatch(mainSource, />\s*9 validated tools\s*</)
})

test('scientific renderers use semantic theme tokens instead of literal colors', () => {
  assert.doesNotMatch(visualizationSource, /#[0-9a-f]{3,8}|rgba?\(|hsla?\(/i)
  assert.match(visualizationSource, /var\(--accent-primary\)/)
  assert.match(visualizationSource, /var\(--error\)/)
})
