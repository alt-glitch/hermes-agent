/**
 * `/terminal-setup [auto|vscode|cursor|windsurf]`: main's IDE terminal keybindings (ui-tui lib/terminalSetup.ts),
 * written to the IDE's user `keybindings.json` so its integrated terminal sends what this terminal reads as
 * Shift/Ctrl/Cmd+Enter (a new line), Cmd+Z and Shift+Cmd+Z (undo, redo) and, on a Mac, Cmd+C over a selection
 * (copy): kitty CSI-u sequences (`run/key.ts` `super`). The file is JSON with comments; it is read as main reads
 * it (comments and trailing commas dropped), refused when it is not a list, refused when a binding of the person's
 * own would fire on the same key in an overlapping context, backed up before it changes and written as plain JSON.
 * Bindings main wrote before CSI-u (`\\\r\n`) are rewritten. It runs on the machine the IDE runs on: never over SSH.
 */

import { copyFile, mkdir, readFile, writeFile } from 'node:fs/promises'
import { join, posix, win32 } from 'node:path'
import { isJsonArray, readJson } from '@hermes/wire'
import type { StringKey, Strings } from '../strings'

export type Ide = 'cursor' | 'vscode' | 'windsurf'
export const IDES: readonly Ide[] = ['vscode', 'cursor', 'windsurf']

/** What the setup reads of the terminal it runs in. */
export interface Where {
  readonly env: Readonly<Record<string, string | undefined>>
  readonly platform: NodeJS.Platform
  readonly home: string
}

export interface Done {
  readonly ok: boolean
  readonly message: string
  /** The IDE's terminal must restart to pick the bindings up. */
  readonly restart: boolean
}

interface Binding {
  readonly key?: string
  readonly command?: string
  readonly when?: string
  readonly args?: { readonly text?: string }
}

const SEND = 'workbench.action.terminal.sendSequence'
const bind = (key: string, text: string, when = 'terminalFocus'): Binding => ({
  key,
  command: SEND,
  when,
  args: { text },
})

// Codepoint 13 (Enter) or 122 (z) with kitty's modifier: 1 + shift 1 + alt 2 + ctrl 4 + super 8.
const BASE: readonly Binding[] = [
  bind('shift+enter', '\x1b[13;2u'),
  bind('ctrl+enter', '\x1b[13;5u'),
  bind('cmd+enter', '\x1b[13;9u'),
  bind('cmd+z', '\x1b[122;9u'),
  bind('shift+cmd+z', '\x1b[122;10u'),
]
const MAC_COPY = bind('cmd+c', '\x1b[99;13u', 'terminalFocus && terminalTextSelected')
/** What main wrote for a modified Enter before CSI-u: a backslash and a line break, which submitted the line. */
const LEGACY = '\\\r\n'
const MIGRATE = new Map(BASE.slice(0, 3).map(b => [b.key, b] as const))

const targets = (platform: NodeJS.Platform): readonly Binding[] =>
  platform === 'darwin' ? [MAC_COPY, ...BASE] : BASE

const LABELS: Record<Ide, { readonly app: string; readonly label: string }> = {
  vscode: { app: 'Code', label: 'VS Code' },
  cursor: { app: 'Cursor', label: 'Cursor' },
  windsurf: { app: 'Windsurf', label: 'Windsurf' },
}

/** The IDE whose integrated terminal this is, by the variables it sets (main's detectVSCodeLikeTerminal). */
export function detectIde(env: Where['env']): Ide | null {
  const askpass = env['VSCODE_GIT_ASKPASS_MAIN']?.toLowerCase() ?? ''
  if (env['CURSOR_TRACE_ID'] || askpass.includes('cursor')) return 'cursor'
  if (askpass.includes('windsurf')) return 'windsurf'
  if (env['TERM_PROGRAM'] === 'vscode' || env['VSCODE_GIT_IPC_HANDLE']) return 'vscode'
  return null
}

