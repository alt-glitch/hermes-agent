/**
 * Message markdown drawn from its mdast tree (`markdown/parse.ts`). Code spans, fences and math
 * are drawn from their node's own value, untouched (T21). Links open outside the app.
 */

import type { Nodes, Root, RootContent } from 'mdast'
import { memo, useMemo, type ReactNode } from 'react'

import { parseMarkdown } from '../markdown/parse'
import './markdown.css'

type Open = (href: string) => void

const children = (node: { readonly children: readonly RootContent[] }, open: Open): ReactNode[] =>
  node.children.map((child, i) => <MdNode key={i} node={child} open={open} />)

const MdNode = ({ node, open }: { readonly node: Nodes; readonly open: Open }): ReactNode => {
  switch (node.type) {
    case 'root':
      return <>{children(node, open)}</>
    case 'paragraph':
      return <p>{children(node, open)}</p>
    case 'text':
      return node.value
    case 'strong':
      return <span className="md-strong">{children(node, open)}</span>
    case 'emphasis':
      return <em>{children(node, open)}</em>
    case 'delete':
      return <del>{children(node, open)}</del>
    case 'inlineCode':
      return <code className="md-code">{node.value}</code>
    case 'inlineMath':
      return <code className="md-code">{node.value}</code>
    case 'break':
      return <br />
    case 'link':
      return (
        <a
          className="md-link"
          href={node.url}
          onClick={event => {
            event.preventDefault()
            open(node.url)
          }}
        >
          {children(node, open)}
        </a>
      )
    case 'heading': {
      const Tag = `h${Math.min(node.depth, 6)}` as 'h1'
      return <Tag className="md-heading">{children(node, open)}</Tag>
    }
    case 'list': {
      const items = children(node, open)
      return node.ordered === true ? (
        <ol className="md-list" start={node.start ?? undefined}>
          {items}
        </ol>
      ) : (
        <ul className="md-list">{items}</ul>
      )
    }
    case 'listItem':
      // A tight list's items hold their text directly (no paragraph), as main renders them.
      return (
        <li>
          {node.spread === true
            ? children(node, open)
            : node.children.map((child, i) =>
                child.type === 'paragraph' ? (
                  <span key={i}>{children(child, open)}</span>
                ) : (
                  <MdNode key={i} node={child} open={open} />
                ),
              )}
        </li>
      )
    case 'blockquote':
      return <blockquote className="md-quote">{children(node, open)}</blockquote>
    case 'thematicBreak':
      return <hr className="md-rule" />
    case 'code':
    case 'math':
      return (
        <pre className="md-fence" data-lang={node.type === 'code' ? (node.lang ?? '') : 'math'}>
          <code>{node.value}</code>
        </pre>
      )
    case 'table':
      return (
        <div className="md-table-wrap">
          <table className="md-table">
            <tbody>{children(node, open)}</tbody>
          </table>
        </div>
      )
    case 'tableRow':
      return <tr>{children(node, open)}</tr>
    case 'tableCell':
      return <td>{children(node, open)}</td>
    case 'html':
      return node.value
    case 'image':
      return node.alt ?? ''
    default:
      return 'children' in node ? <>{children(node as { children: RootContent[] }, open)}</> : null
  }
}

export const Markdown = memo(({ text, open }: { readonly text: string; readonly open: Open }) => {
  const tree: Root = useMemo(() => parseMarkdown(text), [text])
  return (
    <div className="md">
      <MdNode node={tree} open={open} />
    </div>
  )
})
