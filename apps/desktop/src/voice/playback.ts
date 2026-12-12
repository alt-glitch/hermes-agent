/** A window owns one speech output. Switching chats, hitting Stop or starting another
 * reply invalidates both a pending synthesis and any audio already playing. */
import { RpcError, type Speech, type SpeechPart } from '@hermes/wire'

import { createStore, type ReadStore } from '../core/store'

export interface Utterance {
  readonly source: 'manual' | 'automatic' | 'conversation'
  readonly profile: string
  readonly message: string
  readonly text: string
}

export interface Playing extends Utterance {
  readonly status: 'preparing' | 'speaking'
}

export interface Playback {
  readonly state: ReadStore<Playing | null>
  /** Resolves true after the last clip played, false if stopped or superseded. */
  play(reply: Utterance): Promise<boolean>
  stop(): void
}

type Output = (part: SpeechPart, signal: AbortSignal, audible: () => void) => Promise<void>

const playClip: Output = async (part, signal, audible) => {
  const audio = new Audio()
  const url = URL.createObjectURL(new Blob([Uint8Array.fromBase64(part.audio)], { type: part.mime }))
  const listeners = new AbortController()
  const options = { signal: listeners.signal, once: true }
  let stall: ReturnType<typeof setTimeout> | undefined
  try {
    await new Promise<void>((resolve, reject) => {
      // Some codecs emit neither an error nor an ended event after a stalled
      // decode. Rearm on progress, so long narration can play to completion.
      const arm = () => {
        clearTimeout(stall)
        stall = setTimeout(() => reject(new Error('Audio playback stalled')), 15_000)
      }
      arm()
      audio.addEventListener('timeupdate', arm, { signal: listeners.signal })
      signal.addEventListener('abort', () => resolve(), options)
      audio.addEventListener('playing', audible, options)
      audio.addEventListener('ended', () => resolve(), options)
      audio.addEventListener(
        'error',
        () => reject(new Error(audio.error?.message || 'Audio playback failed')),
        options,
      )
      audio.src = url
      void audio.play().catch(reject)
    })
  } finally {
    clearTimeout(stall)
    listeners.abort()
    audio.pause()
    audio.removeAttribute('src')
    audio.load()
    URL.revokeObjectURL(url)
  }
}

export const createPlayback = (
  synthesize: (profile: string, text: string) => Promise<Speech>,
  output: Output = playClip,
): Playback => {
  const state = createStore<Playing | null>(null)
  let owner: AbortController | null = null
  const stop = () => {
    owner?.abort()
    owner = null
    state.set(null)
  }
  return {
    state,
    stop,
    play: async reply => {
      stop()
      owner = new AbortController()
      const { signal } = owner
      const preparing = { ...reply, text: '', status: 'preparing' } as const
      state.set(preparing)
      try {
        const first = await synthesize(reply.profile, reply.text)
        for (const part of [first, ...first.remaining]) {
          if (signal.aborted) return false
          state.set(preparing)
          if (signal.aborted) return false
          let pending = true
          const audible = () => {
            if (!pending || signal.aborted) return
            pending = false
            state.set({ ...reply, text: part.text, status: 'speaking' })
          }
          try {
            // oxlint-disable-next-line no-await-in-loop -- each clip follows the end of the preceding one
            await output(part, signal, audible)
          } finally {
            pending = false
          }
        }
        return !signal.aborted
      } catch (error) {
        if (signal.aborted) return false
        if (
          error instanceof RpcError &&
          error.kind === 'bad_response' &&
          error.message.endsWith('.text: missing')
        )
          throw new Error('Update and restart the gateway to play speech with this version of Desktop.', {
            cause: error,
          })
        throw error
      } finally {
        if (!signal.aborted) stop()
      }
    },
  }
}