export const overSsh = (env: Where['env']): boolean =>
  Boolean(env['SSH_CONNECTION'] || env['SSH_TTY'] || env['SSH_CLIENT'])

/** The IDE's user settings folder (main's getVSCodeStyleConfigDir); null on Windows without APPDATA. */
export function settingsDir(ide: Ide, where: Where): string | null {
  const app = LABELS[ide].app
  if (where.platform !== 'win32' && where.home === '') return null // never a folder relative to where this runs
  if (where.platform === 'darwin')
    return posix.join(where.home, 'Library', 'Application Support', app, 'User')
  if (where.platform === 'win32') {
    const appData = where.env['APPDATA']
    return appData ? win32.join(appData, app, 'User') : null
  }
  return posix.join(where.home, '.config', app, 'User')
}

/** JSON with comments to JSON (main's stripJsonComments): `//` and block comments outside strings go, and so does
 * a comma before `]` or `}`. */
export function stripJsonComments(content: string): string {
  let out = ''
  let i = 0
  while (i < content.length) {
    const ch = content[i]
    if (ch === '"') {
      let j = i + 1
      while (j < content.length && content[j] !== '"') j += content[j] === '\\' ? 2 : 1
      out += content.slice(i, j + 1)
      i = j + 1
    } else if (ch === '/' && content[i + 1] === '/') {
      const eol = content.indexOf('\n', i)
      i = eol === -1 ? content.length : eol
    } else if (ch === '/' && content[i + 1] === '*') {
      const end = content.indexOf('*/', i + 2)
      i = end === -1 ? content.length : end + 2
    } else {
      out += ch
      i += 1
    }
  }
  return out.replace(/,(\s*[}\]])/g, '$1')
}

const isBinding = (value: unknown): value is Binding => typeof value === 'object' && value !== null

const same = (a: Binding, b: Binding): boolean =>
  a.key === b.key && a.command === b.command && a.when === b.when && a.args?.text === b.args?.text

/** The context names a `when` clause needs set and needs unset (main's parseWhenRequirements). */
function needs(when: string): { readonly set: Set<string>; readonly unset: Set<string> } {
  const set = new Set<string>()
  const unset = new Set<string>()
  for (const [token] of when.matchAll(/!?[A-Za-z_][\w.]*/g))
    if (token.startsWith('!')) unset.add(token.slice(1))
    else set.add(token)
  return { set, unset }
}

/** Two `when` clauses can hold at once: equal, either empty (everywhere), or sharing a name neither forbids. Not a
 * full when-clause parser, as main's is not. */
function overlap(a: string, b: string): boolean {
  if (a === b || a === '' || b === '') return true
  const left = needs(a)
  const right = needs(b)
  for (const name of left.set) if (right.unset.has(name)) return false
  for (const name of right.set) if (left.unset.has(name)) return false
  for (const name of left.set) if (right.set.has(name)) return true
  return false
}

const conflicts = (existing: Binding, target: Binding): boolean =>
  existing.key === target.key && overlap(existing.when ?? '', target.when ?? '') && !same(existing, target)

/** Rewrite main's pre-CSI-u modified-Enter bindings in place; how many were. */
function migrate(bindings: unknown[]): number {
  let migrated = 0
  bindings.forEach((entry, i) => {
    if (!isBinding(entry)) return
    const target = MIGRATE.get(entry.key)
    if (target && entry.command === SEND && entry.when === 'terminalFocus' && entry.args?.text === LEGACY) {
      bindings[i] = { ...entry, args: { text: target.args?.text } }
      migrated += 1
    }
  })
  return migrated
}

