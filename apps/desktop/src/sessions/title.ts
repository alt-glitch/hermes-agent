/** What a chat is called in lists and headers. */

import type { Session } from '@hermes/wire'

/**
 * Its title, else the start of its first message, else main's English fallback (main's
 * `sessionTitle` in `lib/chat-runtime.ts` is not translated either).
 */
export const sessionTitle = (session: Pick<Session, 'title' | 'preview'>): string =>
  session.title?.trim() || session.preview.trim() || 'Untitled session'
