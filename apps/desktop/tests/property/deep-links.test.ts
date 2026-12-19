import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { DeepLinks, isLaunchLink, parseDeepLink } from '../../main/deep-links.ts'

test('malformed OS links do not break a queued launch or a subsequent valid delivery', () => {
  const names: string[] = []
  const links = new DeepLinks(link => names.push(link.name))
  expect(links.receive('hermes://open/settings')).toBe(true)
  for (const invalid of [
    'hermes://open/%E2%80',
    'hermes://open/%',
    'hermes://bad@open/settings',
    'hermes://open:1234/settings',
    'hermes://plugin/install?catalog=a&catalog=b',
    'https://open/settings',
  ])
    expect(links.receive(invalid)).toBe(false)
  expect(names).toEqual([])
  links.ready()
  links.ready()
  expect(names).toEqual(['settings'])
  links.receive('hermes://open/sessions%2F123')
  expect(names).toEqual(['settings', 'sessions/123'])
  expect(parseDeepLink('hermes://plugin/install?catalog=hermes-tern')).toEqual({
    kind: 'plugin',
    name: 'install',
    params: { catalog: 'hermes-tern' },
  })
})

test('hermes://launch only brings the app up: never queued or delivered, whatever follows it (cb99aaa173, 81b193e757)', () => {
  fc.assert(
    fc.property(fc.string({ maxLength: 40 }), fc.boolean(), (tail, readyFirst) => {
      const delivered: string[] = []
      let launched = 0
      const links = new DeepLinks(
        link => delivered.push(link.kind),
        () => (launched += 1),
      )
      if (readyFirst) links.ready()
      for (const raw of [
        `hermes://launch/${tail}`,
        `hermes://launch?${tail}`,
        'hermes://launch/%',
        'HERMES://launch',
      ])
        expect(links.receive(raw)).toBe(true)
      links.ready()
      expect(delivered).toEqual([])
      expect(launched).toBe(4)
      // Every other link is unchanged.
      expect(links.receive('hermes://open/settings')).toBe(true)
      expect(delivered).toEqual(['open'])
      expect(isLaunchLink('hermes://launcher/x')).toBe(false)
      expect(isLaunchLink('https://launch/')).toBe(false)
    }),
  )
})
