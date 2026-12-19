/**
 * What the palette and completion offer: the server's commands, then this terminal's own that the server does not
 * list. A retired name (main's `/density`, `/details`) and a command main's Ink TUI has that this version leaves
 * out (`/connectors`, `/replay`, `/replay-diff`, `/widgets-reload`) answer when typed but are never offered, as
 * main never offers a retired name (ui-tui slashOffer.ts isRetiredSlashCommand).
 */

import { expect, test } from 'bun:test'
import type { Command } from '@hermes/wire'
import { clientCommand, type ClientHost, palette } from '../../src/run/commands'

const server = (name: string): Command => ({
  name,
  description: `the server's ${name}`,
  aliases: [],
  args: '',
  category: 'Session',
  runs: 'server',
  shared: true,
})

test('typed-only names are never offered; the terminal adds its own after the server, without doubles', () => {
  const offered = palette([server('help'), server('statusbar')])
  const names = offered.map(c => c.name)
  for (const hidden of ['connectors', 'replay', 'replay-diff', 'widgets-reload', 'density', 'details'])
    expect(names).not.toContain(hidden)
  for (const own of ['terminal-setup', 'agents', 'mouse']) expect(names).toContain(own)
  expect(names.slice(0, 2)).toEqual(['help', 'statusbar'])
  expect(names.filter(n => n === 'statusbar')).toHaveLength(1) // the server's row, not a second one
  expect(offered.find(c => c.name === 'terminal-setup')?.args).toBe('[auto|vscode|cursor|windsurf]')
})

test('a not-built name yields to a server command of that name (a skill called `replay`); a retired one does not', () => {
  const host = {} as ClientHost // only looked up here, never run
  expect(clientCommand(host, '/replay list', [])).not.toBeNull()
  expect(clientCommand(host, '/replay list', [server('replay')])).toBeNull()
  expect(clientCommand(host, '/connectors', [server('connectors')])).toBeNull()
  expect(clientCommand(host, '/density on', [server('density')])).not.toBeNull()
  expect(clientCommand(host, '/terminal-setup', [server('help')])).not.toBeNull()
})
