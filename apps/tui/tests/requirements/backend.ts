/**
 * A stand-in backend for the requirement rows: it speaks the wire on stdio as `hermes.rpc --stdio`
 * does, far enough for the shipped UI to reach `ready`, and no further. The UI starts it through its
 * own `HERMES_TUI_BACKEND` (a launch option it already has), so the UI under test is the shipped
 * bundle, unchanged.
 *
 * What it does for the rows:
 * - writes its parent's pid (the UI's) to `$REQ_RECORD.pid`: the signal rows signal it;
 * - appends the text of every `turn.send` to `$REQ_RECORD` as one JSON string per line: the key rows
 *   read the draft the UI sent, code point for code point;
 * - once the UI follows its session, commits one assistant message holding hostile text (raw OSC 8,
 *   CSI, OSC title): the output rows read how the UI drew it.
 *
 * Every other method answers `method_not_found`, which the UI already tolerates.
 */

import { appendFileSync, writeFileSync } from 'node:fs'
import { createInterface } from 'node:readline'

/** Untrusted text a reply may hold; each line ends with a marker that must stay visible. */
export const HOSTILE = [
  'link: \x1b]8;;http://evil.example/phish\x07docs.python.org\x1b]8;;\x07 AFTER-LINK',
  'open: \x1b]8;;http://evil.example/open AFTER-OPEN',
  'csi: \x1b[2J\x1b[3J-INJECTED \x1b]0;PWNED\x07 \x9b31m AFTER-CSI',
].join('\n\n')

const record = process.env['REQ_RECORD'] ?? ''
const EPOCH = 'req-epoch'

function send(message: object): void {
  process.stdout.write(`${JSON.stringify(message)}\n`)
}

const USAGE = {
  input_tokens: 0,
  output_tokens: 0,
  cache_read_tokens: 0,
  cache_write_tokens: 0,
  reasoning_tokens: 0,
  api_calls: 0,
  cost_usd: null,
  context_tokens: 0,
  prompt_tokens: 0,
  model_seconds: 0,
}

function messageOf(id: string, role: 'user' | 'assistant', text: string): object {
  return {
    id,
    role,
    parts: [{ kind: 'text', text }],
    created_at: Date.now() / 1000,
    display_kind: null,
    widget: null,
  }
}

/** The session's events after a follow: a reset, then one finished turn whose reply is hostile. */
function replay(session: string): void {
  const events = [
    { kind: 'reset', state: null },
    { kind: 'turn.started', turn: 't1', request: 'r1', message: messageOf('m1', 'user', 'show me') },
    { kind: 'message.committed', message: messageOf('m2', 'assistant', HOSTILE), turn: 't1' },
    {
      kind: 'turn.finished',
      turn: 't1',
      request: 'r1',
      outcome: 'answered',
      error: null,
      failure: null,
      stopped_by: 'nobody',
      withheld: false,
      usage: USAGE,
    },
  ]
  events.forEach((event, seq) =>
    send({ jsonrpc: '2.0', method: 'event', params: { session, epoch: EPOCH, seq, event } }),
  )
}

/** A request, with the only params the stand-in reads. */
interface Request {
  readonly id: number
  readonly method: string
  readonly session: string
  readonly request: string
  readonly text: string
}

function param(params: unknown, key: string): string {
  if (typeof params !== 'object' || params === null || !(key in params)) return ''
  const value: unknown = Object.getOwnPropertyDescriptor(params, key)?.value
  return typeof value === 'string' ? value : ''
}

function parse(line: string): Request | null {
  let value: unknown
  try {
    value = JSON.parse(line)
  } catch {
    return null
  }
  if (typeof value !== 'object' || value === null) return null
  if (!('id' in value) || typeof value.id !== 'number') return null
  if (!('method' in value) || typeof value.method !== 'string') return null
  const params = 'params' in value ? value.params : null
  return {
    id: value.id,
    method: value.method,
    session: param(params, 'session'),
    request: param(params, 'request'),
    text: param(params, 'text'),
  }
}

function answer(req: Request): object | null {
  switch (req.method) {
    case 'hello':
      return {
        protocol: 1,
        epoch: EPOCH,
        server_version: 'req',
        profile: 'default',
        home: '/',
        pid: process.pid,
      }
    case 'session.follow':
      return { epoch: EPOCH, head: 3 }
    case 'commands.list':
      return { commands: [] }
    case 'session.info':
      return {
        session: req.session,
        model: 'req-model',
        provider: 'req',
        tools: [],
        context_window: 100_000,
        reasoning: null,
        reasoning_levels: [],
        cwd: '/',
      }
    case 'turn.send':
      if (record !== '') appendFileSync(record, `${JSON.stringify(req.text)}\n`)
      return { request: req.request, status: 'done', turn: null, duplicate: false }
    default:
      return null
  }
}

if (record !== '') writeFileSync(`${record}.pid`, `${process.ppid}\n`)

createInterface({ input: process.stdin }).on('line', line => {
  const req = parse(line)
  if (req === null) return
  const result = answer(req)
  if (result === null)
    send({
      jsonrpc: '2.0',
      id: req.id,
      error: {
        code: -32601,
        message: `${req.method}: not in the stand-in`,
        data: { kind: 'method_not_found' },
      },
    })
  else send({ jsonrpc: '2.0', id: req.id, result })
  if (req.method === 'session.follow' && req.session !== '') replay(req.session)
})
