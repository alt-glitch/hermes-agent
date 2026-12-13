/**
 * Voice mode, as main's TUI runs it (`/voice on|off|status`, `voice.record_key`, `voice.record`): with the mode on,
 * the record key starts a take on this machine's microphone and pressing it again ends it (silence ends it too);
 * what was heard is sent as a message. The microphone is the backend's: it runs on the same machine.
 */

import type { TakeOutcome, WireClient } from '@hermes/wire'
import type { Strings } from '../strings'
import type { Key } from './key'

export interface RecordKey {
  readonly ctrl: boolean
  readonly alt: boolean
  readonly name: string
  /** As the status says it: `Ctrl+B`. */
  readonly label: string
}

export const DEFAULT_RECORD_KEY: RecordKey = { ctrl: true, alt: false, name: 'b', label: 'Ctrl+B' }

/**
 * `voice.record_key` as main reads it (`ui-tui/src/lib/platform.ts` parseVoiceRecordKey, the REPL's `binding`):
 * one modifier (ctrl/control or alt/opt/option) and one letter or `space`; anything else, a chord the terminal
 * already owns (Ctrl+C, Ctrl+D, Ctrl+L) included, is the default Ctrl+B.
 */
export function recordKey(raw: unknown): RecordKey {
  if (typeof raw !== 'string') return DEFAULT_RECORD_KEY
  const parts = raw
    .trim()
    .toLowerCase()
    .split('+')
    .map(p => p.trim())
  if (parts.length !== 2) return DEFAULT_RECORD_KEY
  const [modifier = '', key = ''] = parts
  const alt = ['alt', 'opt', 'option'].includes(modifier)
  if (!alt && !['ctrl', 'control'].includes(modifier)) return DEFAULT_RECORD_KEY
  if (key !== 'space' && !/^[a-z]$/.test(key)) return DEFAULT_RECORD_KEY
  if (!alt && ['c', 'd', 'l'].includes(key)) return DEFAULT_RECORD_KEY
  const shown = key === 'space' ? 'Space' : key.toUpperCase()
  return { ctrl: !alt, alt, name: key, label: `${alt ? 'Alt' : 'Ctrl'}+${shown}` }
}

export function pressed(k: Key, key: RecordKey): boolean {
  const name = key.name === 'space' ? ' ' : key.name
  return k.ctrl === key.ctrl && k.alt === key.alt && (k.name === key.name || k.text === name)
}

export class Voice {
  on = false
  recording = false

  /** The record key: start a take, or end the one that runs. The take's outcome when one ended here. */
  async press(client: WireClient): Promise<TakeOutcome | null> {
    if (this.recording) {
      await client.call('voice.record', { action: 'stop' })
      return null
    }
    this.recording = true
    try {
      return (await client.call('voice.record', { action: 'start' })).outcome
    } finally {
      this.recording = false
    }
  }
}

/** What a take's outcome does: the words heard go out as a message; silence and failures are said. */
export function heard(
  outcome: TakeOutcome,
  s: Strings,
):
  | { kind: 'send'; text: string }
  | { kind: 'note'; level: 'info' | 'error'; text: string }
  | { kind: 'none' } {
  switch (outcome.kind) {
    case 'heard':
      return outcome.text.trim() === ''
        ? { kind: 'note', level: 'info', text: s.t('own.noSpeech') }
        : { kind: 'send', text: outcome.text }
    case 'silent':
      return { kind: 'note', level: 'info', text: s.t('own.noSpeech') }
    case 'failed':
      return { kind: 'note', level: 'error', text: s.t('own.voiceFailed', outcome.reason) }
    case 'busy':
    case 'stopped':
      return { kind: 'none' }
    default: {
      const _exhaustive: never = outcome
      return _exhaustive
    }
  }
}
