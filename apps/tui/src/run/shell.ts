/**
 * What a `!command` shows after it ran, in the words of `main`'s Ink TUI (`useSubmission.ts` `shellExec`): its
 * output, then `exit N` when it failed or printed nothing; a refusal or a timeout as an error line.
 */

import type { ShellResult } from '@hermes/wire'

export function shellText(result: ShellResult | Error): string {
  if (result instanceof Error) return `error: ${result.message}`
  const o = result.outcome
  switch (o.kind) {
    case 'ran': {
      const out = [o.stdout, o.stderr].filter(Boolean).join('\n').trim()
      return [out, o.code !== 0 || out === '' ? `exit ${o.code}` : ''].filter(Boolean).join('\n')
    }
    case 'refused':
      return `error: blocked${o.hardline ? ' (hardline)' : ''}: ${o.reason}. Use the agent for dangerous commands.`
    case 'timed_out':
      return `error: command timed out (${o.seconds}s)`
    default: {
      const _exhaustive: never = o
      return _exhaustive
    }
  }
}
