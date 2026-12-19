/**
 * Voice mode, as `main`'s terminals run it (`/voice on|off|tts|status`, `voice.record_key`). With the mode on, the
 * record key starts a take on this machine's microphone (a reply still being read aloud stops first: the person
 * cuts in) and pressing it again ends it; silence ends it too. What was heard is sent as a message with the spoken
 * turn's guidance, or put in the composer when `voice.submit_mode` is `draft`. After a spoken message is answered
 * the reply is read aloud when `/voice tts` is on (every reply when `voice.auto_tts_mode` is not `voice_only`), and
 * the next take starts by itself (continuous mode), until three takes in a row hear nothing, the person says a stop
 * phrase, or presses the key while it records. The microphone and speakers are the backend's (same machine): this
 * module only decides what happens next and says it.
 */

import type { TakeOutcome, WireClient } from '@hermes/wire'
import type { Strings } from '../strings'
import type { Key } from './key'

export interface RecordKey {
  readonly ctrl: boolean
  readonly alt: boolean
  /** Cmd on a Mac, the Super (Windows) key elsewhere: seen over the kitty keyboard protocol only. */
  readonly super: boolean
  readonly name: string
  /** As the status says it: `Ctrl+B`. */
  readonly label: string
}

export const DEFAULT_RECORD_KEY: RecordKey = {
  ctrl: true,
  alt: false,
  super: false,
  name: 'b',
  label: 'Ctrl+B',
}

/** Named keys a record key may use, with the aliases main accepts (`ret` is Enter, `spc` Space). */
const NAMED: Record<string, { readonly name: string; readonly label: string }> = {
  backspace: { name: 'backspace', label: 'Backspace' },
  bs: { name: 'backspace', label: 'Backspace' },
  del: { name: 'delete', label: 'Delete' },
  delete: { name: 'delete', label: 'Delete' },
  enter: { name: 'enter', label: 'Enter' },
  ret: { name: 'enter', label: 'Enter' },
  return: { name: 'enter', label: 'Enter' },
  esc: { name: 'escape', label: 'Esc' },
  escape: { name: 'escape', label: 'Esc' },
  space: { name: 'space', label: 'Space' },
  spc: { name: 'space', label: 'Space' },
  tab: { name: 'tab', label: 'Tab' },
}

type Modifier = 'ctrl' | 'alt' | 'super'

/** main's _MOD_ALIASES: `cmd` is not one (a Mac's Cmd is `super`). */
const MODIFIERS: Readonly<Record<string, Modifier>> = {
  ctrl: 'ctrl',
  control: 'ctrl',
  alt: 'alt',
  opt: 'alt',
  option: 'alt',
  super: 'super',
  win: 'super',
  windows: 'super',
}

/** Chords the terminal takes before the record key is looked at: main's Ctrl+C, Ctrl+D, Ctrl+L, and on a Mac its
 * Cmd+C, Cmd+D, Cmd+L, Cmd+V; and this terminal's own Cmd chords everywhere (copy, undo, a new line). */
function takenChords(modifier: Modifier, mac: boolean): readonly string[] {
  if (modifier === 'ctrl') return ['c', 'd', 'l']
  if (modifier === 'super') return ['c', 'z', 'enter', ...(mac ? ['d', 'l', 'v'] : [])]
  return []
}

/**
 * `voice.record_key` as main reads it (`ui-tui/src/lib/platform.ts` parseVoiceRecordKey): exactly one modifier
 * (ctrl/control, alt/opt/option, or super/win/windows) and one key, a single character or a named one
 * (`space`/`spc`, `enter`/`return`/`ret`, `tab`, `escape`/`esc`, `backspace`/`bs`, `delete`/`del`); anything else
 * (no modifier, two, an unknown one such as `meta`, a typo, or a chord the terminal already takes) is the default
 * Ctrl+B, so a typo never disables the shortcut. A super key says `Cmd` on a Mac and `Super` elsewhere, as main's.
 */
export function recordKey(raw: unknown, mac = process.platform === 'darwin'): RecordKey {
  if (typeof raw !== 'string') return DEFAULT_RECORD_KEY
  const parts = raw
    .trim()
    .toLowerCase()
    .split('+')
    .map(p => p.trim())
    .filter(Boolean)
  if (parts.length !== 2) return DEFAULT_RECORD_KEY
  const [word = '', key = ''] = parts
  const modifier = MODIFIERS[word]
  if (modifier === undefined) return DEFAULT_RECORD_KEY
  const named = NAMED[key]
  if (named === undefined && [...key].length !== 1) return DEFAULT_RECORD_KEY
  const name = named?.name ?? key
  if (takenChords(modifier, mac).includes(name)) return DEFAULT_RECORD_KEY
  const said = modifier === 'super' ? (mac ? 'Cmd' : 'Super') : modifier === 'alt' ? 'Alt' : 'Ctrl'
  return {
    ctrl: modifier === 'ctrl',
    alt: modifier === 'alt',
    super: modifier === 'super',
    name,
    label: `${said}+${named?.label ?? key.toUpperCase()}`,
  }
}

