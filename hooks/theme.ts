import type { ThemeKey, ClientKeyEvent } from 'claude-code'
import type { ThemeState } from '../types'

// Keep the original terminal palette names for the default task states and brand.
const inks = [
  'text', 'inverseText', 'inactive', 'subtle', 'suggestion', 'remember', 'success', 'error', 'warning',
  'merged', 'claude', 'permission', 'planMode', 'autoAccept', 'promptBorder', 'bashBorder', 'ide', 'cyan', 'red', 'green',
] as const satisfies readonly (ThemeKey | 'cyan' | 'red' | 'green')[]
type Ink = typeof inks[number]
type Style = { color?: Ink; dimColor?: true; inverse?: true }

const defaults = {
  plain: {},
  text: { color: 'text' },
  muted: { dimColor: true },
  inactive: { color: 'subtle' },
  selected: { inverse: true },
  brand: { color: 'cyan' },
  running: { color: 'suggestion' },
  queued: { color: 'cyan' },
  failed: { color: 'red' },
  needsFixes: { color: 'error' },
  needsReview: { color: 'warning' },
  done: { color: 'green' },
  toDecide: { color: 'merged' },
  decided: { color: 'success' },
  auto: { color: 'claude' },
  waiting: { color: 'suggestion' },
  positive: { color: 'success' },
  caution: { color: 'warning' },
  critical: { color: 'error' },
  metered: { color: 'success' },
  subscription: { color: 'permission' },
  statsAccent: { color: 'claude' },
  statsHighlight: { color: 'suggestion' },
} as const satisfies Record<string, Style>

export type Tone = keyof typeof defaults
type Theme = Record<Tone, Style> & { workers: readonly Ink[] }
const base: Theme = {
  ...defaults,
  workers: ['merged', 'suggestion', 'claude', 'planMode', 'autoAccept', 'ide', 'remember', 'permission'],
}

// Presets tune foreground accents only. The host owns the background and focus ring.
export const themes = {
  default: base,
  light: {
    ...base,
    brand: { color: 'ide' },
    running: { color: 'permission' },
    queued: { color: 'inactive' },
    failed: { color: 'error' },
    done: { color: 'success' },
    auto: { color: 'permission' },
    statsAccent: { color: 'permission' },
    statsHighlight: { color: 'merged' },
    workers: ['merged', 'permission', 'claude', 'ide', 'autoAccept', 'planMode', 'remember', 'suggestion'],
  },
  dark: {
    ...base,
    muted: { color: 'inactive' },
    brand: { color: 'planMode' },
    queued: { color: 'inactive' },
    failed: { color: 'error' },
    done: { color: 'success' },
    toDecide: { color: 'autoAccept' },
    auto: { color: 'merged' },
    statsAccent: { color: 'planMode' },
    statsHighlight: { color: 'autoAccept' },
    workers: ['autoAccept', 'suggestion', 'claude', 'planMode', 'merged', 'remember', 'ide', 'permission'],
  },
} satisfies Record<string, Theme>

const isObject = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)
const isInk = (v: unknown): v is Ink => typeof v === 'string' && inks.some(ink => ink === v)
const isPreset = (v: unknown): v is keyof typeof themes => typeof v === 'string' && Object.hasOwn(themes, v)

function customTheme(def: unknown): Theme | undefined {
  if (!isObject(def) || Object.keys(def).some(k => !['extends', 'tokens', 'workers'].includes(k))) return
  const { extends: parent = 'default', tokens = {}, workers } = def
  if (!isPreset(parent) || !isObject(tokens) || (!Object.keys(tokens).length && workers === undefined)) return
  const theme: Theme = { ...themes[parent] }
  for (const [key, value] of Object.entries(tokens)) {
    if (!Object.hasOwn(defaults, key) || !isInk(value)) return
    theme[key as Tone] = key === 'selected' ? { color: value, inverse: true } : { color: value }
  }
  if (workers !== undefined) {
    if (!Array.isArray(workers) || workers.length !== base.workers.length ||
        !workers.every(isInk) || new Set(workers).size !== workers.length) return
    theme.workers = workers
  }
  const states = [theme.running, theme.queued, theme.needsReview, theme.toDecide]
  if (new Set(states.map(s => s.color)).size !== states.length) return
  return theme
}

export function themeCatalog(custom?: unknown) {
  const catalog = new Map<string, Theme>(Object.entries(themes))
  if (isObject(custom)) {
    for (const [name, definition] of Object.entries(custom)) {
      if (!/^[a-z][a-z0-9-]{0,31}$/.test(name) || name === 'constructor' || catalog.has(name)) continue
      const theme = customTheme(definition)
      if (theme) catalog.set(name, theme)
    }
  }
  return catalog
}

export const themeLabel = (id: string) => isPreset(id) ? id[0]!.toUpperCase() + id.slice(1) : id

// Returning undefined lets the host handle keys outside the chooser.
export function themeKey(state: ThemeState, event: ClientKeyEvent, names: readonly string[], focusedElement?: string): ThemeState | undefined {
  const { applied, preview } = state
  if (!preview || event.ctrl || event.shift || event.meta) return
  if (event.key === 'escape') return { applied, preview: null }
  // Enter on Apply, Cancel or another control belongs to that control.
  if (event.key === 'return' && focusedElement?.startsWith('theme:')) return { applied: preview, preview: null }
  if (event.key !== 'up' && event.key !== 'down') return
  const step = event.key === 'up' ? -1 : 1
  const index = (names.indexOf(preview) + step + names.length) % names.length
  return { applied, preview: names[index]! }
}

// The same worker keeps its slot across the pane, quota, progress rows and band.
export const workerStyle = (theme: Theme, name: string): Style => {
  let h = 0
  for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) >>> 0
  return { color: theme.workers[h % theme.workers.length]! }
}
