/** The shared desktop alert switches and the older localStorage record on an existing install. */

import { field, parseJson } from '@hermes/wire'

export const ALERTS_KEY = 'hermes.desktop.nativeNotifications.v1'
export const LEGACY_ALERTS = 'hermes:native-notifications'
export const MUTED_KEY = 'hermes.desktop.hapticsMuted'

export const COMMON = ['approval', 'input', 'turnDone', 'turnError'] as const
export const MORE = ['backgroundDone', 'inbox', 'credits', 'plugin'] as const
export type Kind = (typeof COMMON)[number] | (typeof MORE)[number]
export type Alerts = Readonly<Partial<Record<Kind | 'all', boolean>>>

export const readAlerts = (raw: string | undefined, legacy: string | null): Alerts => {
  const saved = parseJson(raw ?? legacy ?? '{}')
  const kinds = raw === undefined ? field(saved, 'kinds') : saved
  const all = field(saved, raw === undefined ? 'enabled' : 'all')
  const result: Partial<Record<Kind | 'all', boolean>> = {}
  if (typeof all === 'boolean') result.all = all
  for (const kind of [...COMMON, ...MORE]) {
    const enabled = field(kinds, kind)
    if (typeof enabled === 'boolean') result[kind] = enabled
  }
  return result
}