/** The record key was pressed: its modifier alone, and its key. The default Ctrl+B also answers Cmd+B on a Mac
 * (main's muscle-memory fallback; the super bit only, never Alt). */
export function pressed(k: Key, key: RecordKey, mac = process.platform === 'darwin'): boolean {
  const cmd = k.super === true
  const asDefault = mac && cmd && !k.ctrl && !k.alt && key.ctrl && !key.alt && !key.super && key.name === 'b'
  if (!asDefault && (k.ctrl !== key.ctrl || k.alt !== key.alt || cmd !== key.super)) return false
  if (key.name === 'enter') return k.name === 'enter' || k.name === 'return'
  return k.name === key.name || k.text === (key.name === 'space' ? ' ' : key.name)
}

/** The `voice` settings a take and a reply follow (`config.get`). */
export interface VoiceSettings {
  /** `voice.auto_tts`: `/voice on` turns spoken replies on too. */
  readonly autoTts: boolean
  /** `voice.auto_tts_mode`: `voice_only` reads aloud only the answers to spoken messages. */
  readonly autoTtsMode: string
  /** `voice.submit_mode`: `draft` puts what was heard in the composer (and takes stay one at a time). */
  readonly submitMode: string
  /** `voice.stop_phrases`, lowercased (empty: the feature is off); the first is the hint's. */
  readonly stopPhrases: readonly string[]
  /** `voice.barge_in`: while a spoken message is answered (and read aloud), talking interrupts it. */
  readonly bargeIn: boolean
}

export const DEFAULT_VOICE: VoiceSettings = {
  autoTts: false,
  autoTtsMode: 'all',
  submitMode: 'send',
  stopPhrases: ['stop'],
  bargeIn: true,
}

export function voiceSettings(
  autoTts: unknown,
  mode: unknown,
  submit: unknown,
  stops: unknown,
  barge: unknown = true,
): VoiceSettings {
  // main's `_load_voice_stop_phrases`: one string is one phrase, a list its strings and numbers, else `stop`
  const phrases: readonly unknown[] =
    typeof stops === 'string' ? [stops] : Array.isArray(stops) ? stops : ['stop']
  return {
    autoTts: autoTts === true,
    autoTtsMode: typeof mode === 'string' ? mode : DEFAULT_VOICE.autoTtsMode,
    submitMode: typeof submit === 'string' ? submit : DEFAULT_VOICE.submitMode,
    stopPhrases: phrases
      .filter(p => typeof p === 'string' || typeof p === 'number')
      .map(p => String(p).trim().toLowerCase())
      .filter(p => p !== ''),
    bargeIn: barge !== false,
  }
}

/**
 * A typed message that is exactly a stop phrase ends the voice chat instead of reaching the agent (main's
 * `is_voice_stop_phrase`, applied to typed text while voice mode is on): the whole line, lowercased, with
 * surrounding punctuation and quotes stripped, must equal a phrase.
 */
