import type { SearchMatch } from '@hermes/wire'
import type { ReactNode } from 'react'

/** Offsets are Unicode code points. Overlapping word prefixes must never duplicate text. */
export const highlighted = (text: string, match?: SearchMatch): ReactNode => {
  if (match?.snippet !== text || !match.ranges.length) return text
  const chars = Array.from(text)
  const parts: ReactNode[] = []
  let cursor = 0
  for (const { start, end } of match.ranges) {
    if (end <= cursor) continue
    if (start > cursor) parts.push(chars.slice(cursor, start).join(''))
    parts.push(
      <mark className="session-match" key={end}>
        {chars.slice(Math.max(start, cursor), end).join('')}
      </mark>,
    )
    cursor = end
  }
  return [...parts, chars.slice(cursor).join('')]
}

/** An expanded row keeps the original title, with its location above and model and size below. */
