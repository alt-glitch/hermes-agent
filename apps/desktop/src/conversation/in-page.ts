/**
 * How a link inside a reply (a footnote and its way back) moves to its target. In the thread the
 * move is the reader's own: the follower lets go first, so it does not pull the view back to the end
 * at the next resize. Elsewhere (a document preview) the target is simply scrolled into view.
 */

import { createContext } from 'react'

export const InPageScroll = createContext<(target: HTMLElement) => void>(target =>
  target.scrollIntoView({ block: 'center' }),
)
