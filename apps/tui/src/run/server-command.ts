/**
 * A slash line the registry answers (`commands.run`): where its reply is shown, what its effect does here, and
 * the conversation it opens. The terminal's own commands (`./commands`) are answered before this.
 */

import { newRequestId, type CommandResult, type SessionId, type WireClient } from '@hermes/wire'
import { errorMessage } from '../errors'
import type { Strings } from '../strings'
import { helpTail } from '../views/help'

/** Command output longer than this many lines is printed into the transcript rather than as a notice. */
const NOTICE_LINES = 12

export interface ServerCommandHost {
  /** `commands.run` for *line*; a failed call reads as its error's words. */
  run(line: string): Promise<Pick<CommandResult, 'output' | 'session' | 'effect'>>
  /** Counts each move to another conversation: a reply that comes back after one is dropped. */
  navigation(): number
  stopped(): boolean
  sessionId(): SessionId
  /** A long answer, into the transcript where it scrolls like a message. */
  print(text: string): void
  /** A short answer, above the composer. */
  notice(text: string): void
  draft(text: string): void
  reread(): void
  /** The commands offered changed (`/reload skills`): list them again for completion. */
  relist(): void
  quit(): void
  /** The words in the person's language (a bare `/help` adds this terminal's own commands and keys in them). */
  strings(): Strings
  checkDisk(): void
  open(id: SessionId): Promise<void>
  /** A conversation the command is still creating (no row to read yet), followed as a new one. */
  adopt(id: SessionId): Promise<void>
}

/** `commands.run` for *line* in *session* (null: none yet); a failed call reads as its error's words. */
export function runCommand(
  client: WireClient,
  line: string,
  session: SessionId | null,
): Promise<Pick<CommandResult, 'output' | 'session' | 'effect'>> {
  return client
    .call('commands.run', { request: newRequestId(), line, session })
    .catch((error: unknown) => ({ output: errorMessage(error), session: null, effect: null }))
}

export async function serverCommand(host: ServerCommandHost, line: string): Promise<void> {
  const owner = host.navigation()
  const result = await host.run(line)
  if (host.stopped() || owner !== host.navigation()) return
  if (/^\/autoprune(?:\s|$)/i.test(line)) host.checkDisk()
  // The user asked for this text: a long answer (/help, /config) goes into the transcript in full, where it
  // scrolls like any message; a short one is a notice above the composer (designer #30).
  const output =
    /^\/help\s*$/i.test(line) && result.output !== ''
      ? result.output.trimEnd() + '\n' + helpTail(host.strings())
      : result.output
  if (output.split('\n').length > NOTICE_LINES) host.print(output)
  else if (output !== '') host.notice(output)
  applyEffect(host, result.effect)
  if (result.session !== null && result.session !== host.sessionId()) {
    const target = result.session
    // A session the command is still creating (a skill sent as a draft's first turn) has no row to read yet.
    const before = host.navigation()
    // open() takes one navigation step: any other means the user went elsewhere meanwhile.
    await host.open(target).catch(() => (host.navigation() === before + 1 ? host.adopt(target) : undefined))
  }
}

/**
 * What a command answered for the client to do (`CommandResult.effect`, main's slash effects): `/undo` gives
 * back the undone message to edit (main's TUI `_cmd_undo` and REPL: editable, not sent); a setting or a redraw
 * re-reads the profile; an exit quits. A confirm is asked only by `/new` and `/clear`, which this terminal
 * asks itself before they reach the server; new_session and clear likewise come from those. A pick (a plugin
 * command's question) comes only to a client that sends `pickers`, which this one does not yet.
 */
function applyEffect(host: ServerCommandHost, effect: CommandResult['effect']): void {
  if (effect === null) return
  switch (effect.kind) {
    case 'draft':
      if (effect.value !== '') host.draft(effect.value)
      return
    case 'setting':
    case 'redraw':
      host.reread()
      return
    case 'commands':
      host.relist()
      return
    case 'exit':
      host.quit()
      return
    case 'new_session':
    case 'clear':
    case 'confirm':
    case 'pick':
      return
    default: {
      const _exhaustive: never = effect
      return _exhaustive
    }
  }
}
