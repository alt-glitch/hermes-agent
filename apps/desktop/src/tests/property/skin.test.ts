import { expect, test } from 'bun:test'
import { commandOf, desktopCommands } from '../../composer/slash'
import { skinRows } from '../../composer/skin'
import { findTrigger } from '../../composer/trigger'
import { profileSkin, resolveSkin, skinChanges, skinChoices } from '../../profiles/appearance'
import { paletteFor, userSkin } from '../../profiles/skins'

const choices = { 'hermes-desktop-profile-themes-v1': JSON.stringify({ desk: 'solarized', lab: 'github' }) }

test('the desktop skin command is local before the terminal catalog loads and completes its own palette names', () => {
  const commands = desktopCommands([])
  const skin = commandOf(commands, '/skin midnight')
  expect(skin?.runs).toBe('client')
  if (!skin) throw new Error('missing local command')
  expect(commandOf(desktopCommands([skin]), '/skin nonexistent')).toEqual(skin)
  expect(desktopCommands([skin]).filter(item => item.name === 'skin')).toHaveLength(1)
  expect(findTrigger({ segments: [{ kind: 'text', text: '/skin mo' }] }, 8)).toMatchObject({
    kind: 'slash',
    query: 'skin mo',
  })
  expect(skinRows(choices, 'desk', 'm', skin).map(row => row.name)).toEqual(['skin midnight', 'skin mono'])
  expect(skinRows(choices, 'desk', 'SOL', skin)[0]?.description).toContain('(current)')
})

test('a named skin updates the fallback without changing other named picks', () => {
  const next = skinChanges(choices, 'desk', 'noir')
  expect(profileSkin(next, 'lab')).toBe('github')
  expect(profileSkin(next, 'desk')).toBe('noir')
  expect(profileSkin(next, 'new')).toBe('noir')
  expect(profileSkin(next, 'default')).toBe('noir')
  expect(resolveSkin({}, 'portal')).toBeUndefined()
  const solarized = resolveSkin({}, 'solarized')
  if (!solarized) throw new Error('missing solarized')
  expect(paletteFor(solarized, 'dark').palette[0]).toBe('#002b36')
  expect(paletteFor(solarized, 'light').palette[0]).toBe('#fdf6e3')
})

test('only theme color data is used from an archive, never style rules or remote resources', () => {
  const colors = { background: '#123', foreground: '#fff', primary: '#ffaacc' }
  const theme = {
    name: 'rose',
    label: 'Rose',
    colors,
    customCSS: 'body{}',
    typography: { fontUrl: 'https://invalid.example' },
  }
  const bad = { ...theme, colors: { ...colors, primary: 'url(https://invalid.example)' } }
  const imported = userSkin(theme)
  if (!imported) throw new Error('missing palette')
  expect(paletteFor(imported, 'dark').palette[0]).toBe('#112233')
  expect(JSON.stringify(imported)).not.toMatch(/invalid|body/)
  expect(userSkin(bad)).toBeUndefined()
  const prefs = { 'hermes-desktop-user-themes-v1': JSON.stringify({ rose: theme, portal: theme, bad }) }
  expect(skinChoices(prefs).filter(item => item.label === 'Rose')).toEqual([{ name: 'rose', label: 'Rose' }])
  expect(resolveSkin(prefs, 'portal')).toBeUndefined()
})

test('stored terminal palettes follow their painted variant and only supply known colors', () => {
  const colors = { background: '#fefefe', foreground: '#333', primary: '#008' }
  const terminal = {
    black: '#000',
    white: '#fff',
    red: '#f00',
    green: '#0f0',
    blue: '#00f',
    cyan: '#0ff',
    yellow: '#ff0',
    magenta: '#f0f',
    background: 'url(invalid)',
    cursor: 'url(invalid)',
    selectionBackground: '#1234',
  }
  const data = {
    label: 'Day',
    colors,
    darkColors: { ...colors, background: '#121212' },
    terminal,
    darkTerminal: { ...terminal, red: '#ff9900' },
  }
  const skin = userSkin(data)
  if (!skin) throw new Error('Missing skin')
  expect(paletteFor(skin, 'light').terminal?.red).toBe('#ff0000')
  expect(paletteFor(skin, 'dark').terminal?.red).toBe('#ff9900')
  expect(paletteFor(skin, 'dark').terminal?.selectionBackground).toBe('#1234')
  expect(JSON.stringify(skin)).not.toContain('url(')
  expect(userSkin({ ...data, terminal: { ...terminal, red: 'url(invalid)' } })?.terminal).toBeUndefined()
})
