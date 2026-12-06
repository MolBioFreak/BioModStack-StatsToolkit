// Real App + GuidedToolForm in Chromium; only API transport is a fixture.
// Run: STATS_PLAYWRIGHT_MODULE=/absolute/path/to/playwright/index.mjs \
//      node --test tests/statsRefresh.browser.mjs (from ui/).
// Requires installed Playwright Chromium (or STATS_CHROMIUM_EXECUTABLE).
// Separate from the dependency-free npm test suite; no live writes or analyses.
import assert from 'node:assert/strict'
import { before, after, test } from 'node:test'
import { spawn } from 'node:child_process'
import { createServer } from 'node:net'
import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'

let browser, server, origin
before(async () => {
  const { chromium } = await import(process.env.STATS_PLAYWRIGHT_MODULE
    ? pathToFileURL(process.env.STATS_PLAYWRIGHT_MODULE).href : 'playwright')
  const socket = createServer()
  await new Promise(resolve => socket.listen(0, '127.0.0.1', resolve))
  const port = socket.address().port
  await new Promise(resolve => socket.close(resolve))
  origin = `http://127.0.0.1:${port}`
  server = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', String(port)], { stdio: 'pipe' })
  let output = ''
  server.stdout.on('data', chunk => { output += chunk })
  server.stderr.on('data', chunk => { output += chunk })
  for (let attempt = 0; attempt < 100; attempt++) {
    try { if ((await fetch(origin)).ok) break } catch {}
    if (server.exitCode !== null) throw new Error(output)
    await new Promise(resolve => setTimeout(resolve, 50))
  }
  assert.equal((await fetch(origin)).ok, true, output)
  browser = await chromium.launch({ headless: true, executablePath: process.env.STATS_CHROMIUM_EXECUTABLE, args: ['--no-sandbox'] })
})
after(async () => { await browser?.close(); server?.kill() })

const one = 'inference.one_sample_t'
const paired = 'inference.paired_t'
const summary = (id, version = '1.0.0') => ({ id, version, kind: 'tool', summary: id, contract_url: `/api/v1/tools/${id}`, execute_url: `/api/v1/tools/${id}/execute` })
const schema = {
  type: 'object', required: ['values'], properties: {
    values: { type: 'array', items: { type: 'number' } },
    alpha: { type: 'number' },
    alternative: { type: 'string', enum: ['two-sided', 'less', 'greater'] },
    native_options: { type: 'object' },
  },
}
const detail = tool => ({ api_version: 'v1', tool, request_schema: tool.id === paired
  ? { type: 'object', properties: { before: schema.properties.values, after: schema.properties.values, alpha: { type: 'number' } } }
  : schema, example_request: { values: [1, 2, 3], alpha: tool.version === '2.0.0' ? 0.1 : 0.05 }, execute_url: tool.execute_url })
function deferred() { let resolve; const promise = new Promise(r => { resolve = r }); return { promise, resolve } }
async function fixture(options = {}) {
  const context = await browser.newContext()
  const page = await context.newPage()
  const f = { page, context, tools: [summary(one), summary(paired)], counts: {}, posts: [], platformFailure: false, contractHook: null, catalogHook: null }
  page.on('pageerror', error => { f.pageError = error })
  await page.route('**/*', async route => {
    const request = route.request(), path = new URL(request.url()).pathname.replace(/^\/stats/, '')
    if (!path.startsWith('/api/') && !path.startsWith('/health/')) return route.continue()
    f.counts[path] = (f.counts[path] ?? 0) + 1
    if (request.method() !== 'GET') { f.posts.push(request.url()); return route.fulfill({ status: 500, json: { detail: 'Fixture forbids scientific execution/writes' } }) }
    if (path === '/api/v1/tools') {
      const snapshot = structuredClone(f.tools)
      await (f.catalogHook ?? options.catalogHook)?.(f.counts[path])
      return route.fulfill({ status: f.platformFailure ? 500 : 200, json: { api_version: 'v1', registry_version: 'fixture', tools: snapshot } })
    }
    if (path === '/health/live' || path === '/health/ready') return route.fulfill({ json: { status: 'ready', service: 'fixture', version: '1' } })
    if (path === '/api/v1/capabilities') return route.fulfill({ json: { api_version: 'v1', registry_version: 'fixture', capabilities: [] } })
    if (path.startsWith('/api/v1/tools/')) {
      const tool = structuredClone(f.tools.find(t => t.id === path.split('/').at(-1)) ?? summary(path.split('/').at(-1)))
      const response = await (f.contractHook ?? options.contractHook)?.(tool, f.counts[path])
      return route.fulfill(response ?? { json: detail(tool) })
    }
    const durable = options.durableResponse?.(path)
    if (durable) return route.fulfill(durable)
    // Unrelated durable reads remain read-only and empty, not mocked components.
    return route.fulfill({ json: { items: [], total: 0, offset: 0, limit: 100 } })
  })
  await page.goto(origin + (options.search ?? ''))
  return f
}
async function ready(f, selector = '#guided-values') { await f.page.locator(selector).waitFor(); await f.page.getByRole('button', { name: 'Refresh', exact: true }).waitFor(); await f.page.waitForFunction(() => !document.querySelector('.runtime-summary button').disabled) }
async function refresh(f) {
  await f.page.getByRole('button', { name: 'Refresh', exact: true }).click()
  await f.page.waitForFunction(() => !document.querySelector('.runtime-summary button').disabled)
  await f.page.waitForFunction(() => !document.body.innerText.includes('Loading analysis contract'))
}
async function json(f) { return JSON.parse(await f.page.locator('#advanced-input').inputValue()) }
async function finish(f) { assert.deepEqual(f.posts, []); assert.equal(f.pageError, undefined); await f.context.close() }
async function markForm(f) { await f.page.locator('.guided-form').evaluate(node => { node.dataset.fixtureMount = 'original' }) }
async function sameForm(f) { assert.equal(await f.page.locator('.guided-form').getAttribute('data-fixture-mount'), 'original') }

