/** What a chat is called in lists and headers. */

import type { Session } from '@hermes/wire'

import type { Transcript } from '../transcript/types'
import { thread } from '../transcript/view'

/**
 * Its title, else the start of its first message, else main's English fallback (main's
 * `sessionTitle` in `lib/chat-runtime.ts` is not translated either).
 */
export const sessionTitle = (session: Pick<Session, 'title' | 'preview'>): string =>
  session.title?.trim() || session.preview.trim() || 'Untitled session'

/** A chat's name from what this window holds of it: its title, else its first prompt; null: unknown. */
export const chatName = (t: Transcript): string | null => {
  const title = t.header?.title?.trim()
  if (title) return title
  const first = thread(t).find(row => row.kind === 'user')
  if (first?.kind === 'user' && first.text.trim() !== '') return first.text.trim()
  const preview = t.header?.preview.trim()
  return preview ? preview : null
}
