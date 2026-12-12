import { expect, test } from 'bun:test'
import { flatten, importFile } from '../../settings/config-file'

test('a profile export keeps dotted attribute names and provider model IDs as literal dictionary keys', () => {
  const attributes = { 'service.name': 'hermes', 'deployment.environment.name': 'test' }
  const models = { 'lab-4.1': { context_length: 1000 } }
  expect(
    flatten({
      monitoring: { gateway_health_export: { resource_attributes: attributes } },
      providers: { local: { models } },
      display: { skin: 'slate' },
    }),
  ).toEqual({
    'monitoring.gateway_health_export.resource_attributes': attributes,
    'providers.local.models': models,
    'display.skin': 'slate',
  })
})

const snapshot = { revision: 'first', values: { display: { skin: 'ares' } }, auxiliaryPins: {} }

test('config import rejects invalid roots, non-finite numbers, overlapping keys and failed reads without writing', async () => {
  let calls = 0
  const write = () => {
    calls++
    return Promise.resolve()
  }
  for (const input of [
    '[1]',
    'null',
    'false',
    '{',
    '{"display":{"size":1e999}}',
    '{"model.default":"a","model":{"default":"b"}}',
    '{"model":"a","model.default":"b"}',
    '{"__proto__":{}}',
  ]) {
    await expect(importFile(snapshot, () => Promise.resolve(input), write, 'Invalid')).rejects.toThrow()
  }
  await expect(
    importFile(snapshot, () => Promise.reject(new Error('Read failed')), write, 'Invalid'),
  ).rejects.toThrow('Read failed')
  expect(await importFile(snapshot, () => Promise.resolve(null), write, 'Invalid')).toBe(false)
  expect(calls).toBe(0)
})

test('an intervening config change fails against the viewed revision and is never overwritten by a retry', async () => {
  const selected = Promise.withResolvers<string | null>()
  const attempts: unknown[] = []
  let current = snapshot
  const task = importFile(
    current,
    () => selected.promise,
    (changes, revision) => {
      attempts.push({ changes, revision })
      return Promise.reject(new Error('Config changed'))
    },
    'Invalid',
  )
  current = { ...current, revision: 'next' }
  selected.resolve('{"display":{"skin":"ares","language":"fr"}}')
  await expect(task).rejects.toThrow('Config changed')
  expect(attempts).toEqual([{ changes: { 'display.language': 'fr' }, revision: 'first' }])
})
