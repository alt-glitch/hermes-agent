/** Ask each live chat window when the user confirms a destructive action.
 * No editor text, paths or stale reservations are broadcast between windows. */
import { randomUUID } from 'node:crypto'
import type { WorktreeUse } from '@hermes/desktop-ipc'

type Reply = readonly WorktreeUse[] | null

export function worktreeChecks(
  windows: () => readonly number[] | null,
  ask: (window: number, request: string) => void,
  timeout = 3000,
) {
  const waiting = new Map<string, { window: number; resolve: (uses: Reply) => void }>()
  const check = async (window: number) => {
    const request = randomUUID()
    const { promise, resolve } = Promise.withResolvers<Reply>()
    waiting.set(request, { window, resolve })
    const timer = setTimeout(() => resolve(null), timeout)
    try {
      ask(window, request)
      return await promise
    } finally {
      waiting.delete(request)
      clearTimeout(timer)
    }
  }
  return {
    async others(caller: number) {
      const before = windows()
      if (!before?.includes(caller)) throw new Error('Choose a local workspace first.')
      const replies = await Promise.all(before.filter(id => id !== caller).map(check))
      const after = windows()
      if (
        !after ||
        before.length !== after.length ||
        after.some(id => !before.includes(id)) ||
        replies.includes(null)
      )
        throw new Error('Could not check every chat window. Wait for all windows to load and try again.')
      return replies.flatMap(paths => paths ?? [])
    },
    reply(window: number, request: string, uses: Reply) {
      const pending = waiting.get(request)
      if (pending?.window === window) pending.resolve(uses)
    },
    forgetWindow(window: number) {
      for (const pending of waiting.values()) if (pending.window === window) pending.resolve(null)
    },
  }
}
