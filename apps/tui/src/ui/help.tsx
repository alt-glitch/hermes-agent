/**
 * The quick help a lone `?` in an empty composer shows (main's Ink `HelpHint`), drawn over the bottom of the
 * transcript just above the composer. The rows come from `views/help.ts`; this view only places them.
 */

import type { Line } from '../text/styled'
import { Lines } from './line'

export interface HelpFrame {
  /** The box, top row first (`helpRows`), already cut to the room the transcript leaves. */
  readonly lines: readonly Line[]
}

export function HelpBox(props: { readonly frame: HelpFrame }) {
  return (
    <box flexDirection="column">
      <Lines lines={props.frame.lines} />
    </box>
  )
}
