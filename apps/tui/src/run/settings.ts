/** The config this terminal follows (`config.get`), read at start and again on `config.changed`. */

import { isJsonObject, type BusyMode, type Json, type WireClient } from '@hermes/wire'
import type { Reasoning } from '../transcript/layout'
import { Strings } from '../strings'
import type { Theme } from '../view/theme'
import { skinnedWith } from '../view/skin'
import { DAY, NIGHT } from '../views/palette'
import {
  DEFAULT_RECORD_KEY,
  DEFAULT_VOICE,
  recordKey,
  voiceSettings,
  type RecordKey,
  type VoiceSettings,
} from './voice'
import type { ReportConfig } from './reports'

export interface Settings {
  /** `approvals.destructive_slash_confirm`: `/new` and `/clear` ask first (main's default: on). */
  readonly confirmDestructive: boolean
  /** `display.tui_theme`: light or dark, or `auto` (the terminal's background, as the launcher read it). */
  readonly theme: 'auto' | 'light' | 'dark'
  /** `voice.record_key`: what starts and ends a take in voice mode. */
  readonly recordKey: RecordKey
  /** `voice.auto_tts`, `auto_tts_mode`, `submit_mode`, `stop_phrases`, `barge_in`: what a take and a reply do. */
  readonly voice: VoiceSettings
  /** `wake_word.enabled` for a terminal surface (`wake_word.surface` auto, cli or tui): arm at start. */
  readonly wake: boolean
  /** `display.busy_input_mode`: a message sent while a turn runs waits in the queue (main's terminal-UI default
   * when the profile does not set it), interrupts the turn, or steers it. */
  readonly busyMode: BusyMode
  /** `display.tui_status_indicator`: the busy indicator (main's default: kaomoji). */
  readonly indicator: IndicatorStyle
  /** `display.sections.thinking` when set, else `display.show_reasoning` (on: expanded, main Ink's default). */
  readonly reasoning: Reasoning
  /** `display.reasoning_full`: a settled reply's reasoning in full, not its first lines. */
  readonly reasoningFull: boolean
  /** `display.mouse_tracking` (main's `/mouse`; legacy `tui_mouse` when it is absent): off, or on (any mode). */
  readonly mouse: boolean
  /** `display.tui_compact` (main's `/density`) and `display.focus_view` (`/verbose focus`). */
  readonly compact: boolean
  readonly focus: boolean
  /** `display.program_status`, `display.program_resume` (main: on), `display.bell_on_complete`,
   * `display.bell_on_prompt` (off); null until a config read succeeds, so nothing is reported before. */
  readonly reports: ReportConfig | null
  /** `display.status_bar.fields` (main's and the classic bar's key): which status-line segments show; null when
   * the profile lists none (every one shows). Unknown names are kept; only membership is asked. */
  readonly statusFields: ReadonlySet<string> | null
  /** `display.battery` (main's `/statusbar battery`): this machine's battery first on the status line. */
  readonly battery: boolean
}

export const DEFAULT_SETTINGS: Settings = {
  confirmDestructive: true,
  theme: 'auto',
  recordKey: DEFAULT_RECORD_KEY,
  voice: DEFAULT_VOICE,
  wake: false,
  busyMode: 'queue',
  indicator: 'kaomoji',
  reasoning: 'expanded',
  reasoningFull: false,
  mouse: true,
  compact: false,
  focus: false,
  reports: null,
  statusFields: null,
  battery: false,
}

const KEYS = [
  'approvals.destructive_slash_confirm',
  'display.tui_theme',
  'voice.record_key',
  'voice.auto_tts',
  'voice.auto_tts_mode',
  'voice.submit_mode',
  'voice.stop_phrases',
  'voice.barge_in',
  'wake_word.enabled',
  'wake_word.surface',
  'display.busy_input_mode',
  'display.tui_status_indicator',
  'display.show_reasoning',
  'display.reasoning_full',
  'display.sections',
  'display.mouse_tracking',
  'display.tui_mouse',
  'display.tui_compact',
  'display.focus_view',
  'display.program_status',
  'display.program_resume',
  'display.bell_on_complete',
  'display.bell_on_prompt',
  'display.status_bar',
  'display.battery',
]

/** The profile's settings; null when config.yaml cannot be read (half written, or not YAML). */
export async function readSettings(client: WireClient): Promise<Settings | null> {
  const read = await client.call('config.get', { keys: KEYS }).catch(() => null)
  if (read === null) return null
  const theme = read.values['display.tui_theme']
  return {
    confirmDestructive: read.values['approvals.destructive_slash_confirm'] !== false,
    theme: theme === 'light' || theme === 'dark' ? theme : 'auto',
    recordKey: recordKey(read.values['voice.record_key']),
    wake: wakeAtStart(read.values['wake_word.enabled'], read.values['wake_word.surface']),
    voice: voiceSettings(
      read.values['voice.auto_tts'],
      read.values['voice.auto_tts_mode'],
      read.values['voice.submit_mode'],
      read.values['voice.stop_phrases'],
      read.values['voice.barge_in'],
    ),
    busyMode: busyMode(
      read.explicit.includes('display.busy_input_mode') ? read.values['display.busy_input_mode'] : null,
    ),
    indicator:
      INDICATOR_STYLES.find(style => style === read.values['display.tui_status_indicator']) ?? 'kaomoji',
    reasoning: reasoning(read.values['display.sections'], read.values['display.show_reasoning']),
    reasoningFull: read.values['display.reasoning_full'] === true,
    mouse: mouseOn(read.values['display.mouse_tracking'] ?? read.values['display.tui_mouse']),
    compact: read.values['display.tui_compact'] === true,
    focus: read.values['display.focus_view'] === true,
    reports: {
      programStatus: read.values['display.program_status'] !== false,
      programResume: read.values['display.program_resume'] !== false,
      bellOnComplete: read.values['display.bell_on_complete'] === true,
      bellOnPrompt: read.values['display.bell_on_prompt'] === true,
    },
    statusFields: statusFields(read.values['display.status_bar']),
    battery: read.values['display.battery'] === true || read.values['display.battery'] === 'on',
  }
}