test('repeated same-contract metadata Refresh preserves native settings, raw JSON, invalid drafts and mount', async () => {
  const f = await fixture(); await ready(f)
  await f.page.locator('#guided-values').fill('10, 20, 30')
  await f.page.locator('#guided-alpha').fill('0.025')
  const request = await json(f)
  assert.deepEqual(request, { values: [10, 20, 30], alpha: 0.025 })
  await f.page.locator('summary').filter({ hasText: 'Advanced JSON request' }).click()
  const full = { ...request, alternative: 'greater', native_options: { nested: [1, false, null] }, untouched_native: { exact: 'retain' } }
  await f.page.locator('#advanced-input').fill(JSON.stringify(full))
  await f.page.getByRole('button', { name: 'Apply JSON to guided setup' }).click()
  await f.page.locator('#guided-values').fill('10, broken, 30')
  const raw = '{ "unapplied": [42], "alpha": 0.9 }'
  await f.page.locator('#advanced-input').fill(raw)
  await markForm(f)
  const contracts = f.counts[`/api/v1/tools/${one}`], metadata = f.counts['/api/v1/tools']
  for (let i = 0; i < 3; i++) {
    f.tools[0].summary = `fresh metadata ${i}`
    await refresh(f)
    console.log(JSON.stringify({ refresh: i + 1, extraContractGets: f.counts[`/api/v1/tools/${one}`] - contracts,
      guidedDraft: await f.page.locator('#guided-values').inputValue(), rawJson: await f.page.locator('#advanced-input').inputValue(),
      sameMount: await f.page.locator('.guided-form').getAttribute('data-fixture-mount') === 'original' }))
    assert.equal(await f.page.locator('#guided-values').inputValue(), '10, broken, 30')
    assert.equal(await f.page.locator('#advanced-input').inputValue(), raw)
    assert.equal(await f.page.locator('#guided-values').getAttribute('aria-invalid'), 'true')
    await sameForm(f)
  }
  assert.equal(f.counts[`/api/v1/tools/${one}`], contracts)
  assert.equal(f.counts['/api/v1/tools'], metadata + 3)
  // A successful typed edit still takes precedence over unapplied JSON, without trimming native keys.
  await f.page.locator('#guided-values').fill('11, 22, 33')
  assert.deepEqual(await json(f), { ...full, values: [11, 22, 33] })
  // Explicit Apply JSON still remounts/resets local invalid drafts.
  await f.page.locator('#advanced-input').fill('{"values":[7,8],"alpha":0.04}')
  await f.page.getByRole('button', { name: 'Apply JSON to guided setup' }).click()
  assert.equal(await f.page.locator('#guided-values').inputValue(), '7\n8')
  assert.equal(await f.page.locator('.guided-form').getAttribute('data-fixture-mount'), null)
  await finish(f)
})

test('delayed older initial metadata cannot rehydrate or discard later operator edits', async () => {
  const old = deferred(), seen = deferred()
  const f = await fixture({ catalogHook: async count => { if (count === 1) { seen.resolve(); await old.promise } } })
  await seen.promise; await ready(f)
  f.tools[0].version = '2.0.0'
  await refresh(f)
  assert.deepEqual(await json(f), { values: [], alpha: 0.1 })
  await f.page.locator('#guided-values').fill('55, 66')
  await f.page.locator('summary').filter({ hasText: 'Advanced JSON request' }).click()
  await f.page.locator('#advanced-input').fill('{"unapplied":true}')
  await markForm(f)
  const count = f.counts[`/api/v1/tools/${one}`]
  const settled = f.page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/tools')
  old.resolve()
  await settled
  await refresh(f)
  await sameForm(f)
  assert.equal(await f.page.locator('#guided-values').inputValue(), '55, 66')
  assert.equal(await f.page.locator('#advanced-input').inputValue(), '{"unapplied":true}')
  assert.equal(f.counts[`/api/v1/tools/${one}`], count)
  await finish(f)
})

