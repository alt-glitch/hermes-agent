/** One microphone take, shared by dictation, conversation and interruption capture.
 * A late permission grant belongs to the original request, even if another chat is now open. */
import type { Backends } from '../app/backends'
import { startDictation, type LiveDictation } from './streaming'
import type { Translator } from '../i18n/load'

export const microphoneError = (error: unknown, t: Translator): string => {
  if (error instanceof DOMException) {
    switch (error.name) {
      case 'NotAllowedError':
        return t.t('notifications.voice.microphonePermissionDenied')
      case 'NotFoundError':
        return t.t('notifications.voice.noMicrophone')
      case 'NotReadableError':
        return t.t('notifications.voice.microphoneInUse')
      case 'OverconstrainedError':
        return t.t('notifications.voice.microphoneConstraintsUnsupported')
      case 'NotSupportedError':
        return t.t('notifications.voice.microphoneUnsupported')
      case 'SecurityError':
        return t.t('notifications.voice.microphoneNeedsHttps')
    }
  }
  return error instanceof Error ? error.message : String(error)
}

/** Permission UI can outlive its chat. Stop a late grant before any audio is consumed. */
export const requestMic = async (signal: AbortSignal): Promise<MediaStream> => {
  signal.throwIfAborted()
  if (!navigator.mediaDevices?.getUserMedia)
    throw new DOMException(
      'Microphone unavailable',
      window.isSecureContext ? 'NotSupportedError' : 'SecurityError',
    )
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { autoGainControl: true, echoCancellation: true, noiseSuppression: true },
  })
  if (signal.aborted) {
    for (const track of stream.getTracks()) track.stop()
    signal.throwIfAborted()
  }
  return stream
}

export interface Take {
  readonly startedAt: number
  /** Normalized RMS or null if the device has no working level meter. */
  level(): number | null
  stop(echo?: string | null): Promise<{ audio: Blob; text: string | null }>
}

export const meter = (stream: MediaStream) => {
  let context: AudioContext | undefined
  try {
    context = new AudioContext()
    const analyser = context.createAnalyser()
    analyser.fftSize = 1024
    const samples = new Float32Array(analyser.fftSize)
    context.createMediaStreamSource(stream).connect(analyser)
    return {
      context,
      level: () => {
        if (context?.state !== 'running') return null
        analyser.getFloatTimeDomainData(samples)
        let sum = 0
        for (const sample of samples) sum += sample * sample
        return Math.sqrt(sum / samples.length)
      },
    }
  } catch {
    void context?.close().catch(() => undefined)
    return null
  }
}

export const record = async (
  signal: AbortSignal,
  failed: (error: Error) => void,
  live?: LiveDictation,
): Promise<Take> => {
  const stream = await requestMic(signal)
  const tracks = stream.getTracks()
  const release = () => tracks.forEach(track => track.stop())
  try {
    signal.throwIfAborted()
    const recorder = new MediaRecorder(stream)
    const chunks: Blob[] = []
    const result = Promise.withResolvers<Blob>()
    recorder.addEventListener('dataavailable', event => {
      if (event.data.size > 0) chunks.push(event.data)
    })
    signal.addEventListener('abort', release, { once: true })
    const finish = live ? await startDictation(stream, signal, live).catch(() => null) : null
    signal.removeEventListener('abort', release)
    signal.throwIfAborted()
    recorder.start(250)
    const audio = meter(stream)
    const startedAt = Date.now()
    const stop = async (echo: string | null = null) => {
      const words = finish?.(echo)
      if (recorder.state !== 'inactive') recorder.stop()
      return { audio: await result.promise, text: (await words) ?? null }
    }
    const cancel = () => {
      if (recorder.state !== 'inactive') recorder.stop()
      release()
    }
    signal.addEventListener('abort', cancel, { once: true })
    const lost = () => {
      if (!signal.aborted) failed(new Error('Microphone disconnected'))
      cancel()
    }
    for (const track of tracks) track.addEventListener('ended', lost, { once: true })
    recorder.addEventListener('error', lost, { once: true })
    recorder.addEventListener(
      'stop',
      () => {
        signal.removeEventListener('abort', cancel)
        release()
        void audio?.context.close().catch(() => undefined)
        result.resolve(new Blob(chunks, { type: recorder.mimeType || 'audio/webm' }))
      },
      { once: true },
    )
    return { startedAt, stop, level: () => audio?.level() ?? null }
  } catch (error) {
    release()
    throw error
  }
}

export const transcribe = async (
  backends: Backends,
  profile: string,
  recording: Take,
  signal: AbortSignal,
  echo: string | null = null,
): Promise<string> => {
  const { audio: blob, text } = await recording.stop(echo)
  if (text !== null) return text
  if (blob.size === 0 || signal.aborted) return ''
  const client = await backends.client(profile)
  const audio = new Uint8Array(await blob.arrayBuffer()).toBase64()
  if (signal.aborted) return ''
  const result = await client.call('voice.transcribe', { audio, mime: blob.type, echo_of: echo })
  return result.text.trim()
}
