/**
 * Math in the transcript: `remark-math` with single-dollar inline math (models write `$x$`), drawn by
 * KaTeX, each equation rendered once per (mode, source). A reply streams by re-parsing its last block
 * on every delta; without the memo every equation in that block would go through KaTeX again on
 * every token. `main` does the same (`lib/katex-memo.ts`); this is written fresh, and the cache is
 * owned by whoever creates the plugin (the composition root), not by the module.
 */

import type { Element, ElementContent, Root, RootContent } from 'hast'
import { fromHtmlIsomorphic } from 'hast-util-from-html-isomorphic'
import { toText } from 'hast-util-to-text'
import katex from 'katex'
import remarkMath from 'remark-math'
import type { MathPlugin } from 'streamdown'
import { SKIP, visitParents } from 'unist-util-visit-parents'

/** Rendered equations kept; the least recently used goes first. */
const LIMIT = 512

const ERROR_COLOR = 'var(--color-muted-foreground)'

const isContent = (node: RootContent): node is ElementContent => node.type !== 'doctype'

const hasClass = (element: Element, name: string): boolean => {
  const classes = element.properties['className']
  return Array.isArray(classes) && classes.includes(name)
}

/** KaTeX's markup for one equation; a source KaTeX cannot draw shows as itself, muted. */
const draw = (source: string, displayMode: boolean): readonly ElementContent[] => {
  try {
    const html = katex.renderToString(source, {
      displayMode,
      errorColor: ERROR_COLOR,
      strict: 'ignore',
      throwOnError: false,
    })
    return fromHtmlIsomorphic(html, { fragment: true }).children.filter(isContent)
  } catch {
    return [
      {
        type: 'element',
        tagName: 'span',
        properties: { className: ['katex-error'], style: `color:${ERROR_COLOR}` },
        children: [{ type: 'text', value: source }],
      },
    ]
  }
}

/** The math plugin for `streamdown`, with its own cache of rendered equations. */
export const createMathPlugin = (): MathPlugin => {
  const drawn = new Map<string, readonly ElementContent[]>()
  const cached = (source: string, displayMode: boolean): readonly ElementContent[] => {
    const key = `${displayMode ? 'd' : 'i'}\u0001${source}`
    const hit = drawn.get(key)
    if (hit !== undefined) {
      drawn.delete(key)
      drawn.set(key, hit)
      return hit
    }
    const nodes = draw(source, displayMode)
    drawn.set(key, nodes)
    if (drawn.size > LIMIT) {
      const oldest = drawn.keys().next()
      if (oldest.done !== true) drawn.delete(oldest.value)
    }
    return nodes
  }

  const rehypePlugin = () => (tree: Root) => {
    visitParents(tree, 'element', (element, parents) => {
      const fenced = hasClass(element, 'language-math')
      const display = hasClass(element, 'math-display')
      if (!fenced && !display && !hasClass(element, 'math-inline')) return undefined
      // A ```math fence is display math, and replaces its whole <pre>.
      const pre = parents.at(-1)
      const wrapped = fenced && pre?.type === 'element' && pre.tagName === 'pre'
      const scope: Element = wrapped ? pre : element
      const parent = wrapped ? parents.at(-2) : pre
      if (parent === undefined) return undefined
      const at = parent.children.indexOf(scope)
      if (at === -1) return undefined
      const source = toText(scope, { whitespace: 'pre' })
      // Clones: a later plugin or the JSX conversion must never reach the cached nodes.
      parent.children.splice(at, 1, ...cached(source, display || wrapped).map(node => structuredClone(node)))
      return SKIP
    })
  }

  return {
    name: 'katex',
    type: 'math',
    remarkPlugin: [remarkMath, { singleDollarTextMath: true }],
    rehypePlugin,
  }
}
