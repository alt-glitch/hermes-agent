/**
 * Record what this repository's backend answers on an empty home for the reads the judge's fake
 * backend serves as-is (catalogues the scenario's seed does not describe): `judge/backdrop.json`.
 * main's judge backend serves main's recorded catalogues the same way
 * (scripts/contracts/desktop/main/backdrop.json).
 *
 *   bun apps/desktop/judge/record.ts   (from the repository root, with .venv built)
 */

import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { hostname, tmpdir } from 'node:os'
import { join } from 'node:path'

import { PROTOCOL } from '../../../packages/wire/src/contract'
import { RECORDED, recordKey } from './backdrop'

const ROOT = join(import.meta.dir, '../../..')
const OUT = join(import.meta.dir, 'backdrop.json')
/** The home path the fake reports (judge/fake-wire.ts `hello`), so recorded paths read the same. */
const SHOWN_HOME = '/home/user/.hermes'
/** The machine name main's stand-in reports (scripts/contracts/desktop/main/backend.ts). */
const SHOWN_HOST = 'hermes-host'

const home = mkdtempSync(join(tmpdir(), 'hermes-judge-record-'))
const env = { PATH: process.env['PATH'] ?? '', HOME: home, HERMES_HOME: home, LANG: 'C.UTF-8' }
const hermes = (args: readonly string[]) =>
  Bun.spawnSync([join(ROOT, '.venv/bin/hermes'), ...args], { cwd: ROOT, env, stderr: 'inherit' })

/** One WebSocket session against the desktop's backend (the profile's gateway, as the app dials it). */
const record = async (): Promise<Record<string, unknown>> => {
  const attach = hermes(['gateway', 'attach', '--start', '--json'])
  const line = attach.stdout.toString().trim().split('\n').at(-1) ?? ''
  const ready: unknown = JSON.parse(line)
  if (typeof ready !== 'object' || ready === null || !('url' in ready) || !('protocols' in ready))
    throw new Error('the backend did not report where it is')
  const socket = new WebSocket(String(ready.url), ready.protocols as string[])
  const calls = [['hello', { protocol: PROTOCOL, client: 'judge-record', version: '' }], ...RECORDED] as const
  const answers = new Map<number, unknown>()
  await new Promise<void>((resolve, reject) => {
    socket.addEventListener('open', () => {
      for (const [index, [method, params]] of calls.entries())
        socket.send(JSON.stringify({ jsonrpc: '2.0', id: index + 1, method, params }))
    })
    socket.addEventListener('error', () => reject(new Error('the backend closed the socket')))
    socket.addEventListener('message', event => {
      const frame: unknown = JSON.parse(String(event.data))
      if (typeof frame !== 'object' || frame === null || !('id' in frame) || typeof frame.id !== 'number')
        return
      if ('error' in frame)
        return reject(new Error(`${calls[frame.id - 1]?.[0]}: ${JSON.stringify(frame.error)}`))
      answers.set(frame.id, 'result' in frame ? frame.result : null)
      if (answers.size === calls.length) resolve()
    })
  })
  socket.close()
  return Object.fromEntries(
    RECORDED.map(([method, params], index) => [recordKey(method, params), answers.get(index + 2)]),
  )
}

try {
  const recorded = await record()
  writeFileSync(
    OUT,
    JSON.stringify(recorded, null, 2).replaceAll(home, SHOWN_HOME).replaceAll(hostname(), SHOWN_HOST) + '\n',
  )
  console.log(`wrote ${RECORDED.length} reads to ${OUT}`)
} finally {
  hermes(['gateway', 'stop'])
  rmSync(home, { recursive: true, force: true })
}
