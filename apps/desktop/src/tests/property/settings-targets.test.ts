import { expect, test } from 'bun:test'
import { parsePlace } from '../../settings/tabs'
import { APPEARANCE_FIELDS, appearanceField } from '../../settings/targets'

test('only the owning Appearance page accepts a known setting id', () => {
  for (const id of Object.keys(APPEARANCE_FIELDS)) {
    const setting = appearanceField(id)
    if (setting !== id) throw new Error(`Unrecognized field ${id}`)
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
