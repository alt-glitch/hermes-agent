import type { Backends } from '../app/backends'
import { captureFrames } from './pcm'

export interface LiveDictation {
  readonly backends: Backends
  readonly profile: string
  readonly partial: (text: string) => void
}

/** Send microphone frames in order even when a recognition service is still
 * opening. The MediaRecorder always runs alongside this optional path. A dead
 * stream only clears the preview. The complete take can still be uploaded. */
export const startDictation = async (
  stream: MediaStream,
  owner: AbortSignal,
  { backends, profile, partial }: LiveDictation,
) => {
  const client = await backends.client(profile)
  const status = await client.call('voice.stream', { action: 'status' })
  if (!status.sample_rate || owner.aborted) return null

  const capture = new AbortController()
  let pending = 0
  let failed = false
  let ending = false
  let token = ''
  let frames = 0
  const cancel = () => {
    if (failed) return
    failed = true
    capture.abort()
    if (!owner.aborted) partial('')
    if (token) void client.call('voice.stream', { action: 'cancel', token }).catch(() => undefined)
  }
  owner.addEventListener('abort', cancel, { once: true })
  const connect = async () => {
    const result = await client.call('voice.stream', { action: 'start' })
    token = result.token
    if (failed && token) {
      await client.call('voice.stream', { action: 'cancel', token })
    } else if (!token || result.sample_rate !== status.sample_rate) cancel()
  }
  let ready = connect().catch(cancel)

  const receive = (pcm: string) => {
    if (failed) return
    // A six-second connection delay can queue at most sixty 100 ms blocks.
    if (pending >= 80) return cancel()
    pending += 1
    const send = async () => {
      pending -= 1
      if (failed) return
      const progress = await client.call('voice.stream', { action: 'feed', token, pcm })
      frames += 1
      if (!failed && !ending) partial(progress.transcript)
    }
    ready = ready.then(send).catch(cancel)
  }
  try {
    const flush = await captureFrames(
      stream,
      capture.signal,
      status.sample_rate,
      status.frame_length,
      receive,
      cancel,
    )
    return async (echo: string | null): Promise<string | null> => {
      ending = true
      try {
        if (failed) return null
        await flush()
        capture.abort()
        await ready
        if (failed || frames === 0) return null
        const result = await client.call('voice.stream', { action: 'end', token, echo_of: echo })
        token = ''
        return result.final ? result.transcript.trim() : null
      } catch {
        return null
      } finally {
        owner.removeEventListener('abort', cancel)
        cancel()
      }
    }
  } catch {
    cancel()
    return null
  }
}
