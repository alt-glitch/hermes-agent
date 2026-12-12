import { expect, test } from 'bun:test'

import { MUTED_KEY } from '../../notify/preferences'
import { completionSound, SOUND_KEY, soundId, sounds } from '../../notify/sounds'

test('saved completion variants include None and remain selectable while automatic cues are muted', () => {
  expect(sounds.length).toBe(15)
  expect(sounds[0]).toEqual({ value: '0', label: 'None' })
  for (const [id, { value }] of sounds.entries()) {
    expect(soundId(value)).toBe(id)
    expect(completionSound({ [SOUND_KEY]: value })).toBe(id)
    expect(completionSound({ [SOUND_KEY]: value, [MUTED_KEY]: 'true' })).toBe(0)
  }
})

test('missing and malformed cue values use Two-note comfort', () => {
  for (const raw of [undefined, '', '  ', 'nope', '-1', '1.8', '15', 'Infinity', 'two-note']) {
    expect(sounds[soundId(raw)]?.label).toBe('Two-note comfort')
  }
})
