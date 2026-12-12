/** One hands-free conversation in a window. Its owner (the tab buffer) survives the
 * landing-to-session transition. No recording or late transcript follows a tab switch. */
import type { Receipt } from '@hermes/wire'
import type { WakeState } from '@hermes/desktop-ipc'

import type { Backends } from '../app/backends'
import type { ComposerBuffer } from '../composer/buffer'
import { createStore } from '../core/store'
import type { Translator } from '../i18n/load'
import type { MessageKey } from '../i18n/types'
import type { Toasts } from '../notify/toasts'
import type { LiveSession } from '../session/live'
import { messageOf } from '../transcript/order'
import { spokenTurn } from './commentary'
import { liveVoice } from './live'
import { detectInterruption } from './interrupt'
import { historyOf, type Delegation } from './live-events'
import { record, transcribe, microphoneError, type Take } from './microphone'
import { voiceOptions, stopsVoice, type VoiceOptions } from './options'
import { createWake } from './wake'
import { followWake } from './wake-cue'
import type { Playback } from './playback'
import { waitForReply } from './reply'

type Phase = 'opening' | 'listening' | 'transcribing' | 'thinking' | 'preparingAudio' | 'speaking'

interface Active {
  readonly phase: Phase
  readonly muted: boolean
  readonly partial: string
  readonly owner: ComposerBuffer
}

interface Start {
  readonly owner: ComposerBuffer
  readonly profile: string
  readonly open: () => Promise<LiveSession>
  readonly existing: LiveSession | null
  readonly wakeCue?: (state: WakeState) => void
  readonly t: Translator
}

const withdraw = (session: LiveSession, receipt: Receipt) => {
  const t = session.transcript.get()
  const turn = receipt.turn ?? t.turnOf.get(messageOf(receipt.request))
  if (turn && t.turn?.id === turn) void session.interrupt(turn).catch(() => undefined)
  else if (!turn && receipt.status === 'queued') void session.unqueue(receipt.request).catch(() => undefined)
}

