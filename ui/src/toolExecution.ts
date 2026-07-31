import { ApiError, parseRunResponse, type RunDetail } from './durableApi.js'

export type JsonObject = Record<string, unknown>

export type FetchResponse = {
  ok: boolean
  status: number
  text: () => Promise<string>
}

export type FetchLike = (
  url: string,
  init: {
    method: 'POST'
    headers: Record<string, string>
    body: string
  },
) => Promise<FetchResponse>

export type ToolUrlKind = 'contract' | 'execute'

export function formatJson(value: unknown): string {
  return JSON.stringify(value, null, 2)
}

export function parseToolInput(source: string): JsonObject {
  let value: unknown
  try {
    value = JSON.parse(source) as unknown
  } catch {
    throw new Error('Input must be valid JSON')
  }
  if (value === null || Array.isArray(value) || typeof value !== 'object') {
    throw new Error('Input must be a JSON object')
  }
  return value as JsonObject
}

export function toolApiUrl(toolId: string, candidate: string, kind: ToolUrlKind): string {
  const encodedToolId = encodeURIComponent(toolId)
  const expected = `/api/v1/tools/${encodedToolId}${kind === 'execute' ? '/execute' : ''}`
  if (candidate !== expected) {
    throw new Error(`invalid ${kind === 'execute' ? 'execution' : 'contract'} URL for ${toolId}`)
  }
  return candidate.slice(1)
}

export function createLatestRequestGuard(): {
  begin: () => () => boolean
  invalidate: () => void
} {
  let generation = 0
  return {
    begin() {
      const requestGeneration = ++generation
      return () => requestGeneration === generation
    },
    invalidate() {
      generation += 1
    },
  }
}

function responseDetail(body: unknown, status: number): string {
  if (body !== null && typeof body === 'object' && 'detail' in body) {
    const detail = (body as { detail: unknown }).detail
    return typeof detail === 'string' ? detail : JSON.stringify(detail)
  }
  return `Request failed with status ${status}`
}

function parseResponseBody(source: string, status: number, ok: boolean): unknown {
  try {
    return JSON.parse(source) as unknown
  } catch {
    if (!ok) {
      throw new Error(`Request failed with status ${status} (non-JSON response)`)
    }
    throw new Error(`Request succeeded with status ${status} but did not return JSON`)
  }
}

export async function executeTool(
  toolId: string,
  executeUrl: string,
  source: string,
  fetchImpl: FetchLike,
): Promise<RunDetail> {
  const inputs = parseToolInput(source)
  const validatedUrl = toolApiUrl(toolId, executeUrl, 'execute')
  const response = await fetchImpl(validatedUrl, {
    method: 'POST',
    headers: {
      Accept: 'application/json',
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(inputs),
  })
  const body = parseResponseBody(await response.text(), response.status, response.ok)
  if (!response.ok) {
    throw new ApiError(responseDetail(body, response.status), response.status, body)
  }
  return parseRunResponse(body)
}
