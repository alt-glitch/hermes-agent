/**
 * Code highlighting for the transcript: shiki with `main`'s themes (`components/chat/shiki-config.ts`:
 * GitHub's dimmed dark palette, the light default with its comments darkened for contrast at the
 * code card's small size). shiki and each grammar load on first use, never at boot; until a block's
 * grammar is in, the block shows as plain text with the same geometry. One highlighter per window,
 * created in the composition root.
 */

import type { CSSProperties } from 'react'
import type { BundledLanguage, BundledTheme, HighlighterGeneric, ThemedToken } from 'shiki'

const THEMES = { light: 'github-light-default', dark: 'github-dark-dimmed' } as const

/** `#6e7781` reads ~4.2:1 on the light code card; GitHub's darker muted gray reads ~6.4:1. */
const COLOR_REPLACEMENTS = { 'github-light-default': { '#6e7781': '#57606a' } }

type Shiki = HighlighterGeneric<BundledLanguage, BundledTheme>

/** One run of code in one style. */
export interface Span {
  readonly text: string
  readonly style: CSSProperties
}

/** Highlighted code: its lines, each a list of styled runs. */
export interface Highlighted {
  readonly lines: readonly (readonly Span[])[]
}

export interface CodeHighlighter {
  /** `code` highlighted, or null while shiki or the language's grammar is not loaded. */
  highlighted(code: string, language: string): Highlighted | null
  /** Load what `language` needs; resolves when `highlighted` can answer (or never will: unknown). */
  load(language: string): Promise<void>
}

/** shiki's inline style for a token, as React takes it (only the properties shiki writes). */
const span = (token: ThemedToken): Span => {
  const css = token.htmlStyle ?? {}
  return {
    text: token.content,
    style: {
      color: css['color'] ?? token.color,
      backgroundColor: css['background-color'],
      fontStyle: css['font-style'],
      fontWeight: css['font-weight'],
      textDecoration: css['text-decoration'],
    },
  }
}

export const createCodeHighlighter = (): CodeHighlighter => {
  let shiki: Shiki | null = null
  let known: ((language: string) => language is BundledLanguage) | null = null
  let starting: Promise<Shiki> | null = null
  const loads = new Map<string, Promise<void>>()

  const start = (): Promise<Shiki> => {
    starting ??= import('shiki').then(async module => {
      known = (language: string): language is BundledLanguage =>
        Object.hasOwn(module.bundledLanguages, language)
      shiki = await module.createHighlighter({ themes: [THEMES.light, THEMES.dark], langs: [] })
      return shiki
    })
    return starting
  }

  return {
    highlighted: (code, language) => {
      if (shiki === null || known === null || !known(language)) return null
      if (!shiki.getLoadedLanguages().includes(language)) return null
      const { tokens } = shiki.codeToTokens(code, {
        lang: language,
        themes: THEMES,
        // Both palettes in each colour; the document's color-scheme picks (main's `light-dark()`).
        defaultColor: 'light-dark()',
        colorReplacements: COLOR_REPLACEMENTS,
      })
      return { lines: tokens.map(line => line.map(span)) }
    },
    load: language => {
      let pending = loads.get(language)
      if (pending === undefined) {
        pending = start()
          .then(async loaded => (known?.(language) === true ? loaded.loadLanguage(language) : undefined))
          // A grammar that fails to load leaves the block plain; the reply still reads.
          .catch(() => undefined)
        loads.set(language, pending)
      }
      return pending
    },
  }
}