export const createVoice = (backends: Backends, playback: Playback, toasts: Toasts) => {
  const state = createStore<Active | null>(null)
  const wake = createWake(backends)
  let current: ReturnType<typeof conversation> | null = null
  const end = () => {
    wake.requested.set(null)
    current?.close()
    current = null
    state.set(null)
  }
  const start = (request: Start) => {
    end()
    playback.stop()
    state.set({ owner: request.owner, phase: 'opening', muted: false, partial: '' })
    current = conversation(request)
    void current.start()
  }

  const conversation = ({ owner, profile, open, existing, t, wakeCue }: Start) => {
    const lifetime = new AbortController()
    const hideCue = wakeCue && followWake(state, wakeCue)
    let live = existing
    let opening: Promise<LiveSession> | null = null
    let duplex: ReturnType<typeof liveVoice> | null = null
    let speaking = false
    let options: VoiceOptions
    let microphone: AbortController | null = null
    let response: AbortController | null = null
    let admitted: Receipt | null = null
    let finish: (() => void) | null = null
    let audible: { text: string; from: number; until: number } | null = null
    const phase = (next: Phase) => {
      const active = state.get()
      if (active && !lifetime.signal.aborted) state.set({ ...active, phase: next, partial: '' })
    }
    const onPlayback = playback.state.subscribe(() => {
      const playing = playback.state.get()
      if (playing?.source === 'conversation' && playing.status === 'speaking') {
        if (audible?.until !== Infinity) audible = { text: playing.text, from: Date.now(), until: Infinity }
        phase('speaking')
      } else if (audible?.until === Infinity) audible.until = Date.now()
    })
    const echoAt = (time: number): string | null =>
      audible && audible.from <= time && time - audible.until <= 3000 ? audible.text : null
    const fail = (title: MessageKey, error: unknown) => {
      if (lifetime.signal.aborted) return
      toasts.show({
        kind: 'error',
        title: t.t(title),
        message: microphoneError(error, t),
      })
      end()
    }
    const release = () => {
      microphone?.abort()
      microphone = null
      finish = null
    }
    const interrupt = () => {
      response?.abort()
      response = null
      playback.stop()
      if (admitted && live) withdraw(live, admitted)
      admitted = null
    }

    // Monitor the same speaker throughout generation and playback. If the speaker
    // interrupts, keep this recording so speech before the trigger is not clipped.
    const listen = async (monitor = false): Promise<void> => {
      release()
      if (lifetime.signal.aborted) return
      if (!monitor) phase('opening')
      if (state.get()?.muted || (monitor && !options.barge)) return
      microphone = new AbortController()
      const { signal } = microphone
      const failure = (error: unknown) => {
        if (!signal.aborted) fail('notifications.voice.recordingFailed', error)
      }
      try {
        const partial = (text: string) => {
          const active = state.get()
          if (
            !signal.aborted &&
            active?.owner === owner &&
            active.phase === 'listening' &&
            active.partial !== text
          )
            state.set({ ...active, partial: text })
        }
        const take = await record(
          signal,
          failure,
          options.streaming && !monitor ? { backends, profile, partial } : undefined,
        )
        if (signal.aborted) return
        if (!monitor) phase('listening')
        watch(take, monitor, signal)
      } catch (error) {
        failure(error)
      }
    }

    const watch = (take: Take, monitor: boolean, signal: AbortSignal) => {
      let onset: number | null = null
      let lastSound = take.startedAt
      let limitAt = take.startedAt + options.limitMs
      const monitorSpeech = detectInterruption(options, take.startedAt)
      const submit = () => {
        finish = null
        clearInterval(timer)
        phase('transcribing')
        void hear(take, signal, echoAt(onset ?? Date.now()))
      }
      const timer = setInterval(() => {
        const now = Date.now()
        const level = take.level()
        if (monitor) {
          const action = monitorSpeech(now, level, audible?.until === Infinity ? audible.from : null)
          if (action === 'wait') return
          // A quiet pre-roll is discarded locally. Keep the triggering take from
          // its beginning so a spelling correction never loses its first words.
          if (action === 'rotate') return void listen(true)
          monitor = false
          onset = now
          limitAt = now + Math.min(30_000, options.limitMs)
          lastSound = now
          interrupt()
          phase('listening')
          finish = submit
        }
        if (level !== null && level >= options.threshold) {
          onset ??= now
          lastSound = now
        }
        if (onset !== null && now - lastSound >= options.silenceMs) submit()
        else if (now >= limitAt) {
          if (onset !== null || level === null) submit()
          else void listen()
        }
      }, 50)
      signal.addEventListener('abort', () => clearInterval(timer), { once: true })
      if (!monitor) finish = submit
    }

    const hear = async (take: Take, signal: AbortSignal, echo: string | null) => {
      try {
        const text = await transcribe(backends, profile, take, signal, echo)
        if (signal.aborted) return
        if (!text) return void listen()
        if (stopsVoice(text, options.stops)) return end()
        release()
        void submit(text)
      } catch (error) {
        if (!signal.aborted) fail('notifications.voice.transcriptionFailed', error)
      }
    }

    const idle = () => {
      response = null
      if (duplex) phase(speaking ? 'speaking' : 'listening')
      else void listen()
    }
    const submit = async (text: string, delegation?: Delegation) => {
      response = new AbortController()
      const { signal } = response
      phase('thinking')
      try {
        live ??= await (opening ??= open())
        await live.ready
        if (signal.aborted) return
        const transcript = live.transcript.get()
        const fresh = transcript.header === null && !transcript.stored.size
        const receipt = await live.send({
          text,
          attachments: [],
          ...(delegation ? { instructions: delegation.instructions } : {}),
          ...(fresh ? { create: { source: 'desktop', cwd: live.initialCwd } } : {}),
          ...(transcript.turn ? { mode: 'queue' } : {}),
        })
        if ('refused' in receipt) throw new Error(receipt.refused)
        if (signal.aborted) return withdraw(live, receipt)
        admitted = receipt
        if (!duplex) void listen(true)
        const channel = duplex
        const commentary = spokenTurn(
          channel && delegation
            ? {
                speak: reply => channel.respond(delegation.id, reply.text),
                progress: message => channel.progress(delegation.id, message),
              }
            : {
                speak: async reply => {
                  phase('preparingAudio')
                  await playback.play({ ...reply, source: 'conversation', profile })
                  if (!signal.aborted && admitted) phase('thinking')
                },
              },
          async raw => {
            const client = await backends.client(profile)
            return (await client.call('voice.render', { text: raw })).text
          },
          signal,
        )
        const answer = await waitForReply(live, receipt, signal, commentary.observe)
        if (signal.aborted) return
        admitted = null
        await commentary.finish(answer)
        if (signal.aborted) return
        idle()
      } catch (error) {
        if (signal.aborted) return
        if (duplex && delegation) {
          toasts.show({
            kind: 'error',
            title: t.t('notifications.voice.liveDelegationFailed'),
            message: String(error),
          })
          duplex.respond(delegation.id, 'The agent could not complete this request.')
          idle()
        } else
          fail(
            state.get()?.phase === 'preparingAudio'
              ? 'notifications.voice.playbackFailed'
              : 'notifications.voice.couldNotStartSession',
            error,
          )
      }
    }

    return {
      start: async () => {
        try {
          const client = await backends.client(profile)
          const [config, status] = await Promise.all([
            client.call('config.get', { keys: ['voice', 'stt'] }),
            client.call('voice.live_status'),
          ])
          if (lifetime.signal.aborted) return
          options = voiceOptions(config.values)
          const phrase = options.stops[0]
          if (phrase)
            toasts.show({ kind: 'info', message: t.t('notifications.voice.sayStopToEnd', { phrase }) })
          if (status.mode === 'gpt-live' && status.available) {
            duplex = liveVoice(
              {
                stops: options.stops,
                stop: end,
                closed: lost => {
                  toasts.show({
                    kind: 'warning',
                    title: t.t('notifications.voice.liveEnded'),
                    message: t.t(
                      lost
                        ? 'notifications.voice.liveEndedConnectionLost'
                        : 'notifications.voice.liveEndedClosed',
                    ),
                  })
                  end()
                },
                listening: () => phase('listening'),
                speaking: active => {
                  speaking = active
                  if (!response) phase(active ? 'speaking' : 'listening')
                },
                error: message => {
                  toasts.show({ kind: 'warning', title: t.t('notifications.voice.liveError'), message })
                },
                delegate: request => {
                  interrupt()
                  void submit(request.text, request)
                },
              },
              lifetime.signal,
            )
            await duplex.start(client, historyOf(existing?.transcript.get()))
          } else {
            if (status.mode === 'gpt-live')
              toasts.show({
                kind: 'warning',
                message: t.t('notifications.voice.liveUnavailable', {
                  reason: t.t('composer.voiceEngineLiveNeedsKey'),
                }),
              })
            void listen()
          }
        } catch (error) {
          fail('notifications.voice.couldNotStartSession', error)
        }
      },
      close: () => {
        lifetime.abort()
        hideCue?.()
        onPlayback()
        release()
        interrupt()
      },
      mute: () => {
        const active = state.get()
        if (!active || !options) return
        state.set({ ...active, muted: !active.muted, partial: '' })
        if (duplex) duplex.mute(!active.muted)
        else if (!active.muted) release()
        else void listen(response !== null)
      },
      stop: () => {
        if (finish) finish()
        else if (response) {
          interrupt()
          idle()
        } else duplex?.finish()
      },
      owner,
    }
  }

  return {
    state,
    wake,
    start,
    end,
    mute: () => current?.mute(),
    stop: () => current?.stop(),
  }
}
export type Voice = ReturnType<typeof createVoice>
