/** One index, Classic's two independently paginated collections and Portal's
 * three short sections. Tab names are part of the original route contract. */
import { useCallback, useDeferredValue, useEffect, useMemo, useState } from 'react'
import type { PageProps } from '../app/pages'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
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
const classicLabels = {
  all: 'artifacts.tabAll',
  image: 'artifacts.tabImages',
  file: 'artifacts.tabFiles',
  link: 'artifacts.tabLinks',
} as const

const Grid = ({
  items,
  open,
}: {
  readonly items: readonly LibraryItem[]
  readonly open: (item: LibraryItem) => void
}) => {
  const services = useServices()
  const { t } = services
  return (
    <div className="library-grid">
      {items.map(item => (
        <article key={item.key} data-tour="artifact-card">
          <button className="library-tile" type="button" onClick={() => open(item)}>
            <div>
              <Picture item={item} />
            </div>
            <strong>{item.label}</strong>
            {t.shell === 'portal' && (
              <small>
                {item.title} · {formatTime(t.locale, item)}
              </small>
            )}
          </button>
          {t.shell === 'classic' && (
            <>
              <span>{item.value.startsWith('data:') ? item.label : item.value}</span>
              <button type="button" onClick={() => openChat(services, item)} title={item.title}>
                <Codicon name="comment" />
                <span>{item.title}</span>
              </button>
            </>
          )}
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
  const portal = t.shell === 'portal'
  const title = portal
    ? t.t('features.library.columns.name')
    : t.t(
        kind === 'link'
          ? 'artifacts.colTitleLink'
          : kind === 'file'
            ? 'artifacts.colTitleFile'
            : 'artifacts.colTitleDefault',
      )
  const location = t.t(
    kind === 'link'
      ? 'artifacts.colLocationLink'
      : kind === 'file'
        ? 'artifacts.colLocationFile'
        : 'artifacts.colLocationDefault',
  )
  return (
    <table className="library-table">
      <thead>
        <tr>
          <th>{title}</th>
          <th>{location}</th>
          <th>{t.t(portal ? 'features.library.columns.chat' : 'artifacts.colSession')}</th>
        </tr>
      </thead>
      <tbody>
        {items.map(item => (
          <tr key={item.key} data-kind={item.kind}>
            <td>
              <button type="button" title={item.label} onClick={() => open(item)}>
                <Codicon name={item.kind === 'link' ? 'link' : 'file-text'} />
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
                {portal && <small>{formatTime(t.locale, item)}</small>}
              </button>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

const Collection = ({
  items,
  kind,
  short,
  choose,
  open,
}: {
  readonly items: readonly LibraryItem[]
  readonly kind: Tab
  readonly short: boolean
  readonly choose: (kind: Tab) => void
  readonly open: (item: LibraryItem) => void
}) => {
  const { t } = useServices()
  const image = kind === 'image'
  const size = short ? (image ? 4 : 6) : image ? 24 : 100
  const [requested, setPage] = useState(1)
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
          <button type="button" onClick={() => choose(kind)}>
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
                aria-label={t.t(t.shell === 'portal' ? 'features.library.page' : 'artifacts.goToPage', {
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
  const portal = t.shell === 'portal'
  const listed = useStore(profiles.state, state => state.value)
  const { busy, errors, rows, updated } = useStore(library.state)
  const [queries, setQueries] = useState<Record<Tab, string>>({ all: '', image: '', file: '', link: '' })
  const [preview, select] = useState<string | null>(null)
  const tab = tabs.find(key => key === query['tab']) ?? 'all'
  const bucket = portal ? tab : 'all'
  const search = queries[bucket]
  const needle = useDeferredValue(search.trim().toLowerCase())
  const choose = (kind: Tab) => navigate({ kind: 'page', page: 'artifacts', query: { ...query, tab: kind } })
  const refresh = useCallback(() => {
    const names = new Set([backends.home(), ...(listed?.profiles.map(p => p.name) ?? [])])
    void library.refresh([...names], clock)
  }, [backends, clock, listed, library])
  useEffect(() => {
    refresh()
    const key = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && !event.shiftKey && event.key.toLowerCase() === 'r') {
        event.preventDefault()
        refresh()
      }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [refresh])
  const all = useMemo(() => (portal ? distinct(rows) : rows), [portal, rows])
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
  const inline = portal && !!item && (item.kind === 'image' || /\.(?:markdown|md)$/i.test(item.label))
  const open = (row: LibraryItem) => {
    if (row.kind === 'link') void openWeb(services, row)
    else select(row.key)
  }
  const short = portal && tab === 'all'
  const sections: readonly Tab[] =
    tab !== 'all' ? [tab] : portal ? ['image', 'file', 'link'] : ['image', 'all']
  const searchLabel = t.t(portal ? `features.library.search.${tab}` : 'artifacts.search')
  const loading = busy || updated === null
  const reloadLabel = t.t(
    portal
      ? loading
        ? 'features.library.refreshing'
        : 'features.library.refresh'
      : loading
        ? 'artifacts.refreshing'
        : 'artifacts.refresh',
  )
  return (
    <div className="library-page">
      <div className="library-content" hidden={inline}>
        <header>
          <h1>{t.t('sidebar.nav.artifacts')}</h1>
          {portal && (
            <span>
              {t.t('features.library.summary', {
                items: all.length,
                time:
                  updated === null
                    ? ''
                    : new Date(updated).toLocaleTimeString(t.locale, { hour: '2-digit', minute: '2-digit' }),
              })}
            </span>
          )}
          <button type="button" aria-label={reloadLabel} disabled={loading} onClick={refresh}>
            <Codicon name="refresh" />
            {portal && reloadLabel}
          </button>
        </header>
        {portal && <p>{t.t('features.pageFrame.libraryDescription')}</p>}
        <div className="library-filter">
          <div role="tablist" aria-label={t.t('sidebar.nav.artifacts')}>
            {tabs.map(kind => (
              <button
                key={kind}
                type="button"
                role="tab"
                aria-label={portal ? t.t(`features.library.tabs.${kind}`) + ', ' + counts[kind] : undefined}
                aria-selected={kind === tab}
                onClick={() => choose(kind)}
              >
                {t.t(portal ? `features.library.tabs.${kind}` : classicLabels[kind])}
                {portal && <small>{counts[kind]}</small>}
              </button>
            ))}
          </div>
          <label>
            <Codicon name="search" />
            <input
              type="search"
              value={search}
              placeholder={searchLabel}
              aria-label={searchLabel}
              onChange={event => setQueries({ ...queries, [bucket]: event.currentTarget.value })}
            />
          </label>
        </div>
        {loading && <p role="status">{t.t('artifacts.indexing')}</p>}
        {errors.length > 0 && (
          <div role="alert">
            <span title={errors.join('\n')}>
              {t.t(portal ? 'features.library.errorTitle' : 'artifacts.failedLoad')}
            </span>
            <button type="button" onClick={refresh}>
              {t.t('features.library.retry')}
            </button>
          </div>
        )}
        {!visible.length && !loading && (
          <section className="library-empty">
            <Codicon name={needle ? 'search' : 'files'} size="28px" />
            <h2>
              {t.t(
                needle
                  ? 'features.library.noMatchesTitle'
                  : portal
                    ? 'features.library.emptyTitle'
                    : 'artifacts.noArtifactsTitle',
              )}
            </h2>
            <p>
              {t.t(
                needle
                  ? 'features.library.noMatchesDescription'
                  : portal
                    ? 'features.library.emptyDescription'
                    : 'artifacts.noArtifactsDesc',
                { query: search },
              )}
            </p>
          </section>
        )}
        {sections.map(kind => (
          <Collection
            key={tab + '-' + kind + '-' + needle}
            kind={kind}
            short={short}
            choose={choose}
            open={open}
            items={visible.filter(row => (kind === 'all' ? row.kind !== 'image' : row.kind === kind))}
          />
        ))}
      </div>
      {item && (
        <ItemPreview
          inline={inline}
          item={item}
          images={visible.filter(row => row.kind === 'image')}
          select={select}
        />
      )}
    </div>
  )
}
