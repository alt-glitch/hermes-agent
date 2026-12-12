/**
 * Dictation (main `use-voice-recorder.ts`, `portal-dictation-strip.tsx`): the mic records until
 * the person stops it, the take goes to `voice.transcribe` on the window's backend, and the words
 * land in the composer (or are sent, with Stop and send). Cancel and Escape drop the take. A take
 * belongs to the mount that started it: one settling after the composer left or after a cancel
 * changes nothing.
 */

import { Loader2, Square } from 'lucide-react'
import { useEffect, useRef, useState, type CSSProperties } from 'react'

import { useChatTab } from '../app/chat-profile'
import { record, transcribe, microphoneError, type Take } from '../voice/microphone'
import { useServices } from '../app/services'
import { Codicon } from '../ui/icon'
import './dictation.css'

export type DictationStatus = 'idle' | 'opening' | 'recording' | 'transcribing'

export interface Dictation {
  readonly status: DictationStatus
  readonly partial: string
  readonly startedAt: number | null
  /** The mic's loudness now, 0..1 (0 when no meter could be opened). */
  level(): number
  toggle(): void
  stop(andSend: boolean): Promise<void>
  cancel(): void
}

export const useDictation = (settle: (words: string, send: boolean) => void): Dictation => {
  const { backends, toasts, t, playback, workspace, route } = useServices()
  const { profile, buffer } = useChatTab()
  const [status, setStatus] = useState<DictationStatus>('idle')
  const [partial, setPartial] = useState('')
  const take = useRef<Take | null>(null)
  const owner = useRef<AbortController | null>(null)
  const apply = useRef(settle)
  apply.current = settle

  const cancel = (): void => {
    owner.current?.abort()
    owner.current = null
    take.current = null
    setPartial('')
    setStatus('idle')
  }
  useEffect(() => {
    const leave = () => {
      const here = route.get()
      if (
        owner.current &&
        (workspace.tabs.active.get().buffer !== buffer || here.kind === 'page' || here.kind === 'extension')
      )
        cancel()
    }
    const tab = workspace.tabs.active.subscribe(leave)
    const navigate = route.subscribe(leave)
    return () => {
      tab()
      navigate()
      cancel()
    }
  }, [buffer, workspace, route])

  const failed = (title: string, error: unknown): void => {
    cancel()
    toasts.show({ kind: 'error', title, message: microphoneError(error, t) })
  }

  const start = async (): Promise<void> => {
    if (owner.current !== null) return
    playback.stop()
    setStatus('opening')
    owner.current = new AbortController()
    const { signal } = owner.current
    const failure = (error: unknown) => {
      if (!signal.aborted) failed(t.t('notifications.voice.recordingFailed'), error)
    }
    try {
      // Ask this profile at the moment the microphone opens. Its Settings
      // resource may still be loading or may predate an external config edit.
      const recording = await record(signal, failure, { backends, profile, partial: setPartial })
      if (signal.aborted) return
      take.current = recording
      setStatus('recording')
    } catch (error) {
      failure(error)
    }
  }

  const stop = async (andSend: boolean): Promise<void> => {
    const live = take.current
    const signal = owner.current?.signal
    if (live === null || !signal) return
    take.current = null
    const draft = buffer.state.get()
    setStatus('transcribing')
    try {
      const words = await transcribe(backends, profile, live, signal)
      if (signal.aborted) return
      if (words === '' && !andSend)
        toasts.show({
          kind: 'warning',
          title: t.t('notifications.voice.noSpeechDetected'),
          message: t.t('notifications.voice.tryRecordingAgain'),
        })
      // Stop and send authorizes the draft as it was when Stop was pressed.
      // Newer edits or file choices stay available for review.
      const send = andSend && buffer.state.get() === draft
      if (send || words !== '') apply.current(words, send)
    } catch (error) {
      if (!signal.aborted) failed(t.t('notifications.voice.transcriptionFailed'), error)
    } finally {
      if (!signal.aborted) cancel()
    }
  }

  return {
    status,
    partial,
    startedAt: take.current?.startedAt ?? null,
    level: () => Math.min(1, (take.current?.level() ?? 0) * 4),
    toggle: () => {
      if (status === 'opening') cancel()
      else if (status === 'recording') void stop(false)
      else if (status === 'idle') void start()
    },
    stop,
    cancel,
  }
}

