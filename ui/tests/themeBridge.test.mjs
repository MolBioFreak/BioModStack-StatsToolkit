import assert from 'node:assert/strict'
import test from 'node:test'

import {
  BMS_THEME_MESSAGE_TYPE,
  BMS_THEME_TOKEN_NAMES,
  parseBmsThemePayload,
} from '../node_modules/.tmp/status-tests/themeBridge.js'

function payload(theme) {
  return {
    type: BMS_THEME_MESSAGE_TYPE,
    theme,
    tokens: Object.fromEntries(BMS_THEME_TOKEN_NAMES.map((name) => [name, 'rgb(1 2 3)'])),
  }
}

test('accepts canonical hyphenated BioModStack theme identifiers', () => {
  const parsed = parseBmsThemePayload(payload('clean-light'), () => true)
  assert.equal(parsed?.theme, 'clean-light')
})

test('theme identifiers remain bounded and injection-safe', () => {
  assert.equal(parseBmsThemePayload(payload('../clean-light'), () => true), null)
  assert.equal(parseBmsThemePayload(payload('clean light'), () => true), null)
  assert.equal(parseBmsThemePayload(payload(`a${'b'.repeat(32)}`), () => true), null)
})