/** main Ink's normalizeStatusBarFields: a non-empty list of names, lowercased; anything else is null. */
function statusFields(bar: Json | undefined): ReadonlySet<string> | null {
  const raw = isJsonObject(bar) ? bar['fields'] : undefined
  if (!Array.isArray(raw)) return null
  const names = raw.map(v => String(v).trim().toLowerCase()).filter(Boolean)
  return names.length > 0 ? new Set(names) : null
}

/** main's tui_gateway `_display_mouse_tracking`: a bool (false: off) or a mode (`off`, else on); default on. */
function mouseOn(raw: Json | undefined): boolean {
  if (typeof raw === 'boolean') return raw
  return typeof raw !== 'string' || raw.trim().toLowerCase() !== 'off'
}

/** main Ink's thinking section: its own `display.sections.thinking` first, then `show_reasoning` (default on). */
function reasoning(sections: Json | undefined, show: Json | undefined): Reasoning {
  const pinned = isJsonObject(sections) ? sections['thinking'] : null
  if (pinned === 'hidden' || pinned === 'collapsed' || pinned === 'expanded') return pinned
  return show === false ? 'collapsed' : 'expanded'
}

/**
 * main Ink's `normalizeBusyInputMode`: the profile's own word, else `queue`. config.get fills an unset key with the
 * config table's `interrupt` (the CLI's and messaging's default), so only a key config.yaml sets counts: in a
 * full-screen UI a person is usually writing the next prompt while the reply streams, and an unasked interrupt
 * loses work (main useConfigSync.ts `TUI_BUSY_DEFAULT`, gateway 6000702214).
 */
function busyMode(raw: unknown): BusyMode {
  const word = typeof raw === 'string' ? raw.trim().toLowerCase() : ''
  return word === 'interrupt' || word === 'steer' ? word : 'queue'
}

/**
 * What the profile says about this terminal: its words (`main`'s TUI pack; null when none came, English stays),
 * its settings and its look (the skin over the light or dark palette, `auto` following the terminal's background).
 */
export async function readProfile(
  client: WireClient,
  background: 'light' | 'dark' | null,
  shown: Theme,
): Promise<{ strings: Strings | null; settings: Settings; theme: Theme } | null> {
  const [pack, settings, skin] = await Promise.all([
    client.call('i18n.catalog', { surface: 'tui' }).catch(() => null),
    readSettings(client),
    client.call('skin.get').catch(() => null),
  ])
  // An unreadable config.yaml (a hand edit half saved, a YAML slip) changes nothing: what is on screen stays
  // until the file reads again, rather than every setting and the skin falling back to the defaults. A skin that
  // cannot be had keeps the look on screen (*shown*). (A user skin file that does not parse is the server's
  // to answer: it serves the built-in skin of that name or the default, as main's skin engine does.)
  if (settings === null) return null
  const light = settings.theme === 'light' || (settings.theme === 'auto' && background === 'light')
  const base = light ? DAY : NIGHT
  return {
    strings: pack === null ? null : new Strings(new Map(Object.entries(pack.messages))),
    settings,
    theme: skin === null ? shown : skinnedWith(base, skin.name, skin),
  }
}

export const INDICATOR_STYLES = ['ascii', 'emoji', 'kaomoji', 'unicode'] as const
export type IndicatorStyle = (typeof INDICATOR_STYLES)[number]

/** main's busy indicator frames (ui-tui components/appChrome.tsx): kaomoji faces from the catalog every 2.5 s,
 * emoji every 600 ms, an ASCII bar and a braille spinner every 100 ms. */
export function indicatorFrames(style: IndicatorStyle, faces: readonly string[]) {
  switch (style) {
    case 'kaomoji':
      return { frames: faces, tickMs: 2500 }
    case 'emoji':
      return { frames: ['☤ ', '🌀', '🤔', '✨', '🍵', '🔮'], tickMs: 600 }
    case 'ascii':
      return { frames: ['|', '/', '-', '\\'], tickMs: 100 }
    case 'unicode':
      return { frames: ['⠋', '⠙', '⠹', '⠸', '⠼', '⠴', '⠦', '⠧', '⠇', '⠏'], tickMs: 100 }
    default: {
      const _exhaustive: never = style
      return _exhaustive
    }
  }
}

/** `wake_word.enabled` for a terminal surface: the terminal arms the listener at start (main's `Plan.of`). */
function wakeAtStart(enabled: Json | undefined, surface: Json | undefined): boolean {
  const where = typeof surface === 'string' ? surface.trim().toLowerCase() : ''
  return enabled === true && ['', 'auto', 'cli', 'tui'].includes(where)
}
