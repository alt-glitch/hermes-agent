/**
 * The line fallback: no tty, a pipe, CI or `TERM=dumb`. Each input line is a message; the reply is
 * printed as plain lines as it streams, tool calls as one line each. It never writes an escape
 * sequence, never moves the cursor, never draws a frame; untrusted text is sanitized like the UI's.
 */

import { createInterface } from 'node:readline'
import { newRequestId, type AttachmentId, type Event, type SessionId } from '@hermes/wire'
import { newLocalSessionId } from '../run/answers'
import { resolveResume } from '../wire/session-stream'
import type { Launch } from '../launch'
import { sanitize } from '../text/sanitize'
import { toolPreview } from '../transcript/layout'
import type { Backend, Connection } from '../wire/backend'

export interface LineIo {
  readonly input: NodeJS.ReadableStream
  readonly write: (text: string) => void
  readonly interactive: boolean
}

/** Print one session's events as lines; resolves when the turn in flight ends. */
export class LinePrinter {
  private open = false
  private readonly done: (() => void)[] = []
  constructor(private readonly write: (text: string) => void) {}

  event(e: Event): void {
    switch (e.kind) {
      case 'text.delta':
        this.write(sanitize(e.text))
        this.open = !e.text.endsWith('\n')
        return
      case 'tool.started':
        this.line(
          `· ${e.name} ${sanitize(toolPreview(e.arguments)).replace(/\s+/g, ' ').slice(0, 160)}`.trimEnd(),
        )
        return
      case 'tool.finished':
        if (e.is_error) this.line('  ✗ failed')
        return
      case 'prompt.opened':
        this.line(
          `? ${e.prompt.kind === 'approval' ? `${e.prompt.title}: ${e.prompt.detail}` : e.prompt.kind === 'clarify' ? (e.prompt.questions[0]?.question ?? '') : e.prompt.description}`,
        )
        this.line('  (cannot be answered without a terminal; the turn will be stopped)')
        return
      case 'notice':
        this.line(`! ${sanitize(e.text)}`)
        return
      case 'turn.finished':
        if (e.error !== null) this.line(`error: ${sanitize(e.error)}`)
        if (this.open) this.write('\n')
        this.open = false
        for (const d of this.done.splice(0)) d()
        return
      case 'config.changed':
      case 'bot_relay.outbox.pending':
      case 'history.rewound':
      case 'message.committed':
      case 'message.started':
      case 'plugin.event':
      case 'prompt.closed':
      case 'prompt.progress':
      case 'queue.changed':
      case 'reasoning.delta':
      case 'reset':
      case 'session.updated':
      case 'sessions.changed':
      case 'delegation.changed':
      case 'process.changed':
      case 'process.output':
      case 'program.changed':
      case 'tool.progress':
      case 'turn.phase':
      case 'turn.started':
      case 'turn.stopping':
        return
      default: {
        const _exhaustive: never = e
        return _exhaustive
      }
    }
  }

  private line(text: string): void {
    if (this.open) this.write('\n')
    this.write(`${text}\n`)
    this.open = false
  }

  finished(): Promise<void> {
    return new Promise(resolve => this.done.push(resolve))
  }
}

async function open(launch: Launch, backend: Backend): Promise<SessionId> {
  const target = launch.resume
  if (target === null) return newLocalSessionId() // a chat at this terminal, filed as main's local chat
  const session = await resolveResume(backend.client, target)
  return (await backend.client.call('sessions.get', { session })).id
}

export async function runLines(
  launch: Launch,
  backend: Backend,
  watch: (listener: (c: Connection) => void) => void,
  io?: LineIo,
): Promise<number> {
  const out: LineIo = io ?? {
    input: process.stdin,
    write: text => void process.stdout.write(text),
    interactive: process.stdin.isTTY,
  }
  const ready = new Promise<Connection>(resolve => {
    watch(c => {
      if (c.s !== 'starting') resolve(c)
    })
  })
  backend.start()
  const c = await ready
  if (c.s !== 'ready') {
    process.stderr.write(`hermes: the backend did not start (${c.s === 'failed' ? c.reason : c.s})\n`)
    return 1
  }
  let session: SessionId
  try {
    session = await open(launch, backend)
  } catch (error) {
    process.stderr.write(`hermes: ${sanitize(error instanceof Error ? error.message : String(error))}\n`)
    backend.stop()
    return 1
  }
  const printer = new LinePrinter(out.write)
  const unfollow = await backend.client.follow(session, e => printer.event(e))
  const rl = createInterface({ input: out.input, terminal: false })
  let code = 0
  const send = async (text: string, attachments: readonly AttachmentId[] = []): Promise<void> => {
    const done = printer.finished()
    try {
      await backend.client.call('turn.send', {
        session,
        request: newRequestId(),
        text,
        mode: 'queue',
        create: { source: 'cli', cwd: launch.cwd, ...launch.creation },
        ...(attachments.length ? { attachments } : {}),
      })
      await done
    } catch (error) {
      process.stderr.write(`hermes: ${sanitize(error instanceof Error ? error.message : String(error))}\n`)
      code = 1
    }
  }
  if (launch.seed !== null) {
    const added = launch.seed.images.map(path => backend.client.call('attachments.add_path', { path }))
    const files = (await Promise.all(added)).map(file => file.id)
    await send(launch.seed.text, files)
  }
  if (out.interactive) out.write('> ')
  for await (const line of rl) {
    if (line.trim() === '') continue
    if (line.trim() === '/quit' || line.trim() === '/exit') break
    await send(line)
    if (out.interactive) out.write('> ')
  }
  unfollow()
  backend.stop()
  return code
}