test('same-tool Refresh while initial contract is delayed keeps that load and hydrates only once', async () => {
  const gate = deferred(), seen = deferred()
  const f = await fixture({ contractHook: async tool => { if (tool.id === one) { seen.resolve(); await gate.promise } } })
  await seen.promise
  await refreshMetadataOnly(f)
  await refreshMetadataOnly(f)
  assert.equal(f.counts[`/api/v1/tools/${one}`], 1)
  gate.resolve(); await ready(f)
  assert.deepEqual(await json(f), { values: [], alpha: 0.05 })
  await f.page.locator('#guided-values').fill('2, 4, 6')
  await refresh(f)
  assert.deepEqual(await json(f), { values: [2, 4, 6], alpha: 0.05 })
  await finish(f)
})
async function refreshMetadataOnly(f) {
  await f.page.waitForFunction(() => !document.querySelector('.runtime-summary button').disabled)
  await f.page.getByRole('button', { name: 'Refresh', exact: true }).click()
  await f.page.waitForFunction(() => !document.querySelector('.runtime-summary button').disabled)
}

test('actual tool/version changes rehydrate once and stale delayed contracts cannot overwrite newer edits', async () => {
  const gate = deferred(), seen = deferred()
  const f = await fixture(); await ready(f)
  await f.page.locator('#guided-values').fill('5, 9')
  f.contractHook = async tool => { if (tool.id === paired) { seen.resolve(); await gate.promise } }
  await f.page.getByRole('button', { name: /Paired comparison/ }).click()
  await seen.promise
  await f.page.getByRole('button', { name: /One-sample comparison/ }).click()
  await f.page.waitForFunction(() => !document.body.innerText.includes('Loading analysis contract'))
  assert.deepEqual(await json(f), { values: [], alpha: 0.05 })
  await f.page.locator('#guided-values').fill('99, 100')
  await markForm(f)
  const settled = f.page.waitForResponse(response => new URL(response.url()).pathname === `/api/v1/tools/${paired}`)
  gate.resolve(); await settled
  await refresh(f); await sameForm(f)
  assert.deepEqual(await json(f), { values: [99, 100], alpha: 0.05 })
  f.contractHook = null
  await f.page.getByRole('button', { name: /Paired comparison/ }).click()
  await ready(f, '#guided-before')
  assert.deepEqual(await json(f), { before: [], after: [], alpha: 0.05 })
  await f.page.getByRole('button', { name: /One-sample comparison/ }).click()
  await ready(f)
  await f.page.locator('#guided-values').fill('100, 200')
  const count = f.counts[`/api/v1/tools/${one}`]
  f.tools[0].version = '2.0.0'
  await refresh(f)
  assert.deepEqual(await json(f), { values: [], alpha: 0.1 })
  assert.equal(f.counts[`/api/v1/tools/${one}`], count + 1)
  await finish(f)
})

test('metadata failure and removal retain existing clear/fallback and recovery semantics', async () => {
  const f = await fixture(); await ready(f)
  f.platformFailure = true
  await refresh(f)
  await f.page.getByText(/Platform unavailable/).waitFor()
  assert.equal(await f.page.locator('.guided-form').count(), 0)
  f.platformFailure = false
  await refresh(f); await ready(f)
  assert.deepEqual(await json(f), { values: [], alpha: 0.05 })
  f.tools = [summary(paired)]
  await refresh(f); await ready(f, '#guided-before')
  assert.deepEqual(await json(f), { before: [], after: [], alpha: 0.05 })
  await finish(f)
})

test('contract URL changes reload through existing validation; wrong identity/execute URL never installs', async () => {
  const f = await fixture(); await ready(f)
  const count = f.counts[`/api/v1/tools/${one}`]
  f.tools[0].contract_url = '/api/v1/tools/wrong'
  await refresh(f)
  assert.equal(await f.page.locator('.guided-form').count(), 0)
  assert.equal(f.counts[`/api/v1/tools/${one}`], count)
  f.tools[0] = summary(one)
  f.contractHook = async tool => ({ json: { ...detail(tool), tool: summary(paired) } })
  await refresh(f)
  assert.equal(await f.page.locator('.guided-form').count(), 0)
  f.tools[0].version = '2.0.0'
  f.contractHook = async tool => ({ json: { ...detail(tool), execute_url: '/api/v1/tools/wrong/execute' } })
  await refresh(f)
  assert.equal(await f.page.locator('.guided-form').count(), 0)
  f.tools[0].version = '3.0.0'; f.contractHook = null
  await refresh(f); await ready(f)
  assert.deepEqual(await json(f), { values: [], alpha: 0.05 })
  await finish(f)
})

