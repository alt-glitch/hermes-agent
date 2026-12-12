import { expect, test } from 'bun:test'
import { WireClient, type JsonObject, type Transport } from '@hermes/wire'

const old = {
  code: -32602,
  message:
    "$.desktop[1]: expected one of ['preview.open', 'preview.close', 'preview.read', 'terminal.read', 'terminal.close', 'pane.reveal'], got 'tour'",
  data: { kind: 'invalid_params', path: '$.desktop[1]' },
}

const gateway = (firstError?: typeof old) => {
  let receive: (text: string) => void
  const sent: JsonObject[] = []
  const transport: Transport = {
    listen: onMessage => {
      receive = onMessage
    },
    close() {},
    send(text) {
      const message: JsonObject = JSON.parse(text)
      sent.push(message)
      if (message['method'] !== 'hello') return
      const result = {
        profile: 'work',
        home: '/test',
        pid: 1,
        protocol: 1,
        epoch: 'abc',
        server_version: 'dev',
      }
      receive(
        JSON.stringify({
          id: message['id'],
          jsonrpc: '2.0',
          ...(sent.length === 1 && firstError ? { error: firstError } : { result }),
        }),
      )
    },
  }
  const request = (method: string) =>
    receive(
      JSON.stringify({ id: 'desktop:1', jsonrpc: '2.0', method, params: { session: 'chat-a', args: {} } }),
    )
  return { transport, request, sent }
}

const openClient = (seen: string[]) =>
  new WireClient({
    client: 'desktop',
    desktop: {
      methods: ['terminal.read', 'tour', 'tip.show'],
      async handle(_session, method) {
        seen.push(method)
        return { success: true }
      },
    },
  })

test('a connected pre-tour gateway keeps existing desktop requests, then renegotiates after upgrade', async () => {
  const seen: string[] = []
  const client = openClient(seen)
  const previous = gateway(old)
  await client.attach(previous.transport, 'work')
  expect(previous.sent.map(item => item['params'])).toEqual([
    { desktop: ['terminal.read', 'tour', 'tip.show'], protocol: 1, client: 'desktop', version: '' },
    { desktop: ['terminal.read'], protocol: 1, client: 'desktop', version: '' },
  ])
  previous.request('tip.show')
  previous.request('terminal.read')
  expect(seen).toEqual(['terminal.read'])
  const current = gateway()
  await client.attach(current.transport, 'work')
  expect(current.sent[0]?.['params']).toHaveProperty('desktop', ['terminal.read', 'tour', 'tip.show'])
  current.request('tour')
  expect(seen).toEqual(['terminal.read', 'tour'])
})

test('no retries for unrelated errors, bad parameter paths, or a replaced transport', async () => {
  for (const refusal of [
    { ...old, code: -32001 },
    { ...old, data: { ...old.data, kind: 'internal' } },
    { ...old, data: { ...old.data, path: '$.desktop[0]' } },
    { ...old, message: 'Something else failed.' },
    { ...old, message: old.message.replace("got 'tour'", "got 'other'") },
  ]) {
    const conn = gateway(refusal)
    await expect(openClient([]).attach(conn.transport)).rejects.toThrow()
    expect(conn.sent).toHaveLength(1)
  }
  const client = openClient([])
  const stale = gateway(old)
  const replacement = gateway()
  const attach = client.attach(stale.transport)
  await client.attach(replacement.transport)
  await expect(attach).rejects.toThrow()
  expect(replacement.sent).toHaveLength(1)
  const wrong = gateway(old)
  await expect(client.attach(wrong.transport, 'default')).rejects.toThrow('Expected profile default')
})
