/**
 * The commands this terminal draws itself, as one table: what each is called, what the palette says about it,
 * and what it does through the app's narrow `ClientHost`. Every other slash line goes to `commands.run`, so the
 * registry decides what it means (`/q` is `/queue`, `/compact` is `/compress`, as on `main`).
 */

import type { Command } from '@hermes/wire'

export interface ClientHost {
  quit(code: number): void
  openWork(tab: 'processes' | 'agents'): void
  openSessions(): Promise<void>
  /** `/resume TARGET`: an id, a title or `latest`. */
  resume(target: string): Promise<void>
  openModels(args: string): Promise<void>
  /** A new conversation on this screen. */
  fresh(): Promise<void>
  /** The n-th newest reply as text, or null. */
  reply(n: number): string | null
  copy(text: string): boolean
  cycleDetails(level?: 'some' | 'all' | 'none'): void
  attach(path: string): Promise<void>
  /** The backend's last lines on stderr. */
  logs(): readonly string[]
  toggleDensity(): void
  find(text: string): void
  note(level: 'info' | 'warning' | 'error', text: string): void
  /** The user's home directory (a leading `~/` in a path means it). */
  userHome(): string
}

interface ClientCommand {
  readonly description: string
  readonly args: string
  readonly aliases: readonly string[]
  readonly run: (host: ClientHost, args: string) => void | Promise<void>
}

const command = (
  description: string,
  run: ClientCommand['run'],
  args = '',
  aliases: readonly string[] = [],
): ClientCommand => ({ description, run, args, aliases })

const DETAILS = ['some', 'all', 'none'] as const

export const CLIENT: Readonly<Record<string, ClientCommand>> = {
  quit: command('Exit Hermes', host => host.quit(0), '', ['exit']),
  new: command('Start a new conversation', host => host.fresh()),
  clear: command('Clear the screen and start a new conversation', host => host.fresh()),
  ps: command('Background processes and delegated agents', host => host.openWork('processes')),
  agents: command('Delegated agents, every level', host => host.openWork('agents')),
  sessions: command('Browse and search conversations', host => host.openSessions()),
  resume: command(
    'Resume a conversation (no name: the switcher)',
    (host, target) => (target ? host.resume(target) : host.openSessions()),
    '[name]',
  ),
  model: command('Switch model', (host, args) => host.openModels(args), '[name] [--session|--global]'),
  find: command('Find messages in this conversation', (host, text) => host.find(text), '[text]'),
  copy: command(
    'Copy the last reply (or the n-th newest) to the clipboard',
    (host, args) => {
      const n = Number(args.split(/\s+/)[0] || '1')
      const text = host.reply(Number.isInteger(n) && n > 0 ? n : 1)
      const ok = text !== null && host.copy(text)
      host.note(ok ? 'info' : 'warning', ok ? `copied ${text.length} characters` : 'nothing to copy')
    },
    '[n]',
  ),
  details: command(
    'Tool results folded, in full or hidden',
    (host, args) => {
      const level = DETAILS.find(d => d === args.split(/\s+/)[0])
      host.cycleDetails(level)
    },
    '[some|all|none]',
  ),
  image: command(
    'Attach an image file to the next message',
    async (host, path) => {
      if (path === '') return host.note('info', 'usage: /image PATH (or paste or drop an image file)')
      await host.attach(path.replace(/^~(?=\/)/, host.userHome()))
    },
    'PATH',
  ),
  logs: command("What Hermes's backend last said", host => {
    const lines = host.logs()
    host.note('info', lines.length === 0 ? 'the backend has said nothing' : lines.slice(-12).join('\n'))
  }),
  density: command('Toggle compact display', host => host.toggleDensity()),
}

const NAMES = new Map<string, string>()
for (const [name, c] of Object.entries(CLIENT)) for (const word of [name, ...c.aliases]) NAMES.set(word, name)

/** How to run *line* here when it names a client command; null when it belongs to `commands.run`. */
export function clientCommand(host: ClientHost, line: string): (() => void | Promise<void>) | null {
  const typed = line.trim()
  const [word = ''] = typed.slice(1).split(/\s+/)
  const name = NAMES.get(word)
  const found = name === undefined ? undefined : CLIENT[name]
  const args = typed.slice(1 + word.length).trim()
  return found === undefined ? null : () => found.run(host, args)
}

/** The palette: the server's commands, then this terminal's own that the server does not list. */
export function palette(server: readonly Command[]): Command[] {
  const known = new Set(server.flatMap(c => [c.name, ...c.aliases]))
  const own = Object.entries(CLIENT)
    .filter(([name]) => !known.has(name))
    .map(([name, c]) => ({
      name,
      description: c.description,
      aliases: [...c.aliases],
      args: c.args,
      category: 'Terminal',
      runs: 'client' as const,
      shared: false,
    }))
  return [...server, ...own]
}