export function isStopPhrase(text: string, phrases: readonly string[]): boolean {
  const cleaned = text
    .trim()
    .toLowerCase()
    .replace(/^[.,!?;:\s"']+|[.,!?;:\s"']+$/g, '')
  return cleaned !== '' && phrases.includes(cleaned)
}

/** The spoken turn's note to the model (rides on its copy of the message, not the system prompt). */
export const SPOKEN_GUIDANCE =
  'Voice input. Respond conversationally in two or three short sentences. Avoid code blocks and Markdown.'

/** What the loop asks of the screen. */
export interface VoiceHost {
  client(): WireClient
  settings(): VoiceSettings
  strings(): Strings
  /** Send what was heard as a message (with the spoken turn's guidance). */
  send(text: string): Promise<void>
  /** Put what was heard in the composer. */
  draft(text: string): void
  note(level: 'info' | 'error', text: string): void
  /** The conversation is idle and nothing asks the person anything: a take may start by itself. */
  ready(): boolean
  /** A take is about to open the microphone (the wake word listener lets it go). */
  taking(): Promise<void>
  /** The person talked over the answer: the turn that runs stops (as Esc stops it). */
  interrupt(): void
  render(): void
}

export type VoicePhase = 'idle' | 'recording' | 'transcribing' | 'speaking'

export class Voice {
  on = false
  tts = false
  phase: VoicePhase = 'idle'
  /** The words a streaming provider heard so far in the take that runs. */
  partial = ''
  /** The next take starts by itself once the answer is in (and read aloud). */
  private continuous = false
  /** A spoken message waits for its answer. */
  private awaiting = false
  /** The take that listens while a spoken message is answered and its reply read (`voice.barge_in`). */
  private barging: Promise<void> | null = null
  /** That take heard the person start talking: the answer was cut and what they say is the next message. */
  private interjected = false
  /** Counts barge takes; one Esc or Ctrl+C ended no longer counts. */
  private barges = 0
  /** Takes in a row that heard nothing. */
  private silent = 0
  /** A take ended here (Ctrl+C): its words are dropped when it answers. */
  private dropped = false

  constructor(private readonly host: VoiceHost) {}

  /** A voice chat goes on: a take records or is transcribed, a reply is read, an answer is awaited, or the next
   * take will start by itself. The wake word listener waits for it to end. */
  get engaged(): boolean {
    return this.phase !== 'idle' || this.awaiting || this.continuous
  }

  /** A take runs whose phase and words the screen's clock asks for (`peek`). */
  get watching(): boolean {
    return this.phase === 'recording' || this.phase === 'transcribing' || this.barging !== null
  }

  /** The status line's voice segment (main's appChrome: `● REC`, `◉ STT`, `voice on [tts]`, `voice off`). */
  label(): string {
    const s = this.host.strings()
    if (this.phase === 'recording') return s.t('session.main.voiceRec')
    if (this.phase === 'transcribing') return s.t('session.main.voiceStt')
    const mode = s.t(this.on ? 'session.main.voiceOn' : 'session.main.voiceOff')
    return this.tts ? mode + s.t('session.main.voiceTtsSuffix') : mode
  }

  /** `/voice on`: the mode, and spoken replies when `voice.auto_tts` says so. */
  enable(): void {
    this.on = true
    this.tts = this.host.settings().autoTts
    this.silent = 0
  }

  /** `/voice off`, a stop phrase, three silent takes: the mode ends, and what runs stops. */
  disable(): void {
    this.on = false
    this.tts = false
    this.end()
  }

  /** `/voice tts`: spoken replies on or off (off silences the one being read). */
  toggleTts(): void {
    this.tts = !this.tts
    if (!this.tts && this.phase === 'speaking') void this.silence()
  }

  /** A typed message while the mode is on: a bare stop phrase ends the voice chat (and is not sent). */
  typed(text: string): boolean {
    if (!this.on || !isStopPhrase(text, this.host.settings().stopPhrases)) return false
    this.disable()
    this.host.note('info', this.host.strings().t('gatewayMsg.voice.stopPhrase'))
    return true
  }

  /** The wake word was heard: the mode turns on and a take starts, continuous as a pressed one. */
  woken(): void {
    if (!this.on) this.enable()
    this.press()
  }

  /** The record key: a take starts (cutting in on a reply), or the take that runs ends and is transcribed. */
  press(): void {
    if (this.phase === 'recording') {
      this.continuous = false
      void this.host
        .client()
        .call('voice.record', { action: 'stop' })
        .catch(() => null)
      return
    }
    if (this.phase === 'transcribing' || this.interjected) return
    this.continuous = this.host.settings().submitMode !== 'draft'
    this.silent = 0
    void this.take()
  }

  /** Ctrl+C or Esc while a take records or a reply is read: both stop, nothing heard is sent, no take follows. */
  interrupt(): boolean {
    if (this.phase === 'idle') return false
    this.end()
    return true
  }

  /** A turn of this conversation finished: read the reply aloud if asked, then start the next take. */
  async answered(reply: string | null, answered: boolean): Promise<void> {
    const spoken = this.awaiting
    this.awaiting = false
    if (!this.on || this.interjected) return // the person talked over it: their words come next
    const read = this.host.settings().autoTtsMode !== 'voice_only' || spoken
    if (this.tts && answered && reply !== null && read) {
      this.phase = 'speaking'
      this.host.render()
      const played = await this.host
        .client()
        .call('voice.play', { text: reply })
        .catch((error: unknown) => ({ outcome: 'failed' as const, reason: String(error) }))
      if (this.phase === 'speaking') this.phase = 'idle'
      if (played.outcome === 'failed') this.host.note('error', `voice: ${played.reason}`)
      if (played.outcome === 'stopped' && this.phase !== 'idle') return // the person cut in with a take
    }
    await this.unbarge()
    if (this.interjected) return
    if (spoken && this.continuous && this.on && this.phase === 'idle' && this.host.ready()) void this.take()
    this.host.render()
  }

  /** While a take runs: its phase and the words heard so far (the screen's clock asks). A barge take that starts
   * recording is the person talking over the answer: the turn stops and the reply being read went silent. */
  async peek(): Promise<void> {
    if (!this.watching) return
    const live = await this.host
      .client()
      .call('voice.record', { action: 'peek' })
      .catch(() => null)
    if (live === null || live.outcome.kind !== 'live' || !this.watching) return
    const phase = live.outcome.phase
    if (phase === 'idle' || phase === 'listening') return
    if (this.barging !== null && !this.interjected) {
      this.interjected = true
      this.awaiting = false
      this.host.interrupt()
      this.host.note('info', this.host.strings().t('own.interjection'))
    }
    this.phase = phase
    this.partial = live.outcome.partial
  }

  private end(): void {
    this.continuous = false
    this.awaiting = false
    if (this.barging !== null) {
      // Ctrl+C or Esc: nothing the barge take heard is sent either
      this.interjected = false
      this.barging = null
      this.barges++
      void this.host
        .client()
        .call('voice.record', { action: 'stop' })
        .catch(() => null)
    }
    if (this.phase === 'recording' || this.phase === 'transcribing') {
      this.dropped = true
      void this.host
        .client()
        .call('voice.record', { action: 'stop' })
        .catch(() => null)
    }
    if (this.phase === 'speaking') void this.silence()
    this.phase = 'idle'
    this.partial = ''
  }

  private async silence(): Promise<void> {
    await this.host
      .client()
      .call('voice.play', { action: 'stop' })
      .catch(() => null)
  }

  /** After a spoken send: listen for the person talking over the answer, until it has been read. */
  private async barge(): Promise<void> {
    const mine = ++this.barges
    this.interjected = false
    const taken = await this.host
      .client()
      .call('voice.record', { action: 'start', barge: true })
      .catch(() => null)
    if (mine !== this.barges) return // ended with Esc or Ctrl+C
    this.barging = null
    // the person started talking after the last peek and the take was stopped: what it heard is still theirs
    const outcome = taken?.outcome
    const spoke = outcome?.kind === 'heard' || outcome?.kind === 'stop_phrase'
    if (!this.interjected && !(spoke && this.on && this.continuous && this.phase === 'idle')) return
    this.interjected = false
    if (this.phase === 'recording' || this.phase === 'transcribing') this.phase = 'idle'
    this.partial = ''
    if (taken !== null) await this.heard(taken.outcome)
    this.host.render()
  }

  /** The barge take ends, if nobody spoke into it (a take needs the microphone, or the answer is in); one the
   * person is talking into goes on, and what they say is the next message. */
  private async unbarge(): Promise<void> {
    const running = this.barging
    if (running === null || this.interjected) return
    const live = await this.host
      .client()
      .call('voice.record', { action: 'peek' })
      .catch(() => null)
    const phase = live?.outcome.kind === 'live' ? live.outcome.phase : 'idle'
    if (phase === 'recording' || phase === 'transcribing') {
      this.interjected = true
      return
    }
    await this.host
      .client()
      .call('voice.record', { action: 'stop' })
      .catch(() => null)
    await running
  }

  private async take(): Promise<void> {
    this.phase = 'recording'
    this.partial = ''
    this.dropped = false
    this.host.render()
    await this.unbarge()
    await this.host.taking()
    const taken = await this.host
      .client()
      .call('voice.record', { action: 'start' })
      .catch((error: unknown) => ({ outcome: { kind: 'failed', reason: String(error) } as const }))
    const dropped = this.dropped
    if (this.phase === 'recording' || this.phase === 'transcribing') this.phase = 'idle'
    this.partial = ''
    if (!dropped) await this.heard(taken.outcome)
    this.host.render()
  }

  /** What a take's outcome does (main's `voice.transcript` handling, the classic prompt's three silent takes). */
  private async heard(outcome: TakeOutcome): Promise<void> {
    const s = this.host.strings()
    switch (outcome.kind) {
      case 'heard': {
        this.silent = 0
        if (this.host.settings().submitMode === 'draft') return this.host.draft(outcome.text)
        this.awaiting = true
        await this.host.send(outcome.text)
        if (this.continuous && this.host.settings().bargeIn && this.barging === null)
          this.barging = this.barge()
        return
      }
      case 'silent': {
        this.silent++
        if (this.continuous && this.silent >= 3) {
          this.disable()
          return this.host.note('info', s.t('gatewayMsg.voice.noSpeechLimit'))
        }
        this.host.note('info', s.t('own.noSpeech'))
        if (this.continuous && this.on && this.host.ready()) void this.take()
        return
      }
      case 'stop_phrase':
        this.disable()
        return this.host.note('info', s.t('gatewayMsg.voice.stopPhrase'))
      case 'failed':
        this.continuous = false
        return this.host.note('error', s.t('own.voiceFailed', outcome.reason))
      case 'busy':
      case 'stopped':
      case 'live':
        return
      default: {
        const _exhaustive: never = outcome
        return _exhaustive
      }
    }
  }
}
