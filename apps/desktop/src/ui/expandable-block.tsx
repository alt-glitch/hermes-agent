/**
 * Main's expandable block (`components/chat/expandable-block.tsx`), a leaf: a tall block shows a
 * 7.5rem preview with a fade and an Expand chevron at the bottom right; expanded, it takes its
 * natural height with Collapse below it. Overflow is measured in ResizeObserver timing only. Main's
 * browser-host sideways fade (`hostHas('sidewaysCodeFences')`) is not the desktop's and is not carried.
 * The chevron is main's: Tabler's under the classic shell (an image to assistive tech, as main's), its
 * Pixelarticons twin under the portal.
 */

import { IconChevronDown } from '@tabler/icons-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'

import { cn } from './cn'
import { PixelIcon, pixelForTabler, useIconShell } from './pixel-icon'

/** Main's threshold: content taller than the 7.5rem (120 px) preview plus a pixel overflows. */
const PREVIEW_PX = 121

const Chevron = ({ up }: { readonly up: boolean }) => {
  const pixel = useIconShell() === 'portal' ? pixelForTabler('ChevronDown') : null
  const className = cn('size-3.5 transition-transform', up && 'rotate-180')
  return pixel === null ? (
    <IconChevronDown className={className} />
  ) : (
    <PixelIcon className={className} name={pixel} />
  )
}

export const ExpandableBlock = ({
  children,
  className,
  expandLabel,
  collapseLabel,
}: {
  readonly children: ReactNode
  readonly className?: string
  readonly expandLabel: string
  readonly collapseLabel: string
}) => {
  const inner = useRef<HTMLDivElement>(null)
  const [expanded, setExpanded] = useState(false)
  const [overflowing, setOverflowing] = useState(false)
  useEffect(() => {
    const element = inner.current
    if (element === null) return undefined
    const observer = new ResizeObserver(() => setOverflowing(element.scrollHeight > PREVIEW_PX))
    observer.observe(element)
    return () => observer.disconnect()
  }, [])
  const label = expanded ? collapseLabel : expandLabel
  return (
    <>
      <div className="relative">
        <div
          className={cn(
            'scrollbar-overlay overflow-y-auto overflow-x-auto',
            expanded ? 'max-h-none' : 'max-h-[7.5rem]',
            className,
          )}
          ref={inner}
        >
          {children}
        </div>
        {overflowing && !expanded && (
          <div
            className="pointer-events-none absolute inset-x-0 bottom-0 flex h-7 justify-end bg-linear-to-t from-[var(--expandable-fade-from,var(--ui-chat-surface-background))] to-transparent"
            data-slot="expandable-bottom-fade"
          >
            <button
              aria-expanded={expanded}
              aria-label={label}
              className="pointer-events-auto flex h-7 w-9 cursor-pointer items-end justify-center pb-1 text-muted-foreground/70 transition-colors hover:text-foreground"
              onClick={() => setExpanded(true)}
              type="button"
            >
              <Chevron up={false} />
            </button>
          </div>
        )}
      </div>
      {overflowing && expanded && (
        <div className="flex justify-end" data-slot="expandable-expanded-toggle">
          <button
            aria-expanded={expanded}
            aria-label={label}
            className="flex h-7 w-9 cursor-pointer items-center justify-center text-muted-foreground/70 transition-colors hover:text-foreground"
            onClick={() => setExpanded(false)}
            type="button"
          >
            <Chevron up />
          </button>
        </div>
      )}
    </>
  )
}
