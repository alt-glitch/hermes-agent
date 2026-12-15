/**
 * The page shell a tabbed, searchable page draws (main `app/page-search-shell.tsx`, the redesigned
 * single-scroller only: Portal is the one layout). The H1, its description and the page's own
 * actions scroll with the body; one slim sticky bar holds the tabs, the active tab's management
 * actions and, in a second row, the tab's own search and filters, which the tab renders into the
 * bar through `PageStickySecondaryControls` / `PageStickyTabTrailing`.
 */

import './page-search-shell.css'

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ComponentProps,
  type ReactNode,
} from 'react'
import { createPortal } from 'react-dom'

import { cn } from '../cn'
import { PageHeader, PageHeaderSentinel, PageStickyBar, usePageStickyTitle } from './page-header'
import { PageTabs, type PageTab } from './page-tabs'

interface StickySlots {
  readonly node: HTMLElement | null
  readonly secondary: HTMLElement | null
  readonly secondaryEnabled: boolean
  /** The tab row's trailing slot: the active tab's own management actions. */
  readonly tabTrailing: HTMLElement | null
}

const StickySlotsContext = createContext<StickySlots | null>(null)

/** A page's own search and filters in the bar's main row, beside the tabs (in flow without a bar). */
export const PageStickyControls = ({ children }: { readonly children: ReactNode }) => {
  const slot = useContext(StickySlotsContext)
  if (!slot) return <>{children}</>
  return slot.node ? createPortal(children, slot.node) : null
}

/** A tab's own tools in the bar's second row (in flow where the shell has no such row). */
export const PageStickySecondaryControls = ({ children }: { readonly children: ReactNode }) => {
  const slot = useContext(StickySlotsContext)
  if (!slot?.secondaryEnabled) return <>{children}</>
  return slot.secondary ? createPortal(children, slot.secondary) : null
}

/** The active tab's management actions at the end of the tab row (in flow without a bar). */
export const PageStickyTabTrailing = ({ children }: { readonly children: ReactNode }) => {
  const slot = useContext(StickySlotsContext)
  if (!slot?.tabTrailing) return <>{children}</>
  return createPortal(children, slot.tabTrailing)
}

/** Whether the shell's sticky bar carries a second (tab-tools) row. */
export const usePageStickySecondary = (): boolean => useContext(StickySlotsContext)?.secondaryEnabled ?? false

const editable = (target: EventTarget | null): boolean =>
  target instanceof HTMLElement &&
  (target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName))

const OPEN_OVERLAY =
  '[role="menu"], [role="dialog"], [role="alertdialog"], [role="listbox"], [aria-modal="true"]'

interface PageSearchShellProps extends Omit<ComponentProps<'section'>, 'children'> {
  readonly children: ReactNode
  readonly pageTitle: string
  readonly pageDescription?: ReactNode
  /** The header's own actions on the H1 row (an inventory's agent scope). */
  readonly pageActions?: ReactNode
  readonly tabs?: readonly PageTab[]
  readonly activeTab?: string
  readonly onTabChange?: (id: string) => void
  /** Passing it mounts the bar's second row; the tab portals its tools into it. */
  readonly secondaryAction?: ReactNode
  /** A control at the end of the bar's main row, after the page's own controls (an inventory's agent). */
  readonly searchTrailingAction?: ReactNode
  /** The page's own search field (main's header search): it lives in the bar's main row. */
  readonly search?: ReactNode
}

export const PageSearchShell = ({
  activeTab,
  children,
  className,
  onTabChange,
  pageActions,
  pageDescription,
  pageTitle,
  search,
  searchTrailingAction,
  secondaryAction,
  tabs,
  ...props
}: PageSearchShellProps) => {
  const [scrollNode, setScrollNode] = useState<HTMLDivElement | null>(null)
  const [sentinelNode, setSentinelNode] = useState<HTMLDivElement | null>(null)
  const [stickySlot, setStickySlot] = useState<HTMLElement | null>(null)
  const [secondarySlot, setSecondarySlot] = useState<HTMLElement | null>(null)
  const [tabTrailingSlot, setTabTrailingSlot] = useState<HTMLElement | null>(null)
  const titleCollapsed = usePageStickyTitle(scrollNode, sentinelNode)
  const showStickyBar = Boolean(tabs?.length) || secondaryAction !== undefined || Boolean(search)
  const showSecondary = showStickyBar && secondaryAction !== undefined

  // Switching tabs while pinned keeps the bar pinned and starts the new tab at its top.
  const changeTab = useCallback(
    (id: string) => {
      onTabChange?.(id)
      if (titleCollapsed && scrollNode && sentinelNode) scrollNode.scrollTo({ top: sentinelNode.offsetTop })
    },
    [onTabChange, scrollNode, sentinelNode, titleCollapsed],
  )

  // `/` focuses the bar's search field unless typing already or a menu or dialog is open.
  useEffect(() => {
    if (!showStickyBar || !scrollNode) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== '/' || event.defaultPrevented || event.repeat) return
      if (event.metaKey || event.ctrlKey || event.altKey) return
      if (editable(event.target) || document.querySelector(OPEN_OVERLAY) !== null) return
      const input = scrollNode.querySelector<HTMLInputElement>(
        '[data-slot="page-sticky-bar"] input[type="search"], [data-slot="page-sticky-bar"] [data-slot="search-field"] input',
      )
      if (input) {
        event.preventDefault()
        input.focus()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [scrollNode, showStickyBar])

  const tabStrip = tabs?.length ? (
    <PageTabs label={pageTitle} onChange={changeTab} tabs={tabs} value={activeTab ?? tabs[0]?.id ?? ''} />
  ) : null
  const slots: StickySlots | null = showStickyBar
    ? {
        node: stickySlot,
        secondary: showSecondary ? secondarySlot : null,
        secondaryEnabled: showSecondary,
        tabTrailing: tabTrailingSlot,
      }
    : null

  return (
    <section
      {...props}
      className={cn(
        'page-redesigned page-single-scroll flex h-full min-w-0 flex-col overflow-hidden bg-(--ui-chat-surface-background)',
        className,
      )}
      data-page-surface
    >
      <div className="page-scroll" data-slot="page-scroll" ref={setScrollNode}>
        <PageHeader
          actions={pageActions}
          className="page-header"
          description={pageDescription}
          title={pageTitle}
        />
        {showStickyBar ? (
          <>
            <PageHeaderSentinel ref={setSentinelNode} />
            <PageStickyBar
              secondary={
                showSecondary ? (
                  <div className="portal-page-sticky-controls portal-page-sticky-controls-secondary">
                    <div className="page-sticky-slot" ref={setSecondarySlot} />
                    {secondaryAction}
                  </div>
                ) : undefined
              }
              showTitle={titleCollapsed}
              tabs={tabStrip}
              title={pageTitle}
            >
              <div className="page-sticky-slot" ref={setStickySlot} />
              {search && <div className="page-header-search">{search}</div>}
              {searchTrailingAction}
              <div
                className="page-sticky-tab-actions"
                data-slot="page-sticky-row-tab-trailing"
                ref={setTabTrailingSlot}
              />
            </PageStickyBar>
          </>
        ) : null}
        <StickySlotsContext.Provider value={slots}>
          <div className="page-search-body">{children}</div>
        </StickySlotsContext.Provider>
      </div>
    </section>
  )
}
