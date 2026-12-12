import { execFile } from 'node:child_process'
import { realpathSync } from 'node:fs'
import { promisify } from 'node:util'
import { dialWebSocket, isJsonObject, parseJson, type WireClient } from '@hermes/wire'
import type { Launch } from './launch'

const exec = promisify(execFile)

// A single-use ticket each time. The existing WireClient re-follows from its replay cursor.
export async function attach(client: WireClient, spec: Launch, signal: AbortSignal) {
  const [file, ...args] = spec.hermes
  // The shared gateway must never inherit a pane's draft, launch flags or Tern sockets.
  // Only the viewer of a particular conversation may supply its pane variables.
  const env = { ...process.env }
  delete env['HERMES_TERN_LAUNCH']
  for (const key of Object.keys(env)) if (key.startsWith('TERN_')) delete env[key]
  const { stdout } = await exec(file, [...args, 'gateway', 'attach', '--json', '--start'], {
    timeout: 90_000,
    signal,
    env,
  })
  const grant = parseJson(stdout.trim())
  if (!isJsonObject(grant) || typeof grant['url'] !== 'string' || typeof grant['ticket'] !== 'string') {
    throw new Error('Hermes did not return a gateway ticket.')
  }
  const transport = await dialWebSocket(grant['url'], grant['ticket'])
  if (signal.aborted) {
    transport.close()
    return
  }
  // Verify the profile before any follow cursor can be replayed to a replacement server.
  const hello = await client.attach(transport, client.hello?.profile)
  if (realpathSync(hello.home) !== realpathSync(spec.home)) {
    client.detach()
    throw new Error('Gateway belongs to another Hermes profile.')
  }
}
