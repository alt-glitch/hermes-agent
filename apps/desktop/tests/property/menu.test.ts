import { expect, test } from 'bun:test'
import type { AppCommand, WindowKind } from '@hermes/desktop-ipc'
import { menuTarget, menuTemplate } from '../../main/menu.ts'
import { KINDS } from '../../main/windows/kinds.ts'

test('commands go to a capable window, and close never falls through an auxiliary window to a chat', () => {
  for (const kind of Object.keys(KINDS) as WindowKind[]) {
    const chat = kind === 'main' || kind === 'session' || kind === 'instance'
    expect(menuTarget('open-folder', kind)).toBe(chat ? 'page' : 'main')
    expect(menuTarget('open-updates', kind)).toBe(chat ? 'page' : 'main')
    expect(menuTarget('close-tab', kind)).toBe(KINDS[kind].closeChord)
    expect(menuTarget('reload', kind)).toBe(chat || kind === 'browser' ? 'page' : null)
  }
  expect(menuTarget('open-updates', undefined)).toBe('main')
  expect(menuTarget('open-folder', undefined)).toBe('main')
  expect(menuTarget('close-tab', undefined)).toBeNull()
  expect(menuTarget('reload', undefined)).toBeNull()
})

const unused = () => {
  throw new Error('wrong action')
}

test('native close and reload are clickable but do not claim the focused terminal or browser chord', () => {
  const sent: AppCommand[] = []
  const menu = menuTemplate({
    appName: 'Hermes',
    about: unused,
    newWindow: unused,
    command: command => sent.push(command),
    toggleDevTools: unused,
    zoom: unused,
  })
  for (const section of menu) {
    if (!Array.isArray(section.submenu)) continue
    for (const item of section.submenu) {
      if (item.label !== 'Close' && item.label !== 'Reload') continue
      expect(item.accelerator).toBeUndefined()
      Reflect.apply(item.click ?? unused, undefined, [])
    }
  }
  expect(sent).toEqual(['close-tab', 'reload'])
})
