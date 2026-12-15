import type { ChannelEdit, ChannelField, MessagingChannel, PlatformStatus } from '@hermes/wire'
import type { Translator } from '../i18n/load'

export type Tone = 'good' | 'bad' | 'warn' | 'muted'
export type Filter = 'all' | Tone

/** A running connection can still use old credentials, or remain live after a disable. */
export const channelStatus = (
  channel: MessagingChannel,
  live: PlatformStatus | undefined,
  t: Translator,
): {
  readonly tone: Tone
  readonly text: string
} => {
  if (channel.relay === 'exclusive') return { tone: 'warn', text: t.t('messaging.relayLink.managed') }
  if (channel.blocked) return { tone: 'bad', text: t.t('messaging.states.disabled') }
  if (channel.enabled && !channel.ready) return { tone: 'warn', text: t.t('messaging.needsSetup') }
  if (channel.restart_required) return { tone: 'warn', text: t.t('messaging.states.pending_restart') }
  if (!channel.enabled) return { tone: 'muted', text: t.t('messaging.disabled') }
  switch (live?.state) {
    case 'connected':
    case 'connecting':
      return {
        tone: live.state === 'connected' ? 'good' : 'warn',
        text: t.t(`messaging.states.${live.state}`),
      }
    case 'error':
      return { tone: 'bad', text: t.t('messaging.states.fatal') }
    default:
      return { tone: 'muted', text: t.t('messaging.statusFilter.muted') }
  }
}

export type Draft = Readonly<Record<string, string | readonly string[]>>
export function entries(value: string | null): string[] {
  const list =
    value
      ?.split(',')
      .map(part => part.trim())
      .filter(Boolean) ?? []
  return list.length ? list : ['']
}

export function changes(row: MessagingChannel, values: Draft): ChannelEdit[] {
  const edits: ChannelEdit[] = []
  for (const field of row.fields) {
    const raw = values[field.name]
    if (raw === undefined) continue
    const value =
      typeof raw === 'string'
        ? raw.trim()
        : raw
            .map(part => part.trim())
            .filter(Boolean)
            .join(',')
    const previous = field.kind === 'list' ? entries(field.value).join(',') : (field.value ?? '')
    if (previous !== value) edits.push({ name: field.name, value: value || null })
  }
  return edits
}

/** A setting's words: the locale's own (main `messaging.fieldCopy`), else main's prompt and help the
 *  platform sends, else its name as words. */
export function fieldCopy(field: ChannelField, t: Translator) {
  const key = `messaging.fieldCopy.${field.name}`
  const lookup = (suffix: string): string | null => {
    const name = key + suffix
    return t.has(name) ? t.t(name) : null
  }
  const words = field.name.toLowerCase().replaceAll('_', ' ')
  const label = lookup('.label') ?? (field.label || words.charAt(0).toUpperCase() + words.slice(1))
  return {
    label,
    help: lookup('.help') ?? field.help,
    placeholder: lookup('.placeholder') ?? (field.label || field.name),
  }
}
