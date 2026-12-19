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

test('an update panel asked for before the page listens opens once it does, and once per ask after', () => {
  // main _pendingOpenUpdates: a boot-time update notice answered before the window mounted its
  // listener was lost otherwise; a replaced main window must say ready again first.
  fc.assert(
    fc.property(fc.array(fc.constantFrom('ask', 'ready', 'reset'), { maxLength: 20 }), steps => {
      let opened = 0
      const links = new DeepLinks(
        () => undefined,
        () => undefined,
        () => (opened += 1),
      )
      let ready = false
      let held = false
      let expected = 0
      for (const step of steps) {
        if (step === 'ask') {
          links.openUpdates()
          if (ready) expected += 1
          else held = true
        } else if (step === 'ready') {
          links.ready()
          ready = true
          if (held) expected += 1
          held = false
        } else {
          links.reset()
          ready = false
        }
        expect(opened).toBe(expected)
      }
    }),
  )
})
