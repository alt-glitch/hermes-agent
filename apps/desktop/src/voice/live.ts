/** One WebRTC voice session. The local peer owns all media. Only the SDP
 * exchange crosses the profile RPC and the project key stays on that server. */
import type { WireClient, LiveVoiceMessage } from '@hermes/wire'
import { commentary, liveEvents, type Events } from './live-events'
import { meter, requestMic } from './microphone'

interface LiveEvents extends Events {
  listening(): void
  speaking(active: boolean): void
}

const gather = async (peer: RTCPeerConnection, signal: AbortSignal) => {
  if (peer.iceGatheringState === 'complete') return
  await new Promise<void>(resolve => {
    const onState = () => {
      if (peer.iceGatheringState === 'complete') done()
    }
    const done = () => {
      clearTimeout(timer)
      peer.removeEventListener('icegatheringstatechange', onState)
      signal.removeEventListener('abort', done)
      resolve()
    }
    const timer = setTimeout(done, 10_000)
    peer.addEventListener('icegatheringstatechange', onState)
    signal.addEventListener('abort', done, { once: true })
  })
}

export const liveVoice = (events: LiveEvents, signal: AbortSignal) => {
  const peer = new RTCPeerConnection()
  const audio = new Audio()
  const channel = peer.createDataChannel('oai-events')
  const receive = liveEvents(events, signal)
  let microphone: MediaStream | undefined
  let muted = false
  let counter = 0
  let timeout: ReturnType<typeof setTimeout> | undefined
  const send = (type: string, content?: string, delegation?: string) => {
    if (channel.readyState !== 'open') return
    channel.send(JSON.stringify({ type, event_id: 'voice_' + ++counter, content, delegation_id: delegation }))
  }
  const mute = (next: boolean) => {
    muted = next
    for (const track of microphone?.getAudioTracks() ?? []) track.enabled = !next
    send(next ? 'session.input_audio.mute' : 'session.input_audio.unmute')
  }
  const lost = () => {
    if (!signal.aborted) events.closed(true)
  }
  channel.addEventListener(
    'message',
    event => {
      if (typeof event.data === 'string') receive(event.data)
    },
    { signal },
  )
  channel.addEventListener('close', lost, { signal })
  channel.addEventListener(
    'open',
    () => {
      clearTimeout(timeout)
      if (muted) mute(true)
      events.listening()
    },
    { signal },
  )
  peer.addEventListener(
    'connectionstatechange',
    () => {
      if (peer.connectionState === 'failed' || peer.connectionState === 'disconnected') lost()
    },
    { signal },
  )
  peer.addEventListener(
    'track',
    event => {
      if (event.track.kind !== 'audio') return
      const stream = new MediaStream([event.track])
      audio.srcObject = stream
      void audio.play().catch(lost)
      const monitor = meter(stream)
      if (!monitor) return
      let active = false
      let quiet = 0
      const timer = setInterval(() => {
        quiet = (monitor.level() ?? 0) > 0.012 ? 0 : quiet + 1
        const now = quiet === 0 || (active && quiet < 4)
        if (now !== active) events.speaking(now)
        active = now
      }, 100)
      signal.addEventListener(
        'abort',
        () => {
          clearInterval(timer)
          void monitor.context.close().catch(() => undefined)
        },
        { once: true },
      )
    },
    { signal },
  )
  const release = () => microphone?.getTracks().forEach(track => track.stop())
  signal.addEventListener(
    'abort',
    () => {
      clearTimeout(timeout)
      release()
      audio.pause()
      audio.srcObject = null
      try {
        send('session.close')
      } finally {
        channel.close()
        peer.close()
      }
    },
    { once: true },
  )

  const start = async (client: WireClient, history: readonly LiveVoiceMessage[]) => {
    microphone = await requestMic(signal)
    if (signal.aborted) return release()
    for (const track of microphone.getAudioTracks()) {
      track.enabled = !muted
      track.addEventListener('ended', lost, { signal })
      peer.addTrack(track, microphone)
    }
    await peer.setLocalDescription(await peer.createOffer())
    signal.throwIfAborted()
    await gather(peer, signal)
    signal.throwIfAborted()
    const sdp = peer.localDescription?.sdp
    if (!sdp) throw new Error('Missing WebRTC offer')
    const answer = await client.call('voice.live_session', { sdp, history })
    signal.throwIfAborted()
    timeout = setTimeout(lost, 15_000)
    await peer.setRemoteDescription({ type: 'answer', sdp: answer.sdp })
  }
  return {
    start,
    mute,
    finish: () =>
      send('session.instructions.append', 'The user has finished speaking. Respond now to their request.'),

    respond: (id: string, text: string) => {
      for (const part of commentary(text)) send('session.commentary.append', part, id)
    },
    progress: (id: string, text: string) => send('session.thinking.append', text, id),
  }
}
