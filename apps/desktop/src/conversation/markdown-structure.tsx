import { Children, cloneElement, isValidElement, type ReactNode } from 'react'
import { Codicon } from '../ui/icon'

interface Node {
  type: string
  ordered?: boolean | null
  children?: Node[]
  position?: { start: { offset?: number } }
  data?: { hProperties?: Record<string, unknown> }
}

/** CommonMark keeps only the first number. Preserve deliberate jumps and
 * countdowns, while leaving sequential and repeated-marker lists alone. */
export const writtenNumbers = () => (root: Node, file: { value?: unknown }) => {
  if (typeof file.value !== 'string') return
  const source = file.value
  const pending = [root]
  while (pending.length) {
    const node = pending.pop()
    const children = node?.children
    if (!children) continue
    for (const child of children) pending.push(child)
    if (node?.type !== 'list' || !node.ordered || children.length < 2) continue
    const numbers = children.map(child => {
      const start = child.position?.start.offset
      const token = start === undefined ? null : /^(\d{1,9})[.)]/.exec(source.slice(start, start + 11))
      return token ? Number(token[1]) : null
    })
    const first = numbers[0]
    if (
      first === undefined ||
      first === null ||
      numbers.includes(null) ||
      numbers.every(n => n === first) ||
      numbers.every((n, i) => n === first + i)
    )
      continue
    children.forEach((child, index) => {
      const data = (child.data ??= {})
      data.hProperties = { ...data.hProperties, value: numbers[index] }
    })
  }
}

const alerts = {
  note: ['Note', 'info', 'text-blue-600 dark:text-blue-400'],
  tip: ['Tip', 'zap', 'text-emerald-700 dark:text-emerald-400'],
  important: ['Important', 'report', 'text-violet-600 dark:text-violet-400'],
  warning: ['Warning', 'warning', 'text-amber-700 dark:text-amber-400'],
  caution: ['Caution', 'warning', 'text-red-700 dark:text-red-400'],
} as const

/** Remove a marker from the first paragraph without flattening authored
 * emphasis, inline code, links or the remainder of the blockquote. */
export const alertQuote = (children: ReactNode) => {
  const nodes = Children.toArray(children)
  const index = nodes.findIndex(node => typeof node !== 'string' || node.trim() !== '')
  const first = nodes[index]
  if (!isValidElement<{ children?: ReactNode }>(first)) return null
  const paragraph = Children.toArray(first.props.children)
  const head = paragraph[0]
  if (typeof head !== 'string') return null
  const marker = /^\s*\[!(note|tip|important|warning|caution)\]\s*/i.exec(head)
  if (!marker?.[1]) return null
  const [label, icon, accent] = alerts[marker[1].toLowerCase() as keyof typeof alerts]
  paragraph[0] = head.slice(marker[0].length)
  nodes[index] = cloneElement(first, undefined, paragraph)
  return (
    <aside className={'my-2 border-s-2 ps-3 ' + accent} data-alert={label} dir="auto">
      <strong className="flex items-center gap-1.5 font-semibold text-current!">
        <Codicon name={icon} />
        {label}
      </strong>
      <div className="text-foreground">{nodes}</div>
    </aside>
  )
}