/** Read the bindings file: its list, null when there is none, or why it cannot be read (null: not a list). */
async function readBindings(file: string): Promise<unknown[] | null | { readonly error: string | null }> {
  let content: string
  try {
    content = await readFile(file, 'utf8')
  } catch (error) {
    if (error instanceof Error && 'code' in error && error.code === 'ENOENT') return null
    return { error: String(error) }
  }
  const read = readJson(stripJsonComments(content))
  if ('error' in read) return { error: read.error }
  return isJsonArray(read.json) ? [...read.json] : { error: null } // JSON, but not a list
}

/** Write *ide*'s bindings for this terminal; what happened, in main's words. */
export async function configure(ide: Ide, where: Where, s: Strings, now = new Date()): Promise<Done> {
  const { label } = LABELS[ide]
  const fail = (key: StringKey, ...args: string[]): Done => ({
    ok: false,
    message: s.t(key, ...args),
    restart: false,
  })
  if (overSsh(where.env)) return fail('libText.terminalSetup.mustRunLocally', label)
  const dir = settingsDir(ide, where)
  if (dir === null) return fail('libText.terminalSetup.settingsPathUnknown', label)
  const file = join(dir, 'keybindings.json')
  try {
    await mkdir(dir, { recursive: true })
    const read = await readBindings(file)
    if (read !== null && !Array.isArray(read))
      return read.error === null
        ? fail('libText.terminalSetup.keybindingsNotArray', label, file)
        : fail('libText.terminalSetup.readFailed', label, read.error)
    const bindings: unknown[] = read ?? []
    const migrated = migrate(bindings)
    const wanted = targets(where.platform)
    const clashing = wanted.filter(t => bindings.some(b => isBinding(b) && conflicts(b, t)))
    if (clashing.length > 0)
      return fail('libText.terminalSetup.conflicts', file, clashing.map(t => t.key ?? '').join(', '))
    let added = 0
    for (const target of wanted.toReversed())
      if (!bindings.some(b => isBinding(b) && same(b, target))) {
        bindings.unshift(target)
        added += 1
      }
    if (added === 0 && migrated === 0)
      return { ok: true, message: s.t('libText.terminalSetup.alreadyConfigured', label), restart: false }
    if (read !== null) await copyFile(file, `${file}.backup.${now.toISOString().replace(/[:.]/g, '-')}`)
    await writeFile(file, `${JSON.stringify(bindings, null, 2)}\n`, 'utf8')
    const parts = [
      ...(added > 0
        ? [
            s.t(
              added === 1 ? 'libText.terminalSetup.addedOne' : 'libText.terminalSetup.addedOther',
              added,
              label,
            ),
          ]
        : []),
      ...(migrated > 0
        ? [
            s.t(
              migrated === 1 ? 'libText.terminalSetup.migratedOne' : 'libText.terminalSetup.migratedOther',
              migrated,
            ),
          ]
        : []),
    ]
    return {
      ok: true,
      message: s.t('libText.terminalSetup.summaryIn', parts.join(', '), file),
      restart: true,
    }
  } catch (error) {
    return fail('libText.terminalSetup.configureFailed', label, String(error))
  }
}

/** `/terminal-setup` or `/terminal-setup auto`: the IDE this terminal runs in, else main's "no supported IDE". */
export async function configureDetected(where: Where, s: Strings, now = new Date()): Promise<Done> {
  const ide = detectIde(where.env)
  if (ide === null) return { ok: false, message: s.t('libText.terminalSetup.noSupportedIde'), restart: false }
  return configure(ide, where, s, now)
}

/** main's start-up `ide-setup` hint: an IDE terminal on this machine whose bindings are missing or unreadable;
 * the IDE's name to say, else null. */
export async function setupHint(where: Where): Promise<Ide | null> {
  const ide = detectIde(where.env)
  if (ide === null || overSsh(where.env)) return null
  const dir = settingsDir(ide, where)
  if (dir === null) return null
  const read = await readBindings(join(dir, 'keybindings.json'))
  if (read === null || !Array.isArray(read)) return ide
  return targets(where.platform).some(t => !read.some(b => isBinding(b) && same(b, t))) ? ide : null
}
