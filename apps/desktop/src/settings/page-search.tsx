/**
 * The search at the top of a settings page: while it holds text, the page's rows give way to the
 * hits, grouped under the sub-page each lives on; picking one clears the search and opens that
 * sub-page. Escape clears the text first, then leaves the field.
 */

import { IconSearch } from '@tabler/icons-react'
import { useMemo, useState, type KeyboardEvent, type ReactNode } from 'react'

import { useServices } from '../app/services'
import { useCommands } from '../commands/commands'
import { Codicon } from '../ui/icon'
import { rankEntries, type SearchEntry } from './search'
import { settingsRoute, type SettingsTab } from './tabs'
import './page-search.css'

type Shell = 'portal' | 'classic'

export interface PageSearch {
  readonly query: string
  readonly setQuery: (next: string) => void
  /** The hits while the field holds text; null when it is empty (the page shows its rows). */
  readonly hits: readonly SearchEntry[] | null
}

export const usePageSearch = (entries: readonly SearchEntry[]): PageSearch => {
  const [query, setQuery] = useState('')
  const searching = query.trim() !== ''
  const hits = useMemo(() => (searching ? rankEntries(entries, query) : null), [entries, query, searching])
  return { query, setQuery, hits }
}

export const PageSearchField = ({
  search,
  placeholder,
  shell,
}: {
  readonly search: PageSearch
  readonly placeholder: string
  readonly shell: Shell
}) => {
  const { t } = useServices()
  const onKey = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key !== 'Escape') return
    event.preventDefault()
    event.stopPropagation()
    if (search.query === '') event.currentTarget.blur()
    else search.setQuery('')
  }
  return (
    <div className="s-search-wrap">
      <label className="s-search-box">
        {shell === 'portal' ? <IconSearch aria-hidden size={16} /> : <IconSearch size={16} />}
        <input
          aria-label={placeholder}
          onChange={event => search.setQuery(event.target.value)}
          onKeyDown={onKey}
          placeholder={placeholder}
          type="text"
          value={search.query}
        />
        {search.query !== '' && (
          <button
            aria-label={t.t('ui.search.clear')}
            className="s-search-clear"
            onClick={() => search.setQuery('')}
            type="button"
          >
            <Codicon name="close" />
          </button>
        )}
      </label>
    </div>
  )
}

const group = (hits: readonly SearchEntry[]): [string, SearchEntry[]][] => {
  const groups = new Map<string, SearchEntry[]>()
  for (const hit of hits) {
    const list = groups.get(hit.context)
    if (list === undefined) groups.set(hit.context, [hit])
    else list.push(hit)
  }
  return [...groups.entries()]
}

const Empty = ({ query }: { readonly query: string }) => {
  const { t } = useServices()
  const { context } = useCommands()
  return (
    <div className="s-search-empty">
      <IconSearch size={20} />
      <p>{t.t('settings.search.noResults', { query })}</p>
      <button className="s-search-all" onClick={context.togglePalette} type="button">
        <Codicon name="search" />
        {t.t('settings.search.searchAll')}
      </button>
    </div>
  )
}

export const PageSearchResults = ({
  search,
  hits,
  tab,
  shell,
}: {
  readonly search: PageSearch
  readonly hits: readonly SearchEntry[]
  readonly tab: SettingsTab
  readonly shell: Shell
}) => {
  const { navigate } = useServices()
  const groups = useMemo(() => group(hits), [hits])
  if (groups.length === 0) return <Empty query={search.query} />
  return (
    <div className="s-search-results">
      {groups.map(([heading, entries]) => (
        <section aria-label={heading} className="s-search-group" key={heading}>
          <h3>{heading}</h3>
          <div className="s-search-hits">
            {entries.map(entry => {
              const Icon = entry.page === null || typeof entry.page.icon === 'string' ? null : entry.page.icon
              return (
                <button
                  className="s-search-hit"
                  key={entry.id}
                  onClick={() => {
                    search.setQuery('')
                    navigate(settingsRoute(tab, entry.page?.id ?? null))
                  }}
                  type="button"
                >
                  {Icon !== null &&
                    (shell === 'portal' ? <Icon aria-hidden size={16} /> : <Icon size={16} />)}
                  <span className="s-search-hit-copy">
                    <span className="s-search-hit-label">{entry.label}</span>
                    {entry.description !== '' && (
                      <span className="s-search-hit-desc">{entry.description}</span>
                    )}
                  </span>
                </button>
              )
            })}
          </div>
        </section>
      ))}
    </div>
  )
}

/** The page's rows, or the hits in their place while the search holds text. */
export const Searchable = ({
  search,
  tab,
  shell,
  children,
}: {
  readonly search: PageSearch
  readonly tab: SettingsTab
  readonly shell: Shell
  readonly children: ReactNode
}) =>
  search.hits === null ? (
    children
  ) : (
    <PageSearchResults hits={search.hits} search={search} shell={shell} tab={tab} />
  )
