/**
 * The page tab bar (main `redesign/page-header.tsx` PageTabs): natural-width tabs 24px apart over a
 * hairline with a sliding 2px underline, a count after each label, and a More menu when narrow.
 * Arrow keys, Home and End move and select (WAI-ARIA automatic tabs).
 */

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
} from 'react'

import { useServices } from '../../app/services'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '../dropdown-menu'
import { Codicon } from '../icon'
import { CountSkeleton } from '../skeleton'

export interface PageTab {
  readonly id: string
  readonly label: string
  /** A count after the label: `null` while it loads (a reserved placeholder), `undefined` for none. */
  readonly meta?: number | string | null
}

const STEP: Readonly<Record<string, (index: number, count: number) => number>> = {
  ArrowRight: (index, count) => (index + 1) % count,
  ArrowLeft: (index, count) => (index - 1 + count) % count,
  Home: () => 0,
  End: (_index, count) => count - 1,
}

const MIRRORED: Readonly<Record<string, string>> = { ArrowLeft: 'ArrowRight', ArrowRight: 'ArrowLeft' }

const MORE_RESERVE_PX = 84
const TAB_GAP_PX = 24

const compact = new Intl.NumberFormat(undefined, { notation: 'compact' })

/** A count beside a tab label: a pulsing chip while it loads, compact numbers, strings as they are. */
export const tabMetaContent = (meta: number | string | null) =>
  meta === null ? <CountSkeleton /> : typeof meta === 'number' ? compact.format(meta) : meta

/** Which tabs stay in the row when space is tight; the selected tab always stays. */
const partitionVisibleTabs = (
  tabs: readonly PageTab[],
  selectedId: string,
  widths: readonly number[],
  availableWidth: number,
): { overflow: PageTab[]; visible: PageTab[] } => {
  if (tabs.length <= 2 || availableWidth <= 0 || widths.length !== tabs.length)
    return { overflow: [], visible: [...tabs] }
  const total = widths.reduce((sum, width, index) => sum + width + (index > 0 ? TAB_GAP_PX : 0), 0)
  if (total <= availableWidth) return { overflow: [], visible: [...tabs] }
  const budget = Math.max(0, availableWidth - MORE_RESERVE_PX)
  const selectedIndex = Math.max(
    0,
    tabs.findIndex(tab => tab.id === selectedId),
  )
  const chosen = new Set<number>([selectedIndex])
  let used = widths[selectedIndex] ?? 0
  for (let index = 0; index < tabs.length; index += 1) {
    if (chosen.has(index)) continue
    const needed = (widths[index] ?? 0) + TAB_GAP_PX
    if (used + needed <= budget) {
      chosen.add(index)
      used += needed
    }
  }
  return {
    visible: tabs.filter((_tab, index) => chosen.has(index)),
    overflow: tabs.filter((_tab, index) => !chosen.has(index)),
  }
}

/** The underline's place, as the custom properties portal-page-header.css reads. */
const indicatorStyle = (shown: { left: number; width: number }): CSSProperties =>
  Object.fromEntries([
    ['--tab-indicator-left', `${shown.left}px`],
    ['--tab-indicator-width', `${shown.width}px`],
  ])

