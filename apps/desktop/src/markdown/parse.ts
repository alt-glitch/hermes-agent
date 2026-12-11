/**
 * Message markdown, parsed once (CommonMark, GFM tables/strikethrough/task lists/autolinks, and
 * `$…$` math) into an mdast tree that the renderer draws directly. Anything the app adds to prose
 * (chips for paths, citations, currency) is a rewrite of `text` nodes only, applied to the tree:
 * code spans, fenced and indented code and math are other node types, so no rewrite can reach the
 * text inside them (T21).
 */

import type { Nodes, Parent, PhrasingContent, Root, Text } from 'mdast'
import { fromMarkdown } from 'mdast-util-from-markdown'
import { gfmFromMarkdown } from 'mdast-util-gfm'
import { mathFromMarkdown } from 'mdast-util-math'
import { gfm } from 'micromark-extension-gfm'
import { math } from 'micromark-extension-math'

/** A rewrite of one prose run: the nodes that replace it, in order. */
export type ProseRewrite = (text: Text) => readonly PhrasingContent[]

export const parseMarkdown = (source: string): Root =>
  fromMarkdown(source, {
    // A lone `$` is money, not math: only `$$…$$` and `$…$` pairs that read as math become math.
    extensions: [gfm(), math({ singleDollarTextMath: true })],
    mdastExtensions: [gfmFromMarkdown(), mathFromMarkdown()],
  })

const hasChildren = (node: Nodes): node is Nodes & Parent => 'children' in node

/** A copy of `tree` with every `text` node replaced by what `rewrite` makes of it. */
export const rewriteProse = (tree: Root, rewrite: ProseRewrite): Root => {
  const visit = (node: Nodes): Nodes[] => {
    if (node.type === 'text') return [...rewrite(node)]
    if (!hasChildren(node)) return [node]
    return [{ ...node, children: node.children.flatMap(child => visit(child)) } as Nodes]
  }
  return { ...tree, children: tree.children.flatMap(child => visit(child)) as Root['children'] }
}
