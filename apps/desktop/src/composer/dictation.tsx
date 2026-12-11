/**
 * Dictation (main `use-voice-recorder.ts`, `portal-dictation-strip.tsx`): the mic records until
 * the person stops it, the take goes to `voice.transcribe` on the window's backend, and the words
 * land in the composer (or are sent, with Stop and send). Cancel and Escape drop the take. A take
 * belongs to the mount that started it: one settling after the composer left or after a cancel
 * changes nothing.
 */

import { Loader2, Square } from 'lucide-react'
import { useEffect, useRef, useState, type CSSProperties } from 'react'

import { useServices } from '../app/services'
import { Codicon } from '../ui/icon'
import './dictation.css'

export type DictationStatus = 'idle' | 'recording' | 'transcribing'

interface Take {
  readonly recorder: MediaRecorder
  readonly stream: MediaStream
  readonly chunks: Blob[]
  readonly analyser: AnalyserNode | null
  readonly audio: AudioContext | null
  readonly startedAt: number
}

export interface Dictation {
  readonly status: DictationStatus
  readonly startedAt: number | null
  /** The mic's loudness now, 0..1 (0 when no meter could be opened). */
  level(): number
  toggle(): void
  stop(andSend: boolean): void
  cancel(): void
}

const base64Of = async (blob: Blob): Promise<string> => {
  const bytes = new Uint8Array(await blob.arrayBuffer())
  let binary = ''
  for (let start = 0; start < bytes.length; start += 0x8000)
    binary += String.fromCharCode(...bytes.subarray(start, start + 0x8000))
  return btoa(binary)
}

const release = (take: Take): void => {
  for (const track of take.stream.getTracks()) track.stop()
  void take.audio?.close().catch(() => undefined)
}

const meter = (stream: MediaStream): { audio: AudioContext; analyser: AnalyserNode } | null => {
  try {
    const audio = new AudioContext()
    const analyser = audio.createAnalyser()
    analyser.fftSize = 512
    audio.createMediaStreamSource(stream).connect(analyser)
    return { audio, analyser }
  } catch {
    return null
  }
}

export const useDictation = (on: {
  /** The take's words, for the composer. */
  readonly text: (words: string) => void
  /** Stop and send: the words (possibly empty) and send what the composer holds. */
  readonly send: (words: string) => void
}): Dictation => {
  const { backends, toasts, t } = useServices()
  const [status, setStatus] = useState<DictationStatus>('idle')
  const take = useRef<Take | null>(null)
  const handlers = useRef(on)
  handlers.current = on

  useEffect(
    () => () => {
      const live = take.current
      take.current = null
      if (live !== null) {
        live.recorder.stop()
        release(live)
      }
    },
    [],
  )

  const failed = (title: string, error: unknown): void => {
    toasts.show({ kind: 'error', title, message: error instanceof Error ? error.message : String(error) })
  }

  const start = async (): Promise<void> => {
    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch (error) {
      failed(t.t('notifications.voice.recordingFailed'), error)
      return
    }
    const recorder = new MediaRecorder(stream)
    const metered = meter(stream)
    const next: Take = {
      recorder,
      stream,
      chunks: [],
      analyser: metered?.analyser ?? null,
      audio: metered?.audio ?? null,
      startedAt: Date.now(),
    }
    recorder.addEventListener('dataavailable', event => {
      if (event.data.size > 0) next.chunks.push(event.data)
    })
    take.current = next
    recorder.start(250)
    setStatus('recording')
  }

  const stop = (andSend: boolean): void => {
    const live = take.current
    if (live === null || status !== 'recording') return
    setStatus('transcribing')
    live.recorder.addEventListener(
      'stop',
      () => {
        release(live)
        void finish(live, andSend)
      },
      { once: true },
    )
    live.recorder.stop()
  }

  const finish = async (live: Take, andSend: boolean): Promise<void> => {
    const current = (): boolean => take.current === live
    const blob = new Blob(live.chunks, { type: live.recorder.mimeType || 'audio/webm' })
    try {
      const words =
        blob.size === 0
          ? ''
          : (
              await (
                await backends.client()
              ).call('voice.transcribe', {
                audio: await base64Of(blob),
                mime: blob.type.split(';')[0] ?? 'audio/webm',
              })
            ).text.trim()
      if (!current()) return
      if (words === '' && !andSend)
        toasts.show({
          kind: 'warning',
          title: t.t('notifications.voice.noSpeechDetected'),
          message: t.t('notifications.voice.tryRecordingAgain'),
        })
      if (andSend) handlers.current.send(words)
      else if (words !== '') handlers.current.text(words)
    } catch (error) {
      if (current()) failed(t.t('notifications.voice.transcriptionFailed'), error)
    } finally {
      if (current()) {
        take.current = null
        setStatus('idle')
      }
    }
  }

  const cancel = (): void => {
    const live = take.current
    take.current = null
    setStatus('idle')
    if (live === null) return
    if (live.recorder.state !== 'inactive') live.recorder.stop()
    release(live)
  }

  const level = (): number => {
    const analyser = take.current?.analyser
    if (analyser === undefined || analyser === null) return 0
    const samples = new Uint8Array(analyser.fftSize)
    analyser.getByteTimeDomainData(samples)
    let sum = 0
    for (const sample of samples) sum += ((sample - 128) / 128) ** 2
    return Math.min(1, Math.sqrt(sum / samples.length) * 4)
  }

  return {
    status,
    startedAt: take.current?.startedAt ?? null,
    level,
    toggle: () => {
      if (status === 'recording') stop(false)
      else if (status === 'idle') void start()
    },
    stop,
    cancel,
  }
}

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
  const transcribing = dictation.status === 'transcribing'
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
        disabled={transcribing}
        onClick={cancel}
        title={t.t('composer.cancelDictation')}
        type="button"
      >
        <Codicon name="close" />
      </button>
      {transcribing ? (
        <span aria-live="polite" className="dictation-lane dictation-processing">
          <Loader2 aria-hidden className="dictation-spin" size={14} />
          <span>{t.t('composer.transcribing')}</span>
        </span>
      ) : (
        <Waveform level={dictation.level} />
      )}
      <Timer since={dictation.startedAt} />
      <button
        aria-label={t.t('composer.stopDictation')}
        className="dictation-button"
        disabled={transcribing}
        onClick={() => dictation.stop(false)}
        title={t.t('composer.stopDictation')}
        type="button"
      >
        <Square aria-hidden className="dictation-square" size={10} />
      </button>
      <button
        aria-label={t.t('composer.stopAndSend')}
        className="dictation-button dictation-send"
        disabled={transcribing}
        onClick={() => dictation.stop(true)}
        title={t.t('composer.stopAndSend')}
        type="button"
      >
        <Codicon name="arrow-up" />
      </button>
    </div>
  )
}
