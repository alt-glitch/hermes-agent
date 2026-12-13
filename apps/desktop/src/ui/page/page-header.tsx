/**
 * The redesign's one page header (main `redesign/page-header.tsx`): every routed page with a title
 * renders it, so the H1, its description, the actions and the tab bar sit at the same place on every
 * page. Geometry is token-driven (`--portal-page-*`); the page's own column rules place it.
 */

import { useEffect, useState, type ComponentProps, type ReactNode } from 'react'

import { cn } from '../cn'

interface PageHeaderProps extends Omit<ComponentProps<'header'>, 'title'> {
  readonly title: ReactNode
  /** One line under the H1 (a page's description). */
  readonly description?: ReactNode
  /** The page's trail, 8px above the H1 and inside the page top band. */
  readonly breadcrumb?: ReactNode
  /** A tile before the titles (the agent avatar); it spans the title and description rows. */
  readonly leading?: ReactNode
  /** A small line above the H1. */
  readonly eyebrow?: ReactNode
  /** A chip beside the H1, outside the heading's name. */
  readonly badge?: ReactNode
  /** Controls at the end of the H1 row. */
  readonly actions?: ReactNode
  /** A tab row. With tabs the title block always reserves its full height. */
  readonly tabs?: ReactNode
}

export const PageHeader = ({
  actions,
  badge,
  breadcrumb,
  className,
  description,
  eyebrow,
  leading,
  tabs,
  title,
  ...props
}: PageHeaderProps) => {
  const heading = <h1>{title}</h1>
  return (
    <header
      className={cn('portal-page-header', className)}
      data-breadcrumb={breadcrumb ? '' : undefined}
      data-tabs={tabs ? '' : undefined}
      {...props}
    >
      <div className="portal-page-header-block">
        {breadcrumb}
        <div
          className="portal-page-header-title"
          data-eyebrow={eyebrow ? '' : undefined}
          data-leading={leading ? '' : undefined}
        >
          {leading && <div className="portal-page-header-leading">{leading}</div>}
          {eyebrow && <div className="portal-page-header-eyebrow">{eyebrow}</div>}
          {badge ? (
            <div className="portal-page-header-name">
              {heading}
              {badge}
            </div>
          ) : (
            heading
          )}
          {description && <div className="portal-page-header-description">{description}</div>}
          {actions && <div className="portal-page-header-actions">{actions}</div>}
        </div>
      </div>
      {tabs}
    </header>
  )
}

interface PageStickyBarProps extends Omit<ComponentProps<'div'>, 'title'> {
  /** The compact page name: the bar shows it once the big title has scrolled out of view. */
  readonly title?: ReactNode
  /** The compact name is visible (the page's H1 has left the top of its scroller). */
  readonly showTitle?: boolean
  /** A `PageTabs` row (or another one-row control) at the bar's start. */
  readonly tabs?: ReactNode
  /** A second row under the tab row for the current tab's own tools. */
  readonly secondary?: ReactNode
  /** Search, filters and the like, kept reachable while the page scrolls. */
  readonly children?: ReactNode
}

/**
 * The one slim bar a scrolling page keeps at its top (main `PageStickyBar`): the compact page name
 * once the H1 has gone, the tabs, and the search and filter controls. It is opaque and sticks in
 * the page's single scroller. Below the compact width the shell's own navigation toggle stands in
 * for the bar's (portal-shell.tsx).
 */
export const PageStickyBar = ({
  children,
  className,
  secondary,
  showTitle = false,
  tabs,
  title,
  ...props
}: PageStickyBarProps) => (
  <div
    className={cn('portal-page-sticky-bar', className)}
    data-pinned={showTitle ? '' : undefined}
    data-secondary={secondary !== undefined ? '' : undefined}
    data-slot="page-sticky-bar"
    data-title-visible={showTitle ? '' : undefined}
    {...props}
  >
    <div className="portal-page-sticky-row" data-slot="page-sticky-row">
      {/* Only the tab bar pins on tabbed pages; tab-less sticky bars keep the title. */}
      {!tabs && title !== undefined && (
        <span aria-hidden className="portal-page-sticky-name" data-slot="page-sticky-name">
          {title}
        </span>
      )}
      {tabs}
      {children ? <div className="portal-page-sticky-controls">{children}</div> : null}
    </div>
    {secondary !== undefined && (
      <div
        className="portal-page-sticky-row portal-page-sticky-row-secondary"
        data-slot="page-sticky-row-secondary"
      >
        {secondary}
      </div>
    )}
  </div>
)

/** A zero-height marker where the page's title block ends (`usePageStickyTitle` watches it). */
export const PageHeaderSentinel = ({ className, ...props }: ComponentProps<'div'>) => (
  <div
    aria-hidden
    className={cn('portal-page-header-sentinel', className)}
    data-slot="page-header-sentinel"
    {...props}
  />
)

/** Whether an observer entry has the sentinel above the stick line, not merely outside the root. */
const scrolledPast = (entry: IntersectionObserverEntry, root: HTMLElement, inset: number): boolean => {
  const line = entry.rootBounds?.top ?? root.getBoundingClientRect().top + inset
  return !entry.isIntersecting && entry.boundingClientRect.top < line
}

/**
 * Whether the page header sentinel has scrolled past the line the sticky bar sticks at: below its
 * scroller's top padding, re-read when the scroller resizes (main `usePageStickyTitle`).
 */
export const usePageStickyTitle = (root: HTMLElement | null, sentinel: HTMLElement | null): boolean => {
  const [collapsed, setCollapsed] = useState(false)
  useEffect(() => {
    if (!root || !sentinel) return
    let observer: IntersectionObserver | null = null
    let inset: number | null = null
    const observe = () => {
      const next = parseFloat(getComputedStyle(root).paddingTop) || 0
      if (next === inset) return
      inset = next
      observer?.disconnect()
      observer = new IntersectionObserver(
        entries => {
          const last = entries.at(-1)
          if (last) setCollapsed(scrolledPast(last, root, next))
        },
        { root, rootMargin: `${-next}px 0px 0px 0px` },
      )
      observer.observe(sentinel)
    }
    observe()
    const resize = new ResizeObserver(observe)
    resize.observe(root)
    return () => {
      resize.disconnect()
      observer?.disconnect()
      setCollapsed(false)
    }
  }, [root, sentinel])
  return Boolean(root && sentinel && collapsed)
}
