/**
 * The transcript's drawing surface: the screen's rows written straight into OpenTUI's buffer, one
 * renderable for the whole conversation (only the visible window is ever laid out), never one per
 * message. The views around it are Solid components (`ui/root.tsx`).
 */

import { Renderable, RGBA, TextAttributes, type OptimizedBuffer } from '@opentui/core'
import type { Line, Style } from '../text/styled'
import { textWidth } from '../text/width'

const colours = new Map<string, RGBA>()
export function rgba(hex: string | null | undefined, fallback: RGBA): RGBA {
  if (hex === null || hex === undefined) return fallback
  let c = colours.get(hex)
  if (c === undefined) {
    c = RGBA.fromHex(hex)
    colours.set(hex, c)
  }
  return c
}

export function attributes(st: Style): number {
  return (
    (st.bold === true ? TextAttributes.BOLD : 0) |
    (st.dim === true ? TextAttributes.DIM : 0) |
    (st.italic === true ? TextAttributes.ITALIC : 0) |
    (st.underline === true ? TextAttributes.UNDERLINE : 0) |
    (st.inverse === true ? TextAttributes.INVERSE : 0)
  )
}

/** `NO_COLOR`: the terminal's own colours (SGR 39/49), never a colour of ours (O08). */
export const PLAIN_FG = RGBA.defaultForeground()
export const PLAIN_BG = RGBA.defaultBackground()
const FG = RGBA.fromInts(215, 215, 215, 255)
const BG = RGBA.fromInts(0, 0, 0, 0)

export class Surface extends Renderable {
  rows: readonly Line[] = []
  plain = false
  protected override renderSelf(buffer: OptimizedBuffer): void {
    this.rows.forEach((row, y) => {
      let x = 0
      for (const s of row) {
        const st = s.style
        buffer.drawText(
          s.text,
          this.x + x,
          this.y + y,
          this.plain ? PLAIN_FG : rgba(st.fg, FG),
          this.plain ? PLAIN_BG : rgba(st.bg, BG),
          attributes(st),
        )
        x += textWidth(s.text)
      }
    })
  }
}
