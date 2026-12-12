/** A stop during synthesis must silence even a late reply (main's cea0e00459). */
import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { field, lineTransport, parseJson, WireClient } from '@hermes/wire'

import { recentSpeech } from '../../voice/audible'
import { createPlayback, type Utterance } from '../../voice/playback'
import { holds } from './support/holds'

const line = (count: number): Utterance => ({
  message: String(count),
  text: 'Reply',
  profile: 'agent',
  source: 'manual',
})

test('only the current synthesis reaches audio when calls settle in arbitrary order', async () => {
  await holds(
    fc.asyncProperty(
      fc.uniqueArray(fc.nat(), { minLength: 1, maxLength: 12 }),
      fc.boolean(),
      async (order, stop) => {
        const pending = order.map(() => Promise.withResolvers<void>())
        const spoken: number[] = []
        let index = 0
        const playback = createPlayback(
          async () => {
            const id = index++
            await pending[id]?.promise
            return { audio: String(id), mime: 'audio/mp3', text: 'Reply', remaining: [] }
          },
          async ({ audio }, _signal, playing) => {
            expect(playback.state.get()?.status).toBe('preparing')
            playing()
            expect(playback.state.get()?.status).toBe('speaking')
            spoken.push(Number(audio))
          },
        )
        const calls = order.map((_, i) => playback.play(line(i)))
        if (stop) playback.stop()
        for (const key of order.toSorted((a, b) => a - b)) {
          pending[order.indexOf(key)]?.resolve()
        }
        await Promise.all(calls)
        expect(spoken).toEqual(stop ? [] : [order.length - 1])
        expect(playback.state.get()).toBeNull()
      },
    ),
    100,
  )
})

test('a stop ends the current clip and never plays the next clip', async () => {
  const spoken: string[] = []
  const playback = createPlayback(
    async () => ({
      audio: 'first',
      mime: 'audio/wav',
      text: 'First',
      remaining: [{ audio: 'next', mime: 'audio/wav', text: 'Next' }],
    }),
    async (clip, signal, playing) => {
      spoken.push(clip.audio)
      playing()
      playback.stop()
      expect(signal.aborted).toBe(true)
    },
  )
  expect(await playback.play(line(1))).toBe(false)
  expect(spoken).toEqual(['first'])
  expect(playback.state.get()).toBeNull()
})

test('older speech without clip text reports an actionable error and the next playback works', async () => {
  const client = new WireClient({ client: 'desktop' })
  const audio = { audio: 'aGVsbG8=', mime: 'audio/mp3', remaining: [] }
  let current = false
  const io = lineTransport(raw => {
    const frame = parseJson(raw)
    const result =
      field(frame, 'method') === 'hello'
        ? { protocol: 1, server_version: 'test', home: '/home', profile: 'default', pid: 1, epoch: 'test' }
        : current
          ? { ...audio, text: 'Reply' }
          : audio
    io.push(JSON.stringify({ jsonrpc: '2.0', id: field(frame, 'id'), result }) + '\n')
  })
  await client.attach(io.transport)
  const heard: string[] = []
  const playback = createPlayback(
    async (_profile, text) => client.call('voice.speak', { text }),
    async (clip, _signal, playing) => {
      playing()
      heard.push(clip.text)
    },
  )
  await expect(playback.play(line(0))).rejects.toThrow(/update.*restart.*gateway/i)
  expect(playback.state.get()).toBeNull()
  expect(heard).toEqual([])
  current = true
  expect(await playback.play(line(1))).toBe(true)
  expect(heard).toEqual(['Reply'])
})

test('each clip identifies only its clean audible text and late callbacks cannot bridge a gap', async () => {
  const gap = Promise.withResolvers<void>()
  const resume = Promise.withResolvers<void>()
  const first = Promise.withResolvers<() => void>()
  const playback = createPlayback(
    async () => ({
      audio: 'a',
      text: 'First.',
      mime: 'audio/wav',
      remaining: [{ audio: 'b', text: 'Next.', mime: 'audio/wav' }],
    }),
    async (clip, _signal, playing) => {
      if (clip.audio === 'a') first.resolve(playing)
      else {
        gap.resolve()
        await resume.promise
      }
      playing()
    },
  )
  const heard: string[] = []
  playback.state.subscribe(() => {
    const current = playback.state.get()
    if (current?.status === 'speaking') heard.push(current.text)
  })
  const finished = playback.play({ ...line(1), text: '<think>private</think> First. Next.' })
  await gap.promise
  const late = await first.promise
  late()
  const waiting = playback.state.get()?.status
  resume.resolve()
  expect(await finished).toBe(true)
  expect(heard).toEqual(['First.', 'Next.'])
  expect(waiting).toBe('preparing')
})

test('echo attribution uses audible clips near onset, including a longer window for interruption', () => {
  const speech = recentSpeech('agent')
  const reply = { ...line(1), source: 'conversation' } as const
  const spoken = { ...reply, status: 'speaking', text: 'First.' } as const
  speech.observe({ ...reply, status: 'preparing' }, 0)
  expect(speech.echoAt(10000, true)).toBeNull()
  speech.observe(spoken, 11000)
  expect(speech.startedAt()).toBe(11000)
  speech.observe({ ...reply, status: 'preparing' }, 12000)
  expect(speech.startedAt()).toBeNull()
  speech.observe({ ...spoken, text: 'Second.' }, 13000)
  expect(speech.echoAt(12800, false)).toBe('First.')
  expect(speech.echoAt(14000, false)).toBe('First. Second.')
  speech.observe(null, 14500)
  expect(speech.echoAt(15000, false)).toBe('First. Second.')
  expect(speech.echoAt(15001, false)).toBe('Second.')
  expect(speech.echoAt(17000, true)).toBe('First. Second.')
  expect(speech.echoAt(17001, true)).toBe('Second.')
  expect(speech.echoAt(19501, true)).toBeNull()
  speech.observe({ ...spoken, profile: 'other' }, 20000)
  speech.observe({ ...spoken, source: 'manual' }, 20100)
  expect(speech.startedAt()).toBeNull()
  expect(speech.echoAt(20200, true)).toBeNull()
})
