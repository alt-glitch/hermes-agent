/**
 * The wake word, as `main`'s terminal UI runs it (`/wake on|off|status`, `wake.start` at start-up): a listener on
 * this machine's microphone (the backend's, `wake.control` with local capture) for the profile's phrase. At start
 * it arms only when the profile enables wake words for the terminal (`wake_word.enabled`, surface auto/cli/tui); `/wake on` arms it whatever the profile says
 * and saves `wake_word.enabled` once it listens, `/wake off` stops it and saves it off. A match hands the
 * microphone to a take (a new conversation first, unless `wake_word.start_new_session` is off); the listener arms
 * again once the conversation is idle. A take started with the record key takes the microphone from it.
 */

import type { WakeStatus, WireClient } from '@hermes/wire'
import { asError } from '../errors'
import type { Strings } from '../strings'

export interface WakeHost {
  client(): WireClient
  strings(): Strings
  /** This profile's name (a phrase another profile enrolled is not ours). */
  profile(): string
  note(level: 'info' | 'error', text: string): void
  /** The phrase was heard: hand the microphone to a take (in a new conversation when *fresh*). */
  heard(fresh: boolean): void
  /** Nothing records, plays or runs: the listener may hold the microphone. */
  idle(): boolean
}

export class Wake {
  /** Armed at start-up (when the profile says so) or by `/wake on`; `/wake off` ends it. */
  private wanted = false
  private token = ''
  private polling = false

  constructor(private readonly host: WakeHost) {}

  /** The profile enables wake words for the terminal: arm once the conversation is idle. */
  want(): void {
    this.wanted = true
  }

  /** The clock's tick: arm when wanted and idle, else listen for the phrase. */
  async tick(): Promise<void> {
    if (this.polling || !this.wanted) return
    this.polling = true
    try {
      if (this.token === '') {
        if (this.host.idle()) await this.arm(false)
        return
      }
      const status = await this.host
        .client()
        .call('wake.control', { action: 'feed', token: this.token })
        .catch(() => null)
      if (status === null) {
        this.token = '' // the listener stopped (a revoked owner, a broken device): arm again when idle
        return
      }
      if (!status.detected) return
      this.token = ''
      if (status.profile !== '' && status.profile !== this.host.profile()) {
        return this.host.note('info', this.host.strings().t('gatewayMsg.wake.otherProfile', status.profile))
      }
      this.host.heard(status.start_new_session)
    } finally {
      this.polling = false
    }
  }

  /** A take needs the microphone: the listener lets it go (and arms again later). */
  async release(): Promise<void> {
    const token = this.token
    this.token = ''
    if (token !== '')
      await this.host
        .client()
        .call('wake.control', { action: 'stop', token })
        .catch(() => null)
  }

  /** `/wake on|off|status` with main's words. */
  async command(word: string): Promise<void> {
    const s = this.host.strings()
    const sub = word.trim().toLowerCase()
    if (sub !== '' && !['on', 'off', 'status'].includes(sub))
      return this.host.note('info', s.t('slashCmd.wake.usage'))
    if (sub === 'on') {
      await this.release()
      const armed = await this.arm(true)
      if (armed instanceof Error)
        return this.host.note('info', s.t('slashCmd.wake.notStarted', armed.message))
      const saved = armed.persisted ? ` · ${s.t('slashCmd.wake.enabledInConfig')}` : ''
      return this.host.note('info', s.t('slashCmd.wake.listening', details(armed, s) + saved))
    }
    if (sub === 'off') {
      this.wanted = false
      this.token = ''
      const done = await this.host.client().call('wake.control', { action: 'stop', persist: true })
      const saved = done.persisted ? ` · ${s.t('slashCmd.wake.disabledInConfig')}` : ''
      return this.host.note(
        'info',
        done.stopped
          ? s.t('slashCmd.wake.listenerOff', saved)
          : s.t('slashCmd.wake.nothingToStop', s.t('slashCmd.wake.notRunning'), saved),
      )
    }
    const status = await this.host.client().call('wake.control', { action: 'status' })
    this.host.note(
      'info',
      this.token !== ''
        ? s.t('slashCmd.wake.listening', details(status, s))
        : s.t('slashCmd.wake.off', details(status, s)),
    )
  }

  private async arm(persist: boolean): Promise<WakeStatus | Error> {
    const armed = await this.host.client().call('wake.control', { action: 'start', persist }).catch(asError)
    if (armed instanceof Error) {
      this.wanted = false // a profile without wake words, or no detector: not tried again until /wake on
      return armed
    }
    this.wanted = true
    this.token = armed.token
    return armed
  }
}

/** ` for “phrase” · provider` (main's detailSuffix). */
function details(status: WakeStatus, s: Strings): string {
  const phrase = status.phrase ? ` ${s.t('slashCmd.wake.forPhrase', status.phrase)}` : ''
  return `${phrase}${status.provider ? ` · ${status.provider}` : ''}`
}
