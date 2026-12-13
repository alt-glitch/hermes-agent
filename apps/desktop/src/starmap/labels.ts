/** The words the map paints: dates, the tooltip's badges, and text fitted to a width. */

import type { StarNode } from './graph'

const DATE = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', year: 'numeric' })

export const formatDate = (seconds: number | null | undefined): string => {
  if (!seconds) return 'unknown'
  try {
    return DATE.format(new Date(seconds * 1000))
  } catch {
    return 'unknown'
  }
}

/** The tooltip's badge row: the date, then what kind of thing the node is. */
export const metaBadges = (node: StarNode): string[] => {
  const badges = [formatDate(node.timestamp)]
  if (node.kind === 'memory') badges.push(node.memory_source === 'profile' ? 'profile memory' : 'memory')
  else {
    badges.push(node.category)
    // Both count as learning (main d735097376).
    if (node.created_by === 'agent' || node.created_by === 'learn') badges.push('learned')
    if (node.pinned) badges.push('pinned')
  }
  return badges.filter(Boolean)
}

/** "x3" for a skill used three times; null when never used. */
export const countLabel = (node: StarNode): string | null =>
  node.kind === 'skill' && node.use_count > 0 ? `x${node.use_count}` : null

/** Greedy word wrap at `maxWidth`. */
export const wrapText = (ctx: CanvasRenderingContext2D, text: string, maxWidth: number): string[] => {
  const lines: string[] = []
  let line = ''
  for (const word of text.split(/\s+/).filter(Boolean)) {
    const next = line ? `${line} ${word}` : word
    if (!line || ctx.measureText(next).width <= maxWidth) line = next
    else {
      lines.push(line)
      line = word
    }
  }
  if (line) lines.push(line)
  return lines
}

/** `text` cut to `maxWidth` with an ellipsis. */
export const ellipsize = (ctx: CanvasRenderingContext2D, text: string, maxWidth: number): string => {
  if (ctx.measureText(text).width <= maxWidth) return text
  let cut = text
  while (cut.length > 1 && ctx.measureText(`${cut}…`).width > maxWidth) cut = cut.slice(0, -1)
  return `${cut.trimEnd()}…`
}
