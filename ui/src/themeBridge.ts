export const BMS_THEME_MESSAGE_TYPE = 'bms-theme-v1' as const
export const BMS_THEME_READY_MESSAGE_TYPE = 'bms-theme-ready-v1' as const

export const BMS_THEME_TOKEN_NAMES = [
  '--bg-primary',
  '--bg-secondary',
  '--bg-tertiary',
  '--bg-gradient-from',
  '--bg-gradient-via',
  '--bg-gradient-to',
  '--text-primary',
  '--text-secondary',
  '--text-muted',
  '--accent-primary',
  '--accent-secondary',
  '--accent-gradient-from',
  '--accent-gradient-to',
  '--border-primary',
  '--border-secondary',
  '--nav-bg',
  '--card-bg',
  '--card-hover',
  '--success',
  '--warning',
  '--error',
  '--link',
  '--link-hover',
] as const

export type BmsThemeTokenName = (typeof BMS_THEME_TOKEN_NAMES)[number]
export type BmsThemePayload = {
  type: typeof BMS_THEME_MESSAGE_TYPE
  theme: string
  tokens: Record<BmsThemeTokenName, string>
}

const THEME_ID = /^[a-z][a-z0-9_-]{0,31}$/

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

export function parseBmsThemePayload(
  value: unknown,
  supportsColor: (value: string) => boolean,
): BmsThemePayload | null {
  if (!isRecord(value) || value.type !== BMS_THEME_MESSAGE_TYPE) return null
  if (typeof value.theme !== 'string' || !THEME_ID.test(value.theme)) return null
  if (!isRecord(value.tokens)) return null
  if (Object.keys(value.tokens).length !== BMS_THEME_TOKEN_NAMES.length) return null
  const tokens = {} as Record<BmsThemeTokenName, string>
  for (const name of BMS_THEME_TOKEN_NAMES) {
    const token = value.tokens[name]
    if (typeof token !== 'string') return null
    const normalized = token.trim()
    if (!normalized || normalized.length > 128 || !supportsColor(normalized)) return null
    tokens[name] = normalized
  }
  return { type: BMS_THEME_MESSAGE_TYPE, theme: value.theme, tokens }
}

export function applyBmsThemePayload(
  root: Pick<HTMLElement, 'dataset' | 'style'>,
  payload: BmsThemePayload,
): void {
  root.dataset.theme = payload.theme
  root.dataset.bmsThemeSource = 'parent'
  for (const name of BMS_THEME_TOKEN_NAMES) root.style.setProperty(name, payload.tokens[name])
}

export function installBmsThemeBridge(targetWindow: Window = window): () => void {
  if (targetWindow.parent === targetWindow) return () => undefined
  let parentOrigin: string | null = null
  try {
    parentOrigin = targetWindow.document.referrer
      ? new URL(targetWindow.document.referrer).origin
      : null
  } catch {
    parentOrigin = null
  }
  const listener = (event: MessageEvent<unknown>) => {
    if (event.source !== targetWindow.parent || !parentOrigin || event.origin !== parentOrigin) return
    const css = (targetWindow as Window & { CSS: { supports(property: string, value: string): boolean } }).CSS
    const payload = parseBmsThemePayload(event.data, (color) => css.supports('color', color))
    if (payload) applyBmsThemePayload(targetWindow.document.documentElement, payload)
  }
  targetWindow.addEventListener('message', listener)
  if (parentOrigin) {
    targetWindow.parent.postMessage({ type: BMS_THEME_READY_MESSAGE_TYPE }, parentOrigin)
  }
  return () => targetWindow.removeEventListener('message', listener)
}
