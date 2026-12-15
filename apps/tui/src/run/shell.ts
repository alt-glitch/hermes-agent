/**
 * What a `!command` shows after it ran, in the words of `main`'s Ink TUI (`useSubmission.ts` `shellExec`): its
 * output, then `exit N` when it failed or printed nothing; a refusal or a timeout as an error line. And `{!cmd}`
 * in a message: each replaced by what it printed before the message is sent.
 */

import type { ShellResult, WireClient } from '@hermes/wire'
import type { SessionState } from '../state/session'

export function shellText(result: ShellResult | Error): string {
  if (result instanceof Error) return `error: ${result.message}`
  const o = result.outcome
  if (o.kind !== 'ran') return `error: ${refusal(o)}`
  const out = shellOutput(o)
  return [out, o.code !== 0 || out === '' ? `exit ${o.code}` : ''].filter(Boolean).join('\n')
}

/** Why a command did not run, in main's words. */
function refusal(o: Exclude<ShellResult['outcome'], { kind: 'ran' }>): string {
  switch (o.kind) {
    case 'refused':
      return `blocked${o.hardline ? ' (hardline)' : ''}: ${o.reason}. Use the agent for dangerous commands.`
    case 'timed_out':
      return `command timed out (${o.seconds}s)`
    default: {
      const _exhaustive: never = o
      return _exhaustive
    }
  }
}

/** What `{!cmd}` splices: the command's output, or a throw when it did not run (the send is then refused). */
export function spliced(result: ShellResult): string {
  const o = result.outcome
  if (o.kind !== 'ran') throw new Error(refusal(o))
  return shellOutput(o)
}

/** What a command printed, as main shows and splices it: stdout and stderr joined, trimmed. */
export function shellOutput(result: { readonly stdout: string; readonly stderr: string }): string {
  return [result.stdout, result.stderr]
    .filter(text => text !== '')
    .join('\n')
    .trim()
}

const INTERPOLATION = /\{!(.+?)\}/g

export function hasInterpolation(text: string): boolean {
  return /\{!.+?\}/.test(text)
}

/**
 * `text` with every `{!cmd}` replaced by what `run` gave for it, each in its own place. The
 * commands run at once; any failure rejects the whole text (the model never gets a placeholder
 * standing in for output the user expected).
 */
export async function interpolate(text: string, run: (command: string) => Promise<string>): Promise<string> {
  const matches = [...text.matchAll(INTERPOLATION)]
  const outputs = await Promise.all(matches.map(match => run(match[1] ?? '')))
  let out = ''
  let last = 0
  matches.forEach((match, i) => {
    out += text.slice(last, match.index) + (outputs[i] ?? '')
    last = match.index + match[0].length
  })
  return out + text.slice(last)
}

/** A message's `{!cmd}`s run in *cwd* through `shell.exec` (`interpolate`); undefined at once when it has none,
 * so a plain message is sent in the same tick as its Enter. */
export function prepare(text: string, client: WireClient, cwd: string): Promise<string> | undefined {
  if (!hasInterpolation(text)) return undefined
  return interpolate(text, async command => spliced(await client.call('shell.exec', { command, cwd })))
}

/** `!command`: run in a shell here (`shell.exec`); it and what it printed stay on this screen only. `shown` says
 * whether `session` is still on screen, drawing it again if so. */
export async function runShell(
  session: SessionState,
  client: WireClient,
  cwd: string,
  command: string,
  shown: (session: SessionState) => boolean,
): Promise<void> {
  session.addLocal('user', `!${command}`, Date.now() / 1000)
  shown(session)
  const result = await client
    .call('shell.exec', { command, cwd })
    .catch((error: unknown) => (error instanceof Error ? error : new Error(String(error))))
  if (!shown(session)) return
  session.addLocal('system', shellText(result), Date.now() / 1000)
  shown(session)
}
