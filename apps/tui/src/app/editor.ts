/**
 * Ctrl+G / Alt+G (`INVENTORY.md` §4.3): the draft goes to `$VISUAL`/`$EDITOR` in a temp
 * `prompt.md` while the UI gives up the terminal. A zero exit with text submits it, as in main;
 * anything else leaves the draft as it was.
 */

import { spawn } from 'node:child_process'
import { accessSync, constants, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { delimiter, join } from 'node:path'

/** Tried in order when neither variable is set, as main (and prompt_toolkit) pick. */
const FALLBACKS = ['editor', 'nano', 'pico', 'vi', 'emacs']

function executable(path: string): boolean {
  try {
    accessSync(path, constants.X_OK)
    return true
  } catch {
    return false
  }
}

/** The editor's argv without the file: `EDITOR="code --wait"` splits on spaces, as main does. */
export function resolveEditor(env: NodeJS.ProcessEnv = process.env): string[] {
  const explicit = (env['VISUAL'] ?? env['EDITOR'] ?? '').trim()
  if (explicit !== '') return explicit.split(/\s+/)
  const dirs = (env['PATH'] ?? '').split(delimiter).filter(Boolean)
  const found = FALLBACKS.flatMap(name => dirs.map(dir => join(dir, name))).find(executable)
  return [found ?? 'vi']
}

/** The edited text, or null when the editor failed or left nothing. */
export async function editInEditor(draft: string): Promise<string | null> {
  const dir = mkdtempSync(join(tmpdir(), 'hermes-'))
  const file = join(dir, 'prompt.md')
  try {
    writeFileSync(file, draft, { mode: 0o600 })
    const [command = 'vi', ...args] = resolveEditor()
    // Asynchronous, so backend events keep being read while the user edits.
    const code = await new Promise<number | null>((resolve, reject) => {
      const child = spawn(command, [...args, file], { stdio: 'inherit' })
      child.on('error', reject)
      child.on('close', resolve)
    })
    if (code !== 0) return null
    const text = readFileSync(file, 'utf8').trimEnd()
    return text === '' ? null : text
  } finally {
    rmSync(dir, { force: true, recursive: true })
  }
}
