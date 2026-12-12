import type { Element } from 'hast'
import { toText } from 'hast-util-to-text'
import { useRef, useState, type ComponentProps } from 'react'
import { useServices } from '../app/services'
import { cn } from '../ui/cn'
import { columnKey, moveBoundary, readColumns, saveColumns } from './table-columns'

const find = (node: Element | undefined, tag: string) =>
  node?.children.find((part): part is Element => part.type === 'element' && part.tagName === tag)

export const MarkdownTable = ({
  node,
  ...props
}: ComponentProps<'table'> & { readonly node?: Element | undefined }) => {
  const row = find(find(node, 'thead'), 'tr')
  const labels =
    row?.children.flatMap(part =>
      part.type === 'element' && part.tagName === 'th' ? [toText(part).trim()] : [],
    ) ?? []
  const id = columnKey(labels)
  return <Columns key={id} cacheKey={id} count={labels.length} {...props} />
}

export const MarkdownHeading = ({
  children,
  node,
  className,
  ...props
}: ComponentProps<'th'> & { readonly node?: Element | undefined }) => (
  <th
    className={cn(
      'relative px-2.5 py-1.5 text-start align-middle text-[length:var(--conversation-caption-font-size)] font-medium text-muted-foreground [&:last-child_[data-md-col-handle]]:hidden',
      className,
    )}
    {...props}
  >
    <span className="block truncate">{children}</span>
    <button
      data-md-col-handle
      type="button"
      aria-label={'Resize column ' + (node ? toText(node).trim() : '')}
      title="Drag or use the arrow keys to resize. Double-click or press Enter to reset."
      className="group/column absolute inset-y-0 -end-1 z-10 w-2 cursor-col-resize touch-none select-none"
    >
      <span className="absolute inset-y-0 start-1/2 w-px bg-(--ui-stroke-secondary) opacity-0 transition-opacity group-hover/column:opacity-100 group-focus-visible/column:opacity-100 group-active/column:opacity-100" />
    </button>
  </th>
)

const measure = (target: EventTarget, table: HTMLTableElement) => {
  if (!(target instanceof HTMLElement)) return null
  const handle = target.closest<HTMLButtonElement>('[data-md-col-handle]')
  const heading = handle?.closest('th')
  const headers = table.tHead?.rows[0]?.cells
  if (!handle || !heading || !headers || !headers[heading.cellIndex + 1]) return null
  const pixels = Array.from(headers, cell => cell.getBoundingClientRect().width)
  const direction = getComputedStyle(table).direction === 'rtl' ? -1 : 1
  return { handle, move: (delta: number) => moveBoundary(pixels, heading.cellIndex, delta * direction) }
}

interface Drag {
  readonly pointer: number
  readonly start: number
  readonly before: readonly number[] | null
  readonly move: (delta: number) => readonly number[] | null
}

// The table starts in auto layout. On the first drag use the rendered cells
// as the starting point, then put percentages on the colgroup only.
const Columns = ({
  count,
  cacheKey,
  className,
  children,
  ...props
}: ComponentProps<'table'> & { readonly cacheKey: string; readonly count: number }) => {
  const { kv, clock } = useServices()
  const drag = useRef<Drag | null>(null)
  const [widths, setWidths] = useState(() => readColumns(kv, clock(), cacheKey, count))
  const save = (next: readonly number[] | null) => {
    setWidths(next)
    saveColumns(kv, clock(), cacheKey, next)
  }
  return (
    <div className="aui-md-table my-2 max-w-full overflow-x-auto rounded-md border border-(--ui-stroke-tertiary)">
      <table
        className={cn(
          'm-0 w-full min-w-[18rem] border-collapse text-[length:var(--conversation-text-font-size)] [&_tr]:border-b [&_tr]:border-(--ui-stroke-tertiary) last:[&_tr]:border-0',
          widths && 'table-fixed [&_td]:wrap-anywhere',
          className,
        )}
        {...props}
        onPointerDown={event => {
          if (drag.current || event.button !== 0) return
          const seam = measure(event.target, event.currentTarget)
          if (!seam) return
          event.preventDefault()
          seam.handle.setPointerCapture(event.pointerId)
          drag.current = { pointer: event.pointerId, start: event.clientX, before: widths, move: seam.move }
        }}
        onPointerMove={event => {
          const active = drag.current
          if (active?.pointer === event.pointerId) setWidths(active.move(event.clientX - active.start))
        }}
        onPointerUp={event => {
          const active = drag.current
          if (active?.pointer !== event.pointerId) return
          drag.current = null
          if (active.start === event.clientX) setWidths(active.before)
          else save(active.move(event.clientX - active.start))
        }}
        onLostPointerCapture={event => {
          const active = drag.current
          if (active?.pointer !== event.pointerId) return
          drag.current = null
          setWidths(active.before)
        }}
        onKeyDown={event => {
          if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
          const seam = measure(event.target, event.currentTarget)
          if (!seam) return
          event.preventDefault()
          event.stopPropagation()
          save(seam.move((event.key === 'ArrowLeft' ? -1 : 1) * (event.shiftKey ? 1 : 12)))
        }}
        onClick={event => {
          if ((event.detail === 0 || event.detail === 2) && measure(event.target, event.currentTarget))
            save(null)
        }}
      >
        {widths && (
          <colgroup>
            {widths.map((width, index) => (
              <col key={index} style={{ width: width + '%' }} />
            ))}
          </colgroup>
        )}
        {children}
      </table>
    </div>
  )
}
