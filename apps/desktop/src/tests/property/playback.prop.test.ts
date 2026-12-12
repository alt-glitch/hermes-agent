/** A stop during synthesis must silence even a late reply (main's cea0e00459). */
import { expect, test } from 'bun:test'
import fc from 'fast-check'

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