test('failed same-identity contract remains explicitly retryable by metadata Refresh', async () => {
  const f = await fixture({ contractHook: async () => ({ status: 500, json: { detail: 'Fixture contract unavailable' } }) })
  await f.page.waitForFunction(() => !document.querySelector('.runtime-summary button').disabled
    && !document.body.innerText.includes('Loading analysis contract'))
  assert.equal(await f.page.locator('.guided-form').count(), 0)
  assert.equal(f.counts[`/api/v1/tools/${one}`], 1)
  f.contractHook = async tool => ({ json: detail(tool) })
  await refresh(f); await ready(f)
  assert.deepEqual(await json(f), { values: [], alpha: 0.05 })
  assert.equal(f.counts[`/api/v1/tools/${one}`], 2)
  await f.page.locator('#guided-values').fill('5, 10')
  await refresh(f)
  assert.deepEqual(await json(f), { values: [5, 10], alpha: 0.05 })
  assert.equal(f.counts[`/api/v1/tools/${one}`], 2)
  await finish(f)
})

test('metadata failure cancels a delayed contract; recovery edits survive its eventual response', async () => {
  const gate = deferred(), seen = deferred()
  const f = await fixture({ contractHook: async (tool, count) => {
    if (tool.id === one && count === 1) { seen.resolve(); await gate.promise }
  } })
  await seen.promise
  f.platformFailure = true
  await refreshMetadataOnly(f)
  await f.page.getByText(/Platform unavailable/).waitFor()
  assert.equal(await f.page.locator('.guided-form').count(), 0)
  assert.equal(await f.page.getByText('Loading analysis contract…').count(), 0)
  f.platformFailure = false
  await refresh(f); await ready(f)
  await f.page.locator('#guided-values').fill('22, 44')
  await markForm(f)
  const settled = f.page.waitForResponse(response => new URL(response.url()).pathname === `/api/v1/tools/${one}`)
  gate.resolve(); await settled
  await refresh(f); await sameForm(f)
  assert.deepEqual(await json(f), { values: [22, 44], alpha: 0.05 })
  assert.equal(f.counts[`/api/v1/tools/${one}`], 2)
  await finish(f)
})

test('linked run reopens the saved result and its workspace beyond the first list page without executing', async () => {
  const run = JSON.parse(readFileSync(new URL('./fixtures/run-completed.json', import.meta.url), 'utf8'))
  run.workspace_id = run.request.workspace_id = 'ws_project'
  const workspace = { workspace_id: run.workspace_id, name: 'Linked workspace', status: 'archived', revision: 1, created_at: '2025-01-01', updated_at: '2025-01-02' }
  const body = {
    '/api/v1/workspaces': { workspaces: [{ ...workspace, workspace_id: 'ws_default', name: 'Default' }], offset: 0, limit: 100 },
    [`/api/v1/workspaces/${workspace.workspace_id}`]: workspace,
    [`/api/v1/runs/${run.run_id}`]: run,
    [`/api/v1/runs/${run.run_id}/artifacts`]: { run_id: run.run_id, artifacts: run.artifacts },
    '/api/v1/runs': { runs: [], offset: 0, limit: 10 },
    '/api/v1/datasets': { datasets: [], offset: 0, limit: 100 },
  }
  const f = await fixture({ search: `?run_id=${run.run_id}`, durableResponse: path => body[path] && { json: body[path] } })
  await f.page.locator('.run-receipt').waitFor({ timeout: 4000 })
  assert.match(await f.page.locator('.run-receipt').innerText(), /run_completed_fixture/)
  assert.equal(await f.page.locator('#workspace-select').inputValue(), workspace.workspace_id)
  assert.match(await f.page.locator('.saved-artifacts a').first().getAttribute('href'), /art_request_fixture/)
  await finish(f)
})

test('missing saved run is reported without opening or executing another run', async () => {
  const f = await fixture({ search: '?run_id=run_missing', durableResponse: path => path === '/api/v1/workspaces'
    ? { json: { workspaces: [], offset: 0, limit: 100 } }
    : path.startsWith('/api/v1/runs/run_missing') && { status: 404, json: { detail: 'run not found' } } })
  await f.page.getByRole('alert').filter({ hasText: /run not found/i }).waitFor({ timeout: 4000 })
  assert.equal(await f.page.locator('.run-receipt').count(), 0)
  await finish(f)
})
