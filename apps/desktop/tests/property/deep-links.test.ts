import { expect, test } from 'bun:test'
import { DeepLinks, parseDeepLink } from '../../main/deep-links.ts'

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
