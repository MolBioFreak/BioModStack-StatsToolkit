import assert from 'node:assert/strict'
import test from 'node:test'

import {
  BMS_THEME_MESSAGE_TYPE,
  BMS_THEME_READY_MESSAGE_TYPE,
  BMS_THEME_TOKEN_NAMES,
  installBmsThemeBridge,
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

test('embedded child announces listener readiness to the exact referrer origin', () => {
  const calls = []
  const listeners = new Map()
  const parent = {
    postMessage(message, origin) { calls.push({ message, origin, listenerInstalled: listeners.has('message') }) },
  }
  const child = {
    parent,
    document: { referrer: 'http://127.0.0.1:5173/stats', documentElement: {} },
    CSS: { supports: () => true },
    addEventListener(type, listener) { listeners.set(type, listener) },
    removeEventListener(type, listener) { if (listeners.get(type) === listener) listeners.delete(type) },
  }
  const dispose = installBmsThemeBridge(child)
  assert.deepEqual(calls, [{
    message: { type: BMS_THEME_READY_MESSAGE_TYPE },
    origin: 'http://127.0.0.1:5173',
    listenerInstalled: true,
  }])
  dispose()
  assert.equal(listeners.has('message'), false)
})
