/** What every reply draws with: one highlighter and one set of Markdown plugins per window. */

import type { PluginConfig } from 'streamdown'

import { createCodeHighlighter, type CodeHighlighter } from './highlighter'
import { createMathPlugin } from './math'

export interface MarkdownKit {
  readonly highlighter: CodeHighlighter
  readonly plugins: PluginConfig
}

export const createMarkdownKit = (): MarkdownKit => ({
  highlighter: createCodeHighlighter(),
  plugins: { math: createMathPlugin() },
})
