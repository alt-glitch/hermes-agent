import {
  useCallback,
  useDeferredValue,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react'
import type { PageProps } from '../app/pages'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { OverlayFrame } from '../overlay/frame'
import { EmptyState, PageHeader } from '../overlay/panel'
import { Codicon } from '../ui/icon'
import { Copy, ItemPreview, openChat, openWeb, Picture } from './item-preview'
import { distinct, type LibraryItem, type Tab } from './library'
import './library.css'

const tabs = ['all', 'image', 'file', 'link'] as const
const moveTab = (event: ReactKeyboardEvent<HTMLDivElement>) => {
  if (event.ctrlKey || event.altKey || event.metaKey) return
  const list = event.currentTarget
  const buttons = [...list.querySelectorAll<HTMLButtonElement>('[role=tab]')]
  const current = buttons.findIndex(button => button === event.target)
  if (current < 0) return
  const step = getComputedStyle(list).direction === 'rtl' ? -1 : 1
  const positions: Record<string, number> = {
    Home: 0,
    End: buttons.length - 1,
    ArrowLeft: (current + buttons.length - step) % buttons.length,
    ArrowRight: (current + buttons.length + step) % buttons.length,
  }
  const next = positions[event.key]
  if (next === undefined) return
  event.preventDefault()
  buttons[next]?.focus()
  buttons[next]?.click()
}

const formatTime = (locale: string, item: LibraryItem) =>
  new Date(item.at * 1000).toLocaleString(locale, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
const Grid = ({
  items,
  open,
}: {
  readonly items: readonly LibraryItem[]
  readonly open: (item: LibraryItem) => void
}) => {
  const { t } = useServices()
  return (
    <div className="library-grid">
      {items.map(item => (
        <article key={item.key} data-tour="artifact-card">
          <button className="library-tile" type="button" onClick={() => open(item)}>
            <div>
              <Picture item={item} />
            </div>
            <strong>{item.label}</strong>
            <small>
              {item.title} · {formatTime(t.locale, item)}
            </small>
          </button>
        </article>
      ))}
    </div>
  )
}

const Table = ({
  items,
  kind,
  open,
}: {
  readonly items: readonly LibraryItem[]
  readonly kind: Tab
  readonly open: (item: LibraryItem) => void
}) => {
  const services = useServices()
  const { t } = services
  const location = t.t(kind === 'link' ? 'artifacts.colLocationLink' : 'artifacts.colLocationFile')
  return (
    <div className="library-table-wrap">
      <table className="library-table">
        <thead>
          <tr>
            <th aria-label={t.t('features.library.columns.name')} />
            <th>{t.t('features.library.columns.name')}</th>
            <th>{location}</th>
            <th>{t.t('features.library.columns.chat')}</th>
          </tr>
        </thead>
        <tbody>
          {items.map(item => (
            <tr key={item.key} data-kind={item.kind}>
              <td>
                <span className="library-tag">
                  {item.kind === 'link' ? 'link' : (/\.([a-z0-9]{1,5})$/i.exec(item.label)?.[1] ?? item.kind)}
                </span>
              </td>
              <td>
                <button type="button" title={item.label} onClick={() => open(item)}>
                  <span>{item.label}</span>
                </button>
              </td>
              <td>
                <div>
                  <button type="button" title={item.value} onClick={() => open(item)}>
                    <span>{item.value}</span>
                  </button>
                  <Copy item={item} />
                </div>
              </td>
              <td>
                <button type="button" title={item.title} onClick={() => openChat(services, item)}>
                  <span>{item.title}</span>
                  <small>{formatTime(t.locale, item)}</small>
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

const Collection = ({
  items,
  kind,
  short,
  requested,
  setPage,
  choose,
  open,
}: {
  readonly items: readonly LibraryItem[]
  readonly kind: Tab
  readonly short: boolean
  readonly requested: number
  readonly setPage: (page: number) => void
  readonly choose: (kind: Tab) => void
  readonly open: (item: LibraryItem) => void
}) => {
  const { t } = useServices()
  const image = kind === 'image'
  const size = short ? (image ? 4 : 6) : image ? 24 : 100
  const pages = Math.ceil(items.length / size)
  const page = Math.min(pages, requested)
  const start = (page - 1) * size
  const rows = items.slice(start, start + size)
  const label = t.t(`features.library.tabs.${kind}`)
  if (!items.length) return null
  return (
    <section data-collection={kind}>
      {short && (
        <header>
          <h2>
            {label} <small>{items.length}</small>
          </h2>
          <button
            type="button"
            aria-label={[t.t('features.library.viewAll'), label].join(': ')}
            onClick={() => choose(kind)}
          >
            {t.t('features.library.viewAll')}
            <Codicon name="chevron-right" />
          </button>
        </header>
      )}
      {image ? <Grid items={rows} open={open} /> : <Table items={rows} kind={kind} open={open} />}
      {!short && pages > 1 && (
        <nav aria-label={t.t('features.library.pages')}>
          <span>
            {t.t('features.library.range', {
              tab: kind,
              start: start + 1,
              end: start + rows.length,
              total: items.length,
            })}
          </span>
          <button
            type="button"
            aria-label={t.t('features.library.previousPage')}
            disabled={page === 1}
            onClick={() => setPage(page - 1)}
          >
            <Codicon name="chevron-left" />
          </button>
          {Array.from({ length: pages }, (_, i) => i + 1).map(n => {
            const distance = Math.abs(n - page)
            if (n !== 1 && n !== pages && distance > 2) return distance === 3 ? <span key={n}>…</span> : null
            return (
              <button
                key={n}
                type="button"
                aria-current={n === page ? 'page' : undefined}
                aria-label={t.t('features.library.page', {
                  itemLabel: label,
                  page: n,
                })}
                onClick={() => setPage(n)}
              >
                {n}
              </button>
            )
          })}
          <button
            type="button"
            aria-label={t.t('features.library.nextPage')}
            disabled={page === pages}
            onClick={() => setPage(page + 1)}
          >
            <Codicon name="chevron-right" />
          </button>
        </nav>
      )}
    </section>
  )
}

export const ArtifactsPage = ({ query }: PageProps) => {
  const services = useServices()
  const {
    backends,
    clock,
    profiles,
    navigate,
    t,
    workspace: { library },
  } = services
  const [pages, setPages] = useState<Record<Tab, number>>({ all: 1, image: 1, file: 1, link: 1 })
  const opener = useRef<HTMLElement | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const listed = useStore(profiles.state, state => state.value)
  const { busy, errors, rows, updated } = useStore(library.state)
  const [queries, setQueries] = useState<Record<Tab, string>>({ all: '', image: '', file: '', link: '' })
  const [preview, select] = useState<string | null>(null)
  const tab = tabs.find(key => key === query['tab']) ?? 'all'
  const search = queries[tab]
  const needle = useDeferredValue(search.trim().toLowerCase())
  const choose = (kind: Tab) => navigate({ kind: 'page', page: 'artifacts', query: { ...query, tab: kind } })
  const refresh = useCallback(
    (reason?: 'focus') => {
      const names = new Set([backends.home(), ...(listed?.profiles.map(p => p.name) ?? [])])
      void library.refresh([...names], clock, reason)
    },
    [backends, clock, listed, library],
  )
  useEffect(() => {
    refresh()
    const key = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && !event.shiftKey && event.key.toLowerCase() === 'r') {
        event.preventDefault()
        refresh()
      }
    }
    const focus = () => refresh('focus')
    window.addEventListener('focus', focus)
    window.addEventListener('keydown', key)
    return () => {
      window.removeEventListener('focus', focus)
      window.removeEventListener('keydown', key)
    }
  }, [refresh])
  const all = useMemo(() => distinct(rows), [rows])
  const counts = useMemo(() => {
    const byKind = { all: all.length, image: 0, file: 0, link: 0 }
    for (const row of all) byKind[row.kind] += 1
    return byKind
  }, [all])
  const visible = all.filter(
    item =>
      (tab === 'all' || item.kind === tab) &&
      (!needle || [item.label, item.value, item.title].some(text => text.toLowerCase().includes(needle))),
  )
  const item = visible.find(row => row.key === preview)
  const inline = !!item && (item.kind === 'image' || /\.(?:markdown|md)$/i.test(item.label))
  const open = (row: LibraryItem) => {
    if (row.kind === 'link') void openWeb(services, row)
    else {
      opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
      select(row.key)
    }
  }
  const close = () => {
    select(null)
    const target = opener.current
    opener.current = null
    requestAnimationFrame(() => (target?.isConnected ? target : input.current)?.focus())
  }
  useEffect(() => {
    if (preview && !item) close()
  }, [item, preview])
  const short = tab === 'all'
  const sections: readonly Tab[] = tab === 'all' ? ['image', 'file', 'link'] : [tab]
  const searchLabel = t.t(`features.library.search.${tab}`)
  const loading = busy || updated === null
  const reloadLabel = t.t(loading ? 'features.library.refreshing' : 'features.library.refresh')
  const title = t.t('sidebar.nav.artifacts')
  return (
    <OverlayFrame
      hideClose
      closeLabel={t.t('common.close')}
      onClose={item ? close : () => navigate(services.chat.get())}
    >
      <div className="library-page" aria-label={title}>
        <div className="library-content" hidden={inline}>
          <PageHeader title={title} description={t.t('features.pageFrame.libraryDescription')} />
          <div className="library-filter">
            <div role="tablist" aria-label={t.t('sidebar.nav.artifacts')} onKeyDown={moveTab}>
              {tabs.map(kind => (
                <button
                  key={kind}
                  type="button"
                  role="tab"
                  tabIndex={kind === tab ? 0 : -1}
                  aria-label={t.t(`features.library.tabs.${kind}`) + ', ' + counts[kind]}
                  aria-selected={kind === tab}
                  onClick={() => choose(kind)}
                >
                  {t.t(`features.library.tabs.${kind}`)}
                  <small>{counts[kind]}</small>
                </button>
              ))}
            </div>
            <label>
              <Codicon name="search" />
              <input
                ref={input}
                type="search"
                value={search}
                placeholder={searchLabel}
                aria-label={searchLabel}
                onChange={event => {
                  setQueries({ ...queries, [tab]: event.currentTarget.value })
                  setPages({ ...pages, [tab]: 1 })
                }}
              />
            </label>
            <button
              className="library-refresh"
              type="button"
              aria-label={reloadLabel}
              disabled={loading}
              onClick={() => refresh()}
              title={
                updated
                  ? t.t('features.library.summary', {
                      items: all.length,
                      time: new Date(updated).toLocaleTimeString(t.locale, {
                        hour: '2-digit',
                        minute: '2-digit',
                      }),
                    })
                  : reloadLabel
              }
            >
              <Codicon name="refresh" />
            </button>
          </div>
          {loading && !rows.length && <p role="status">{t.t('artifacts.indexing')}</p>}
          {errors.length > 0 && (
            <div role="alert">
              <span title={errors.join('\n')}>{t.t('features.library.errorTitle')}</span>
              <button type="button" onClick={() => refresh()}>
                {t.t('features.library.retry')}
              </button>
            </div>
          )}
          {!visible.length && !loading && !errors.length && (
            <EmptyState
              title={t.t(needle ? 'features.library.noMatchesTitle' : 'features.library.emptyTitle')}
              description={t.t(
                needle ? 'features.library.noMatchesDescription' : 'features.library.emptyDescription',
                { query: search },
              )}
            />
          )}
          {sections.map(kind => (
            <Collection
              key={kind}
              requested={short ? 1 : pages[kind]}
              setPage={page => setPages({ ...pages, [kind]: page })}
              kind={kind}
              short={short}
              choose={choose}
              open={open}
              items={visible.filter(row => row.kind === kind)}
            />
          ))}
        </div>
        {item && (
          <ItemPreview
            inline={inline}
            item={item}
            images={visible.filter(row => row.kind === 'image')}
            select={key => (key === null ? close() : select(key))}
          />
        )}
      </div>
    </OverlayFrame>
  )
}
