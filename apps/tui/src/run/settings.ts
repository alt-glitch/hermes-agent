/** The config this terminal follows (`config.get`), read at start and again on `config.changed`. */

import type { WireClient } from '@hermes/wire'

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
