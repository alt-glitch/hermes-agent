import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { stopsVoice, voiceOptions } from '../../voice/options'
import { commentary, liveEvents, type Delegation } from '../../voice/live-events'
import { detectInterruption } from '../../voice/interrupt'
import { spokenTurn } from '../../voice/commentary'
import { answerOf } from '../../voice/reply'
import { followWake } from '../../voice/wake-cue'
import { createStore } from '../../core/store'
import { emptyTranscript, receive } from '../../transcript/reduce'
import { simulate, word, type TurnSpec } from './support/server-model'
import { holds } from './support/holds'

test('a wake cue follows capture, suppresses repeated partials and clears on every exit', () => {
  const voice = createStore({ phase: 'opening', muted: false })
  const states: string[] = []
  const stop = followWake(voice, phase => states.push(phase))
  const listen = { phase: 'listening', muted: false }
  voice.set(listen)
  voice.set({ ...listen })
  voice.set({ ...listen, muted: true })
  voice.set(listen)
  voice.set({ ...listen, phase: 'thinking' })
  voice.set({ ...listen, phase: 'speaking' })
  voice.set(listen)
  stop()
  voice.set({ ...listen, phase: 'opening' })
  expect(states).toEqual([
    'detected',
    'capturing',
    'detected',
    'capturing',
    'detected',
    'capturing',
    'hidden',
  ])
})

test('only complete spoken commands end the conversation, including a localized override', () => {
  const defaults = voiceOptions({}).stops
  expect(stopsVoice('Hey, Hermes… THAT’S ALL!', defaults)).toBe(true)
  expect(stopsVoice('stop the timer please', defaults)).toBe(false)
  expect(stopsVoice('stop', voiceOptions({ voice: { stop_phrases: [] } }).stops)).toBe(false)
  holds(
    fc.property(
      fc.constantFrom('Пауза', '終わり', 'arrête', 'mañana', '结束', 'ﺗﻮﻗﻒ'),
      word,
      (phrase, extra) => {
        const custom = voiceOptions({ voice: { stop_phrases: [phrase] } }).stops
        expect(stopsVoice('Hermes, ' + phrase.toUpperCase() + '!', custom)).toBe(true)
        expect(stopsVoice('stop', custom)).toBe(false)
        expect(stopsVoice(phrase + ' ' + extra, custom)).toBe(false)
      },
    ),
    60,
  )
})

const turn = (text: string, end: TurnSpec['end']): TurnSpec => ({
  prompt: 'Again?',
  attach: false,
  mine: true,
  queued: false,
  steer: false,
  notice: false,
  rounds: [],
  final: { reasoning: 'private', text, cuts: [1] },
  end,
  breakAt: 2,
})

test('only the committed answer of the matching turn is spoken, even if prompts and replies repeat', () => {
  holds(
    fc.property(
      word,
      fc.constantFrom('failed', 'interrupted', 'answered') as fc.Arbitrary<TurnSpec['end']>,
      (text, end) => {
        const sim = simulate({ turns: [turn(text, 'answered'), turn(text, end)], refused: [] })
        const start = sim.states[0]
        if (!start) throw new Error('missing initial state')
        const initial = receive(emptyTranscript(sim.session), {
          session: sim.session,
          epoch: sim.epoch,
          seq: 0,
          event: { kind: 'reset', state: start },
        })
        const transcript = sim.frames.reduce(receive, initial)
        const [first, second] = [...transcript.ended]
        if (!first || !second) throw new Error('two completed turns expected')
        const previous = answerOf(transcript, first)
        const reply = answerOf(transcript, second)
        expect(previous?.text).toBe(text)
        if (end === 'answered') {
          expect(reply?.text).toBe(text)
          expect(reply?.message).not.toBe(previous?.message)
        } else expect(reply).toBeNull()
      },
    ),
    60,
  )
})

