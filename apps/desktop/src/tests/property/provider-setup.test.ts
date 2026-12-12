import { expect, test } from 'bun:test'
import { field, lineTransport, parseJson, WireClient } from '@hermes/wire'
import { saveKey } from '../../onboarding/save'

const key = 'synthetic'
const base = 'https://example.test/service'
const draft = { value: base, endpointKey: key, model: '' }
const setup = async (resolved = base + '/v1') => {
  const client = new WireClient({ client: 'desktop' })
  const calls: string[] = []
  let current = true
  let change = false
  let revision = 'before'
  let retire = false
  const snapshot = () => ({ values: {}, explicit: [], auxiliary_pins: {}, revision })
  const io = lineTransport(raw => {
    const frame = parseJson(raw)
    const id = field(frame, 'id')
    const method = field(frame, 'method')
    const reply = (result: unknown) => io.push(JSON.stringify({ id, result, jsonrpc: '2.0' }) + '\n')
    if (method === 'hello')
      return reply({
        protocol: 1,
        server_version: 'test',
        home: '/home',
        profile: 'work',
        pid: 1,
        epoch: 'epoch',
      })
    calls.push(String(method))
    switch (method) {
      case 'config.get':
        return reply(snapshot())
      case 'endpoints.probe':
        if (retire) current = false
        if (change) revision = 'edited'
        return reply({ base_url: resolved, models: ['selected'] })
      case 'secrets.set':
        if (retire) current = false
        return reply({ name: 'OPENAI_API_KEY', present: true, hint: 'etic' })
      case 'config.set': {
        const expected = field(field(frame, 'params'), 'revision')
        if (expected && expected !== revision)
          return io.push(
            JSON.stringify({
              jsonrpc: '2.0',
              id,
              error: { code: -32602, message: 'concurrent edit', data: { kind: 'conflict' } },
            }) + '\n',
          )
        return reply(snapshot())
      }
      default:
        throw new Error(String(method))
    }
  })
  await client.attach(io.transport)
  return {
    calls,
    save: () => saveKey(client, 'local', draft, () => current),
    named: () => saveKey(client, 'openai', { value: key, model: 'chosen', endpointKey: '' }, () => current),
    retire: () => {
      retire = true
    },
    edit: () => {
      change = true
    },
  }
}

test('a discovery reply cannot replace config edited during discovery', async () => {
  const form = await setup()
  form.edit()
  await expect(form.save()).rejects.toThrow('concurrent edit')
  expect(form.calls).toEqual(['config.get', 'endpoints.probe', 'config.set'])
})

test('a discovery reply cannot route the typed key to a different endpoint', async () => {
  for (const reply of [
    'https://other.test/service',
    base + '/other',
    base + '?auth=demo',
    'https://account@example.test/service',
  ]) {
    const form = await setup(reply)
    await expect(form.save()).rejects.toThrow('does not match')
    expect(form.calls).not.toContain('config.set')
  }
})

test('a form retired during setup must not finish saving its settings', async () => {
  const form = await setup()
  form.retire()
  await expect(form.save()).rejects.toThrow('connection changed')
  expect(form.calls).toEqual(['config.get', 'endpoints.probe'])
  const other = await setup()
  other.retire()
  await expect(other.named()).rejects.toThrow('connection changed')
  expect(other.calls).toEqual(['config.get', 'secrets.set'])
})
