import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { GatewayHandshakes, editHeaders, extraHeaders, headerNames } from '../../main/connections/headers.ts'
import { findEntry, parseRegistry, Refusal, saveEntry } from '../../main/connections/registry.ts'
import { targetOf } from '../../main/connections/target.ts'

const url = 'https://lab.example/base'
const credential = { name: 'X-Lab-Access', value: 'only-for-lab' }
const gateway = { id: 'lab', kind: 'remote', url, label: 'Lab', token: 'lab-token' } as const

test('headers survive a label edit, stay bound to the original URL, and can be explicitly removed', () => {
  const original = saveEntry(parseRegistry(null), { ...gateway, headers: [credential] }).registry
  const edits = [{ name: credential.name, value: '' }]
  const same = saveEntry(original, { ...gateway, headers: edits, label: 'New name' }).registry
  const entry = findEntry(same, gateway.id)
  if (!entry) throw new Error('Expected saved gateway')
  expect(headerNames(entry.rest['headers'])).toEqual([credential.name])
  expect(targetOf(entry)).toMatchObject({ headers: { [credential.name]: credential.value } })
  for (const changed of [
    'https://other.example/base',
    'https://lab.example/Base',
    'http://lab.example/base',
  ]) {
    expect(() => saveEntry(same, { ...gateway, url: changed, headers: edits })).toThrow(Refusal)
    expect(JSON.stringify(saveEntry(same, { ...gateway, url: changed }))).not.toContain(credential.value)
  }
  expect(JSON.stringify(saveEntry(same, { ...gateway, headers: [] }))).not.toContain(credential.value)
})

test('managed and malformed headers cannot be saved or sent from legacy registry files', () => {
  fc.assert(
    fc.property(
      fc.constantFrom(
        'Authorization',
        'X-Hermes-Session-Token',
        'Cookie',
        'Host',
        'Sec-Websocket-Protocol',
        'Connection',
        'Proxy-Authorization',
        'Content-Length',
        'Content-Type',
        'x bad',
        'line\nbreak',
      ),
      fc.boolean(),
      (key, upper) => {
        const name = upper ? key.toUpperCase() : key.toLowerCase()
        expect(() => editHeaders({}, [{ name, value: 'one' }])).toThrow()
        expect(extraHeaders({ [name]: 'two' })).toEqual({})
      },
    ),
  )
  expect(() =>
    editHeaders({}, [credential, { ...credential, name: credential.name.toLowerCase() }]),
  ).toThrow()
  expect(() => editHeaders({}, [{ name: 'X-Lab', value: 'one\r\nX-Other: two' }])).toThrow()
  expect(extraHeaders({ 'X-Lab': { encoding: 'plain', value: 'invalid\nvalue' } })).toEqual({})
})

test('only the exact pending socket receives custom credentials, once, before a switch', () => {
  const permits = new GatewayHandshakes()
  const headers = { 'X-Lab': 'only-here' }
  const ws = 'wss://lab.example/base/api/ws?profile=work'
  const wire = { 'Sec-WebSocket-Protocol': 'hermes.wire.v1, hermes.token.proof' }
  permits.issue(ws, 'proof', headers)
  for (const other of [ws + '2', ws.replace('lab.', 'other.'), ws.replace('work', 'personal')])
    expect(permits.take(other, wire)).toBeUndefined()
  expect(permits.take(ws, {})).toBeUndefined()
  expect(permits.take(ws, { 'sec-websocket-protocol': 'hermes.wire.v1, hermes.token.other' })).toBeUndefined()
  expect(permits.take(ws, wire)).toEqual(headers)
  expect(permits.take(ws, wire)).toBeUndefined()
  permits.issue(ws, 'proof', headers)
  permits.clear()
  expect(permits.take(ws, wire)).toBeUndefined()
})