test('live transcript deltas are delegated once, and a stale peer cannot submit another request', () => {
  const accepted: Delegation[] = []
  const controller = new AbortController()
  const consume = liveEvents(
    {
      stops: ['stop'],
      delegate: request => accepted.push(request),
      stop: () => controller.abort(),
      closed: () => controller.abort(),
      error: message => {
        throw new Error(message)
      },
    },
    controller.signal,
  )
  const hear = (delta: string) => consume(JSON.stringify({ type: 'session.input_transcript.delta', delta }))
  const ask = (id: string) =>
    consume(JSON.stringify({ type: 'session.delegation.created', delegation: { id } }))
  consume('{')
  consume('{"type":"session.input_transcript.delta","delta":42}')
  ask('before-transcript')
  hear('Where is ')
  hear('the bowl?')
  ask('one')
  ask('one')
  ask('already-submitted')
  hear('Find the blue one.')
  ask('two')
  hear('Stop.')
  ask('three')
  hear('late request')
  ask('four')
  expect(controller.signal.aborted).toBe(true)
  expect(accepted.map(request => request.text)).toEqual(['Where is the bowl?', 'Find the blue one.'])
  expect(accepted[1]?.instructions).toContain('Where is the bowl?')
})

test('Live appends break long sentences without corrupting Unicode', () => {
  const encoder = new TextEncoder()
  holds(
    fc.property(fc.integer({ min: 340, max: 1300 }), fc.constantFrom('🤖', 'é', '門', 'A'), (n, char) => {
      const source = ('x' + char).repeat(n)
      const parts = commentary(source)
      expect(parts.join('')).toBe(source)
      for (const part of parts) {
        expect(part.isWellFormed()).toBe(true)
        expect(encoder.encode(part).length).toBeLessThanOrEqual(1400)
      }
    }),
    50,
  )
})

test('the live voice streams complete sentences and speaks each one only once, including after cancellation', async () => {
  const text = 'Here it is. In the kitchen.'
  const sim = simulate({ turns: [turn(text, 'answered')], refused: [] })
  const start = sim.states[0]
  if (!start) throw new Error('initial state missing')
  const initial = receive(emptyTranscript(sim.session), {
    session: sim.session,
    epoch: sim.epoch,
    seq: 0,
    event: { kind: 'reset', state: start },
  })
  const transcript = sim.frames.reduce(receive, initial)
  const [id] = transcript.ended
  if (!id) throw new Error('missing turn')
  const answer = answerOf(transcript, id)
  if (!answer) throw new Error('missing answer')
  expect(answer?.text).toBe(text)
  const run = async (cancel: boolean) => {
    const spoken: string[] = []
    const signal = new AbortController()
    const voice = spokenTurn(
      {
        speak: reply => {
          expect(reply.message).toBe(answer.message)
          spoken.push(reply.text)
        },
        progress: () => {
          throw new Error('unexpected progress')
        },
      },
      async raw => raw,
      signal.signal,
    )
    let current = initial
    for (const frame of sim.frames) {
      current = receive(current, frame)
      voice.observe(current, id)
    }
    if (cancel) signal.abort()
    await voice.finish(answer)
    return spoken
  }
  expect(await run(false)).toEqual(['Here it is.', 'In the kitchen.'])
  expect(await run(true)).toEqual([])
})

test('room calibration and speaker grace reject bleed, then sustained speech survives a short dip', () => {
  holds(
    fc.property(fc.integer({ min: 1, max: 4 }), dip => {
      const detect = detectInterruption(voiceOptions({}), 0)
      for (let ms = 0; ms < 550; ms += 50) expect(detect(ms, 0.018, null)).toBe('wait')
      for (let ms = 550; ms < 1050; ms += 50) expect(detect(ms, 0.18, 550)).toBe('wait')
      for (let ms = 1050; ms < 1550; ms += 50) expect(detect(ms, 0.052, 550)).toBe('wait')
      let result = 'wait'
      for (let i = 0; i < 7 && result === 'wait'; i++)
        result = detect(1550 + i * 50, i === dip ? 0.003 : 0.072, 550)
      expect(result).toBe('interrupt')
    }),
    12,
  )
  expect(detectInterruption(voiceOptions({}), 0)(5100, null, null)).toBe('rotate')
})
