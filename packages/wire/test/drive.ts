// Drives a real server through the package's own client, as a desktop renderer would. Usage:
//   bun --no-install packages/wire/test/drive.ts <ws_url> <token>
// Prints one JSON object: what the client delivered, so a Python test can check it.
import { dialWebSocket, newRequestId, newSessionId, WireClient, type Event, type EventFrame } from '../src/index'

const [url, token] = process.argv.slice(2) as [string, string]
const errors: string[] = []
const client = new WireClient({ client: 'wire-test', onError: (error) => errors.push(error.message) })
const hello = await client.attach(await dialWebSocket(url, token))
const session = newSessionId()
const frames: { seq: number; kind: string }[] = []
let finished: () => void = () => {}
const done = new Promise<void>((resolve) => (finished = resolve))
let dropped = false

await client.follow(session, (event: Event, frame: EventFrame) => {
  frames.push({ seq: frame.seq, kind: event.kind })
  if (event.kind === 'turn.started' && !dropped) {
    dropped = true
    // Drop the connection mid-turn and come back on a new one: the client re-follows from its cursor.
    client.detach('test drop')
    void dialWebSocket(url, token).then((transport) => client.attach(transport))
  }
  if (event.kind === 'turn.finished') finished()
})
const request = newRequestId()
const receipt = await client.call('turn.send', { session, request, text: 'Run echo.', create: { source: 'desktop' } })
await done
const again = await client.call('turn.send', { session, request, text: 'Run echo.' })
const page = await client.call('sessions.messages', { session })
const listed = await client.call('sessions.list')
console.log(JSON.stringify({ hello: hello.protocol, receipt, again, frames, errors, messages: page.messages.map((m) => m.role),
  user: page.messages[0]?.id === request, listed: listed.sessions.map((s) => s.id), session }))
client.detach()