export const PageTabs = ({
  label,
  onChange,
  tabs,
  value,
  variant = 'underline',
}: {
  /** The tab list's accessible name. */
  readonly label: string
  /** `underline`: tabs over a hairline rail. `segmented`: one filled track. */
  readonly variant?: 'segmented' | 'underline'
  readonly tabs: readonly PageTab[]
  readonly value: string
  readonly onChange: (id: string) => void
}) => {
  const { t } = useServices()
  const containerRef = useRef<HTMLDivElement>(null)
  const listRef = useRef<HTMLDivElement>(null)
  const [widths, setWidths] = useState<readonly number[]>([])
  const [availableWidth, setAvailableWidth] = useState(0)
  const [moreOpen, setMoreOpen] = useState(false)
  const [indicator, setIndicator] = useState<{ left: number; width: number } | null>(null)

  const { visible, overflow } = useMemo(
    () =>
      variant === 'underline'
        ? partitionVisibleTabs(tabs, value, widths, availableWidth)
        : { overflow: [], visible: [...tabs] },
    [availableWidth, tabs, value, variant, widths],
  )

  const measure = useCallback(() => {
    const list = listRef.current
    const container = containerRef.current
    if (!list || !container || variant !== 'underline') return
    const buttons = [...list.querySelectorAll<HTMLButtonElement>('[role="tab"]')]
    if (buttons.length === tabs.length) {
      const measured = buttons.map(button => button.offsetWidth)
      setWidths(previous => (previous.join(',') === measured.join(',') ? previous : measured))
    }
    // The parent sticky row's budget, not this content-sized child, so moving tabs into More
    // cannot shrink the measure in a loop.
    const host = container.parentElement
    const nextWidth = host ? host.clientWidth : container.clientWidth
    if (nextWidth > 0) setAvailableWidth(nextWidth)
    const active = buttons.find(button => button.getAttribute('aria-selected') === 'true')
    setIndicator(previous =>
      active && active.offsetWidth > 0
        ? previous && previous.left === active.offsetLeft && previous.width === active.offsetWidth
          ? previous
          : { left: active.offsetLeft, width: active.offsetWidth }
        : null,
    )
  }, [tabs.length, variant])

  const signature = tabs.map(tab => `${tab.id}\0${tab.label}\0${tab.meta ?? ''}`).join('\n')
  useLayoutEffect(() => {
    measure()
  }, [measure, signature, value, visible.length])

  useEffect(() => {
    const target = containerRef.current?.parentElement ?? containerRef.current
    if (!target) return
    const observer = new ResizeObserver(measure)
    observer.observe(target)
    return () => observer.disconnect()
  }, [measure])

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.metaKey || event.ctrlKey || event.altKey) return
    const rtl = getComputedStyle(event.currentTarget).direction === 'rtl'
    const step = STEP[(rtl && MIRRORED[event.key]) || event.key]
    const current = tabs.findIndex(tab => tab.id === value)
    if (!step || current < 0) return
    event.preventDefault()
    const nextTab = tabs[step(current, tabs.length)]
    if (!nextTab) return
    onChange(nextTab.id)
    const focusNext = () =>
      listRef.current
        ?.querySelector<HTMLButtonElement>(`[role="tab"][data-tab-id="${CSS.escape(nextTab.id)}"]`)
        ?.focus()
    if (visible.some(tab => tab.id === nextTab.id)) focusNext()
    else requestAnimationFrame(focusNext)
  }

  return (
    <div className="portal-page-tabs" data-tour="page-tabs" data-variant={variant} ref={containerRef}>
      <div
        aria-label={label}
        className="portal-page-tabs-list"
        onKeyDown={onKeyDown}
        ref={listRef}
        role="tablist"
      >
        {visible.map(tab => {
          const selected = tab.id === value
          const countLabel =
            typeof tab.meta === 'number' || typeof tab.meta === 'string'
              ? `${tab.label}, ${tab.meta}`
              : undefined
          return (
            <button
              aria-label={countLabel}
              aria-selected={selected}
              data-tab-id={tab.id}
              data-tour={`tab-${tab.id}`}
              key={tab.id}
              onClick={event => {
                event.currentTarget.scrollIntoView({ block: 'nearest', inline: 'nearest' })
                onChange(tab.id)
              }}
              role="tab"
              tabIndex={selected ? 0 : -1}
              type="button"
            >
              <span className="portal-page-tab-content">
                <span className="portal-page-tab-label">{tab.label}</span>
                {tab.meta !== undefined && (
                  <span aria-hidden className="portal-page-tab-count">
                    {tabMetaContent(tab.meta)}
                  </span>
                )}
              </span>
            </button>
          )
        })}
        {variant === 'underline' && indicator && (
          <span
            aria-hidden
            className="portal-page-tabs-indicator"
            data-slot="page-tabs-indicator"
            style={indicatorStyle(indicator)}
          />
        )}
      </div>
      {overflow.length > 0 && (
        <DropdownMenu onOpenChange={setMoreOpen} open={moreOpen}>
          <DropdownMenuTrigger asChild>
            <button
              aria-expanded={moreOpen}
              aria-label={t.t('catalog.more')}
              className="portal-page-tabs-more"
              data-slot="page-tabs-more"
              type="button"
            >
              <span>{t.t('catalog.more')}</span>
              <Codicon className="size-3.5" name="chevron-down" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="portal-page-tabs-more-menu">
            {overflow.map(tab => (
              <DropdownMenuItem
                key={tab.id}
                onSelect={() => {
                  onChange(tab.id)
                  setMoreOpen(false)
                }}
              >
                <span>{tab.label}</span>
                {tab.meta !== undefined && (
                  <span className="ms-auto portal-page-tab-count">{tabMetaContent(tab.meta)}</span>
                )}
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      )}
    </div>
  )
}
