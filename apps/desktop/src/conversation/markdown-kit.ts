/** What every reply draws with: one highlighter and one set of Markdown plugins per window. */

import type { PluginConfig } from 'streamdown'

import { createCodeHighlighter, type CodeHighlighter } from './highlighter'
import { createMathPlugin } from './math'
import { createLinkCache } from './tracked-links'

export interface MarkdownKit {
  readonly highlighter: CodeHighlighter
  readonly plugins: PluginConfig
  readonly links: ReturnType<typeof createLinkCache>
}

export const createMarkdownKit = (): MarkdownKit => ({
  highlighter: createCodeHighlighter(),
  plugins: { math: createMathPlugin() },
  links: createLinkCache(),
})
