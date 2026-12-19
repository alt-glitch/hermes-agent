/**
 * `voice.record_key` read as main's terminal UI reads it (ui-tui lib/platform.ts parseVoiceRecordKey; the classic
 * prompt's `binding`, test_cli_voice): modifier and key aliases, and every value that cannot work falling back to
 * Ctrl+B rather than disabling push-to-talk.
 */
import { expect, test } from 'bun:test'
import { DEFAULT_RECORD_KEY, pressed, recordKey } from '../../src/run/voice'

const key = (name: string, mods: { ctrl?: boolean; alt?: boolean; super?: boolean } = {}, text = '') => ({
  name,
  text,
  ctrl: mods.ctrl ?? false,
  alt: mods.alt ?? false,
  shift: false,
  super: mods.super ?? false,
})

test('modifier and key aliases name the same shortcut', () => {
  expect(recordKey('control + spc').label).toBe('Ctrl+Space')
  expect(recordKey('option+ret').label).toBe('Alt+Enter')
  expect(recordKey('opt+Return').label).toBe('Alt+Enter')
  expect(recordKey('ctrl+r').label).toBe('Ctrl+R')
  expect(recordKey('alt+5').label).toBe('Alt+5')
  expect(recordKey('ctrl+esc').label).toBe('Ctrl+Esc')
})

test('a value that cannot work is the default Ctrl+B, never no shortcut', () => {
  for (const bad of [
    'ctrl+c',
    'ctrl+d',
    'ctrl+l',
    'cmd+k', // main has no `cmd` alias: a Mac's Cmd is `super`
    'ctrl+alt+x',
    'b',
    'ctrl+spcae',
    'meta+b',
    '',
    1,
    true,
  ])
    expect(recordKey(bad)).toEqual(DEFAULT_RECORD_KEY)
})

test('the shortcut fires on its own chord only', () => {
  const altEnter = recordKey('option+ret')
  expect(pressed(key('return', { alt: true }), altEnter)).toBe(true)
  expect(pressed(key('enter', { alt: true }), altEnter)).toBe(true)
  expect(pressed(key('return'), altEnter)).toBe(false)
  const space = recordKey('ctrl+space')
  expect(pressed(key('space', { ctrl: true }, ' '), space)).toBe(true)
  expect(pressed(key('space', {}, ' '), space)).toBe(false)
  expect(pressed(key('b', { ctrl: true }), DEFAULT_RECORD_KEY)).toBe(true)
  expect(pressed(key('b', { alt: true }), DEFAULT_RECORD_KEY)).toBe(false)
})

test("a super key (main's super/win/windows) is Cmd on a Mac and Super elsewhere; the terminal's own chords stay its own", () => {
  expect(recordKey('super+k', false)).toEqual({
    ctrl: false,
    alt: false,
    super: true,
    name: 'k',
    label: 'Super+K',
  })
  expect(recordKey('win+space', true).label).toBe('Cmd+Space')
  expect(recordKey('windows+r', false).label).toBe('Super+R')
  for (const taken of ['super+c', 'super+z', 'super+enter', 'win+return']) {
    expect(recordKey(taken, false)).toEqual(DEFAULT_RECORD_KEY)
    expect(recordKey(taken, true)).toEqual(DEFAULT_RECORD_KEY)
  }
  for (const macOnly of ['super+d', 'super+l', 'super+v']) {
    expect(recordKey(macOnly, true)).toEqual(DEFAULT_RECORD_KEY)
    expect(recordKey(macOnly, false).super).toBe(true)
  }
  const superK = recordKey('super+k', false)
  expect(pressed(key('k', { super: true }), superK, false)).toBe(true)
  expect(pressed(key('k', { super: true, ctrl: true }), superK, false)).toBe(false)
  expect(pressed(key('k', { ctrl: true }), superK, false)).toBe(false)
  expect(pressed(key('k'), superK, false)).toBe(false)
})

test('the default Ctrl+B also answers Cmd+B on a Mac only, and never Ctrl+Cmd+B', () => {
  expect(pressed(key('b', { super: true }), DEFAULT_RECORD_KEY, true)).toBe(true)
  expect(pressed(key('b', { super: true }), DEFAULT_RECORD_KEY, false)).toBe(false)
  expect(pressed(key('b', { super: true, ctrl: true }), DEFAULT_RECORD_KEY, true)).toBe(false)
  expect(pressed(key('b', { super: true }), recordKey('ctrl+r', true), true)).toBe(false)
})
