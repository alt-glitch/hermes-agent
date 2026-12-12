/** Frame an already authorized microphone. Its owner decides when to release the tracks. */
export const captureFrames = async (
  stream: MediaStream,
  signal: AbortSignal,
  sampleRate: number,
  length: number,
  receive: (frame: string) => void,
  fail: (error: Error) => void,
): Promise<() => Promise<void>> => {
  signal.throwIfAborted()
  const audio = new AudioContext({ sampleRate })
  let node: AudioWorkletNode | undefined
  let source: MediaStreamAudioSourceNode | undefined
  const flushed = Promise.withResolvers<void>()
  let deadline: ReturnType<typeof setTimeout> | undefined
  const lost = () => {
    if (!signal.aborted) fail(new Error('Microphone stopped delivering audio'))
  }
  const release = () => {
    signal.removeEventListener('abort', release)
    clearTimeout(deadline)
    flushed.resolve()
    node?.port.close()
    node?.disconnect()
    source?.disconnect()
    void audio.close().catch(() => undefined)
  }
  signal.addEventListener('abort', release, { once: true })
  try {
    const { default: worklet } = await import('./pcm-worklet.ts?worker&url')
    signal.throwIfAborted()
    await audio.audioWorklet.addModule(worklet)
    signal.throwIfAborted()
    source = audio.createMediaStreamSource(stream)
    node = new AudioWorkletNode(audio, 'hermes-pcm', {
      channelCount: 1,
      channelCountMode: 'explicit',
      numberOfOutputs: 0,
      processorOptions: { length },
    })
    node.addEventListener('processorerror', lost)
    node.port.addEventListener('message', ({ data }: MessageEvent<ArrayBuffer | null>) => {
      if (data === null) return flushed.resolve()
      if (signal.aborted) return
      clearTimeout(deadline)
      deadline = setTimeout(lost, 4000)
      receive(new Uint8Array(data).toBase64())
    })
    node.port.start()
    source.connect(node)
    deadline = setTimeout(lost, 4000)
    await audio.resume()
    signal.throwIfAborted()
    if (audio.state !== 'running') throw new Error('Microphone is suspended')
    return () => {
      node?.port.postMessage('flush', [])
      return flushed.promise
    }
  } catch (error) {
    if (!signal.aborted) release()
    throw error
  }
}
