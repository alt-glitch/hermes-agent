import type { WakeStatus } from '@hermes/wire'
import type { Backends } from '../app/backends'
import type { ComposerBuffer } from '../composer/buffer'
import { createStore } from '../core/store'
import { requestMic } from './microphone'
import { captureFrames } from './pcm'

/** One owner per window. Tab changes, changing settings, playback and dictation
 * release the old claim before the next start, including a late permission grant. */
export const createWake = (backends: Backends) => {
  const listening = createStore<ComposerBuffer | null>(null)
  const requested = createStore<ComposerBuffer | null>(null)
  let finished = Promise.resolve()

  const arm = (
    profile: string,
    owner: ComposerBuffer,
    match: (hit: WakeStatus) => void,
    failed: (error: unknown) => void,
  ) => {
    const controller = new AbortController()
    const { signal } = controller
    const run = async () => {
      if (signal.aborted) return
      const client = await backends.client(profile)
      if (signal.aborted) return
      const status = await client.call('wake.control', { action: 'start' })
      let timer: ReturnType<typeof setInterval> | undefined
      let detected: WakeStatus | undefined
      try {
        if (signal.aborted) return
        const done = Promise.withResolvers<void>()
        signal.addEventListener('abort', () => done.resolve(), { once: true })
        const queue: string[] = []
        let sending = false
        const feed = async (pcm: string) => {
          if (signal.aborted || detected) return
          if (queue.length > 12) throw new Error('The wake word connection fell behind the microphone.')
          queue.push(pcm)
          if (sending) return
          sending = true
          while (queue.length && !signal.aborted) {
            // oxlint-disable-next-line no-await-in-loop -- inference consumes successive frames in order.
            const result = await client.call('wake.control', {
              action: 'feed',
              token: status.token,
              pcm: queue.shift() ?? '',
            })
            if (result.detected) {
              detected = result
              done.resolve()
              return
            }
          }
          sending = false
        }
        const receive = (pcm: string) => void feed(pcm).catch(done.reject)
        if (status.capture === 'local') {
          timer = setInterval(() => receive(''), 150)
          listening.set(owner)
        } else {
          const open = async () => {
            const stream = await requestMic(signal)
            for (const track of stream.getTracks()) {
              signal.addEventListener('abort', () => track.stop(), { once: true })
              track.addEventListener('ended', () => done.reject(new Error('Microphone disconnected')), {
                once: true,
              })
            }
            await captureFrames(stream, signal, 16000, status.frame_length, receive, done.reject)
            if (!signal.aborted) listening.set(owner)
          }
          void open().catch(done.reject)
        }
        await done.promise
        if (detected && !signal.aborted) {
          // Drop the detector's tracks before handing the mic to the conversation.
          controller.abort()
          match(detected)
        }
      } finally {
        clearInterval(timer)
        if (listening.get() === owner) listening.set(null)
        if (!detected)
          await client.call('wake.control', { action: 'stop', token: status.token }).catch(() => undefined)
      }
    }
    finished = finished
      .then(run)
      .catch((error: unknown) => {
        if (!signal.aborted) failed(error)
      })
      .finally(() => controller.abort())
    return () => controller.abort()
  }
  return { listening, requested, arm }
}
