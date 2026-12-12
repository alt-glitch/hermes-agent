import { expect, test } from 'bun:test'
import {
  appearanceFor,
  importAppearance,
  importSkin,
  installedSkins,
  profileSkin,
  removeSkin,
} from '../../profiles/appearance'

const colors = {
  background: '#ffffff',
  foreground: '#000000',
  primary: '#001188',
  sidebarBackground: '#eeeeee',
  popover: '#ffffff',
}
const terminal = {
  black: '#010101',
  red: '#a01234',
  green: '#00ff00',
  yellow: '#ffff00',
  blue: '#0000ff',
  magenta: '#ff00ff',
  cyan: '#00ffff',
  white: '#ffffff',
}
const darkTerminal = { ...terminal, red: '#ff6543' }

test('Marketplace variants travel with their owner and do not replace another profile’s theme', () => {
  const prefs = { 'hermes-desktop-profile-themes-v1': JSON.stringify({ lab: 'github' }) }
  const theme = {
    id: 'paint.Sunset',
    label: 'Sunset',
    colors,
    darkColors: { ...colors, background: '#222222' },
    terminal,
    darkTerminal,
  }
  const changed = { ...prefs, ...importSkin(prefs, 'desk', theme) }
  expect(profileSkin(changed, 'lab')).toBe('github')
  expect(profileSkin(changed, 'desk')).toBe('vsc-sunset')
  expect(installedSkins(changed).get('paint.sunset')).toBe('vsc-sunset')
  const exported = appearanceFor(changed, 'desk', null, 'local')
  expect(exported.themes['vsc-sunset']).toMatchObject({ terminal, darkTerminal })
  const restored = importAppearance({}, 'new', exported, 'local')
  expect(profileSkin(restored, 'new')).toBe('vsc-sunset')
  expect(installedSkins(restored).get('paint.sunset')).toBe('vsc-sunset')
  expect(appearanceFor(changed, 'desk', null, 'remote').themes).toEqual({})
})

test('theme removal retires matching references and keeps other agents and built-ins intact', () => {
  const prefs = {
    'hermes-desktop-profile-themes-v1': JSON.stringify({
      lab: 'github',
      desk: 'vsc-sunset',
      work: 'vsc-sunset',
    }),
    'hermes-desktop-theme-v2': 'vsc-sunset',
    'hermes-desktop-user-themes-v1': JSON.stringify({
      'vsc-sunset': { label: 'Sunset', colors },
      other: { label: 'Cloud', colors },
    }),
  }
  const changes = removeSkin(prefs, 'vsc-sunset')
  const next = { ...prefs, ...changes }
  expect(profileSkin(next, 'desk')).toBe('portal')
  expect(profileSkin(next, 'work')).toBe('portal')
  expect(profileSkin(next, 'default')).toBe('portal')
  expect(profileSkin(next, 'lab')).toBe('github')
  expect(next['hermes-desktop-user-themes-v1']).toEqual(JSON.stringify({ other: { label: 'Cloud', colors } }))
  expect(removeSkin(next, 'github')).toEqual({})
})
