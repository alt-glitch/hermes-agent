/**
 * The one lazy seam for reply rendering: streamdown, KaTeX and their parsers (~650 kB of the
 * renderer) are not in the entry chunk, so the first window paints without parsing them. The
 * composition root creates one loader per window and starts it right after the window's services
 * exist; a reply that draws before it lands shows its text as written, then its Markdown.
 */

import { createStore, type ReadStore } from '../core/store'
import type { Markdown } from './markdown'
import type { MarkdownKit } from './markdown-kit'

export interface LoadedMarkdown {
  readonly Markdown: typeof Markdown
  readonly kit: MarkdownKit
}

export interface MarkdownLoader {
  /** Null until the chunk is in. */
  readonly state: ReadStore<LoadedMarkdown | null>
  /** Load once; every call answers the same load. */
  load(): Promise<LoadedMarkdown>
}

export const createMarkdownLoader = (): MarkdownLoader => {
  const state = createStore<LoadedMarkdown | null>(null)
  let pending: Promise<LoadedMarkdown> | null = null
  return {
    state,
    load: () => {
      pending ??= import('./markdown-chunk').then(chunk => {
        const loaded = { Markdown: chunk.Markdown, kit: chunk.createMarkdownKit() }
        state.set(loaded)
        return loaded
      })
      return pending
    },
  }
}
