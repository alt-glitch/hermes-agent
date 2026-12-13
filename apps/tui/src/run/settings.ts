/** The config this terminal follows (`config.get`), read at start and again on `config.changed`. */

import type { WireClient } from '@hermes/wire'
import { Strings } from '../strings'
import type { Theme } from '../view/theme'
import { skinnedWith } from '../view/skin'
import { DAY, NIGHT } from '../views/palette'

export interface Settings {
  /** `approvals.destructive_slash_confirm`: `/new` and `/clear` ask first (main's default: on). */
  readonly confirmDestructive: boolean
  /** `display.tui_theme`: light or dark, or `auto` (the terminal's background, as the launcher read it). */
  readonly theme: 'auto' | 'light' | 'dark'
}

export const DEFAULT_SETTINGS: Settings = { confirmDestructive: true, theme: 'auto' }

const KEYS = ['approvals.destructive_slash_confirm', 'display.tui_theme']

export async function readSettings(client: WireClient): Promise<Settings> {
  const read = await client.call('config.get', { keys: KEYS }).catch(() => null)
  if (read === null) return DEFAULT_SETTINGS
  const theme = read.values['display.tui_theme']
  return {
    confirmDestructive: read.values['approvals.destructive_slash_confirm'] !== false,
    theme: theme === 'light' || theme === 'dark' ? theme : 'auto',
  }
}

/**
 * What the profile says about this terminal: its words (`main`'s TUI pack; null when none came, English stays),
 * its settings and its look (the skin over the light or dark palette, `auto` following the terminal's background).
 */
export async function readProfile(
  client: WireClient,
  background: 'light' | 'dark' | null,
): Promise<{ strings: Strings | null; settings: Settings; theme: Theme }> {
  const [pack, settings, skin] = await Promise.all([
    client.call('i18n.catalog', { surface: 'tui' }).catch(() => null),
    readSettings(client),
    client.call('skin.get').catch(() => null),
  ])
  const light = settings.theme === 'light' || (settings.theme === 'auto' && background === 'light')
  const base = light ? DAY : NIGHT
  return {
    strings: pack === null ? null : new Strings(new Map(Object.entries(pack.messages))),
    settings,
    theme: skin === null ? base : skinnedWith(base, skin.name, skin),
  }
}
