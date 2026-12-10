/** The "still working" prompt shown when the user quits during a live turn. */

import type { WorkSummary } from './lifecycle.ts'

const MAX_LISTED = 4

export interface QuitPrompt {
  readonly message: string
  readonly detail: string
  /** Index 0 keeps the app running, index 1 quits. */
  readonly buttons: readonly [string, string]
}

/** The backend keeps the turn going after the app quits, so the prompt says so. */
export function quitPrompt(work: WorkSummary): QuitPrompt {
  const listed = work.titles.slice(0, MAX_LISTED)
  const remaining = work.count - listed.length
  const lines = listed.map(title => `• ${title}`)
  if (remaining > 0) lines.push(remaining === 1 ? '• 1 more' : `• ${remaining} more`)
  const note =
    'The agent keeps running on the gateway. Quitting only closes Hermes on this computer; reconnect later to see the results.'
  return {
    message:
      work.count === 1
        ? 'Hermes is still working on 1 chat.'
        : `Hermes is still working on ${work.count} chats.`,
    detail: (lines.length > 0 ? `${lines.join('\n')}\n\n${note}` : note).trim(),
    buttons: ['Cancel', 'Quit'],
  }
}