/** A provisional transcript stays separate from the editable draft. */
export const DictationPreview = ({ dictation }: { readonly dictation: Dictation }) =>
  dictation.partial && dictation.status === 'recording' ? (
    <span aria-live="polite" className="dictation-lane dictation-partial" dir="auto">
      {dictation.partial}
    </span>
  ) : null

const WAVE_BARS = 76
const WAVE_STEP_MS = 120
const WAVE_HOT = 0.3

const elapsed = (seconds: number): string => {
  const whole = Math.max(0, Math.floor(seconds))
  return `${Math.floor(whole / 60)}:${(whole % 60).toString().padStart(2, '0')}`
}

/** Loudness history, sampled every 120 ms: fast attack, slow decay, the oldest bar leaving left. */
const Waveform = ({ level }: { readonly level: () => number }) => {
  const [bars, setBars] = useState<readonly number[]>(() => Array.from({ length: WAVE_BARS }, () => 0))
  const smoothed = useRef(0)
  useEffect(() => {
    const timer = setInterval(() => {
      const now = level()
      smoothed.current += (now - smoothed.current) * (now > smoothed.current ? 0.55 : 0.08)
      setBars(previous => [...previous.slice(1), smoothed.current])
    }, WAVE_STEP_MS)
    return () => clearInterval(timer)
  }, [level])
  return (
    <span aria-hidden className="dictation-lane dictation-waveform">
      {bars.map((value, index) => {
        const style: CSSProperties & { readonly '--wave-level': number } = { '--wave-level': value }
        return (
          <span
            className="dictation-wave-bar"
            data-hot={value >= WAVE_HOT ? '' : undefined}
            key={index}
            style={style}
          />
        )
      })}
    </span>
  )
}

const Timer = ({ since }: { readonly since: number | null }) => {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 250)
    return () => clearInterval(timer)
  }, [])
  return (
    <span aria-hidden className="dictation-timer">
      {elapsed(since === null ? 0 : (now - since) / 1000)}
    </span>
  )
}

/** The recording row: cancel, the live waveform (or "Transcribing"), elapsed time, stop, stop and send. */
export const DictationStrip = ({ dictation }: { readonly dictation: Dictation }) => {
  const { t } = useServices()
  const waiting = dictation.status !== 'recording'
  const { cancel } = dictation
  useEffect(() => {
    if (dictation.status !== 'recording') return
    const onKey = (event: KeyboardEvent): void => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      event.preventDefault()
      cancel()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [dictation.status, cancel])
  return (
    <div className="dictation-strip" data-status={dictation.status}>
      <button
        aria-label={t.t('composer.cancelDictation')}
        className="dictation-button"
        onClick={cancel}
        title={t.t('composer.cancelDictation')}
        type="button"
      >
        <Codicon name="close" />
      </button>
      {waiting ? (
        <span aria-live="polite" className="dictation-lane dictation-processing">
          <Loader2 aria-hidden className="dictation-spin" size={14} />
          {dictation.status === 'transcribing' && <span>{t.t('composer.transcribing')}</span>}
        </span>
      ) : dictation.partial ? (
        <DictationPreview dictation={dictation} />
      ) : (
        <Waveform level={dictation.level} />
      )}
      <Timer since={dictation.startedAt} />
      <button
        aria-label={t.t('composer.stopDictation')}
        className="dictation-button"
        disabled={waiting}
        onClick={() => void dictation.stop(false)}
        title={t.t('composer.stopDictation')}
        type="button"
      >
        <Square aria-hidden className="dictation-square" size={10} />
      </button>
      <button
        aria-label={t.t('composer.stopAndSend')}
        className="dictation-button dictation-send"
        disabled={waiting}
        onClick={() => void dictation.stop(true)}
        title={t.t('composer.stopAndSend')}
        type="button"
      >
        <Codicon name="arrow-up" />
      </button>
    </div>
  )
}
