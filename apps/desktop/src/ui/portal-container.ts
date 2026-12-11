/**
 * Where a popover inside a dialog portals to (`main`'s `dialog-portal-context.ts`). Radix portals
 * every select, popover and menu to `document.body` by default, a sibling of the dialog: dismissing
 * the popover then reads as an outside click and closes the dialog, and the two stack in separate
 * layers. A dialog publishes its content node here; a popover inside it portals into that node and
 * becomes a real descendant. Outside a dialog the value is null and Radix's body portal stands.
 */

import { createContext, useContext } from 'react'

export const DialogPortalContainer = createContext<HTMLElement | null>(null)

/** The enclosing dialog's content node, or undefined for Radix's default (the body). */
export const usePortalContainer = (): HTMLElement | undefined =>
  useContext(DialogPortalContainer) ?? undefined
