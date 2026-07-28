import assert from 'node:assert/strict'
import test from 'node:test'

import { nextPlatformStateAfterFailure } from '../node_modules/.tmp/status-tests/platformState.js'

test('refresh failure clears a previously ready platform state', () => {
  const readyState = {
    ready: { status: 'ready' },
    registry: { capabilities: [{ id: 'platform.status' }] },
  }

  assert.equal(nextPlatformStateAfterFailure(readyState), null)
})
