/** The frame's one line to its host, for the SDK's `host` actions. Bound when the frame loads its plugin;
 * before that (or in a frame without a plugin) an action goes nowhere. Frame-only: never imported by the
 * renderer. */
import type { Notice } from './messages'

let post: ((message: Notice) => void) | null = null

export const bindHost = (send: (message: Notice) => void) => {
  post = send
}

export const toHost = (message: Notice) => post?.(message)
