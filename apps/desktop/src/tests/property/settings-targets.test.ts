import { expect, test } from 'bun:test'
import { parsePlace } from '../../settings/tabs'
import { tabDef } from '../../settings/catalog'
import { SETTING_FIELDS, settingField } from '../../settings/targets'

test('only the owning settings page accepts a known setting id', () => {
  expect(new Set(SETTING_FIELDS.map(field => field.id)).size).toBe(SETTING_FIELDS.length)
  for (const { id, view, page } of SETTING_FIELDS) {
    const setting = settingField(id)?.id
    if (setting !== id) throw new Error(`Unrecognized field ${id}`)
    expect(tabDef(view).subpages.map(subpage => subpage.id)).toContain(page)
    expect(parsePlace({ tab: view, page: 'unknown', setting })).toEqual({ view, page, setting })
    if (view === 'config:appearance' && id !== 'appearance.pet')
      expect(parsePlace({ tab: 'config:appearance', page: 'pet', setting })).toEqual({
        view: 'config:appearance',
        page: 'general',
        setting,
      })
    expect(parsePlace({ tab: 'config:memory', setting })).toEqual({ view: 'config:memory', page: null })
  }
  expect(parsePlace({ tab: 'appearance', setting: 'appearance.tours' }).setting).toBe('appearance.tips')
  for (const unknown of ['constructor', '__proto__', 'toString', 'appearance.invalid']) {
    expect(parsePlace({ tab: unknown })).toEqual({ view: 'home', page: null })
    expect(parsePlace({ tab: 'config:appearance', page: 'theme', setting: unknown })).toEqual({
      view: 'config:appearance',
      page: 'theme',
    })
  }
})
