import { useCallback, useDeferredValue, useEffect, useMemo, useRef, useState } from 'react'
import type { PageProps } from '../app/pages'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { Button } from '../ui/button'
import { EmptyState } from '../ui/empty-state'
import { PageHeader, PageHeaderSentinel, PageStickyBar, usePageStickyTitle } from '../ui/page/page-header'
import { PageTabs } from '../ui/page/page-tabs'
import { PixelIcon } from '../ui/pixel-icon'
import { SearchField } from '../ui/search-field'
import { Codicon } from '../ui/icon'
import { Copy, ItemPreview, openChat, openWeb, Picture } from './item-preview'
import { distinct, type LibraryItem, type Tab } from './library'
import './library.css'

const tabs = ['all', 'image', 'file', 'link'] as const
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
  const [scrollNode, setScrollNode] = useState<HTMLDivElement | null>(null)
  const [sentinelNode, setSentinelNode] = useState<HTMLDivElement | null>(null)
  const stickyPinned = usePageStickyTitle(scrollNode, sentinelNode)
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
  const title = t.t('simplifiedAgents.library')
  useEffect(() => {
    if (!item) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      event.preventDefault()
      close()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })
  const tabItems = tabs.map(kind => ({
    id: kind,
    label: t.t(`features.library.tabs.${kind}`),
    meta: loading && !rows.length ? null : counts[kind],
  }))
  return (
    <section aria-label={title} className="library-page" data-page-surface="">
      <div className="library-stage page-stage" data-scrolls="" hidden={inline} ref={setScrollNode}>
        <PageHeader description={t.t('pageDescriptions.library')} title={title} />
        <PageHeaderSentinel ref={setSentinelNode} />
        <PageStickyBar
          showTitle={stickyPinned}
          tabs={
            <PageTabs
              label={title}
              onChange={id => {
                const kind = tabs.find(key => key === id)
                if (kind) choose(kind)
              }}
              tabs={tabItems}
              value={tab}
            />
          }
          title={title}
        >
          <SearchField
            aria-label={searchLabel}
            containerClassName="library-search"
            escapeClears
            inputRef={input}
            onChange={value => {
              setQueries({ ...queries, [tab]: value })
              setPages({ ...pages, [tab]: 1 })
            }}
            placeholder={searchLabel}
            value={search}
            variant="box"
          />
          <Button
            aria-label={reloadLabel}
            className="library-refresh"
            data-busy={loading || undefined}
            disabled={loading}
            onClick={() => refresh()}
            size="icon"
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
            variant="secondary"
          >
            <PixelIcon name={loading ? 'loader' : 'refresh'} />
          </Button>
        </PageStickyBar>
        {errors.length > 0 && (
          <div role="alert" title={errors.join('\n')}>
            <EmptyState
              action={
                <Button onClick={() => refresh()} variant="secondary">
                  {t.t('features.library.retry')}
                </Button>
              }
              description={t.t('features.library.errorDescription')}
              title={t.t('features.library.errorTitle')}
            />
          </div>
        )}
        {loading && !rows.length ? (
          <p role="status">{t.t('artifacts.indexing')}</p>
        ) : visible.length > 0 ? (
          sections.map(kind => (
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
          ))
        ) : errors.length > 0 ? null : (
          <EmptyState
            description={t.t(
              needle ? 'features.library.noMatchesDescription' : 'features.library.emptyDescription',
              {
                query: search,
              },
            )}
            title={t.t(needle ? 'features.library.noMatchesTitle' : 'features.library.emptyTitle')}
          />
        )}
      </div>
      {item && (
        <ItemPreview
          inline={inline}
          item={item}
          images={visible.filter(row => row.kind === 'image')}
          select={key => (key === null ? close() : select(key))}
        />
      )}
    </section>
  )
}
