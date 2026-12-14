/**
 * The Connections page's tools row on main's markup (main `connectors/redesign/connections-filter.tsx`
 * ConnectionsToolbar): the search field (`/` focuses it, Escape empties it), Filters (a draft of
 * status and categories, applied with "Show results"), and the page's own add action.
 */

import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react'

import { useServices } from '../../app/services'
import { Button } from '../../ui/button'
import { cn } from '../../ui/cn'
import { Codicon } from '../../ui/icon'
import { Popover, PopoverContent, PopoverTrigger } from '../../ui/popover'
import {
  chipCount,
  countByCategory,
  countByStatus,
  filterCards,
  toggleCategory,
  type AppCard,
  type CardFilter,
  type StatusFilter,
} from './cards'
import { categoryOrder, type ConnectionCategoryId, type InterfaceMode } from './taxonomy'

const editable = (target: EventTarget | null): boolean =>
  target instanceof HTMLElement &&
  (target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName))

export const ConnectionsToolbar = ({
  cards,
  extraAction,
  filter,
  mode,
  onFilterChange,
}: {
  readonly cards: readonly AppCard[]
  readonly extraAction?: ReactNode
  readonly filter: CardFilter
  readonly mode: InterfaceMode
  readonly onFilterChange: (next: CardFilter) => void
}) => {
  const { t } = useServices()
  const input = useRef<HTMLInputElement>(null)
  const titleId = useId()
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState<CardFilter>(filter)
  const [pickerOpen, setPickerOpen] = useState(false)
  const [pickerQuery, setPickerQuery] = useState('')
  const categories = categoryOrder(mode)
  const statusCounts = useMemo(() => countByStatus(cards), [cards])
  const categoryCounts = useMemo(() => countByCategory(cards), [cards])
  const activeCount = chipCount(filter)
  const draftCount = useMemo(
    () => filterCards(cards, { ...draft, query: filter.query }).length,
    [cards, draft, filter.query],
  )
  const placeholder = t.t('features.connections.search.placeholder')
  const name = (category: ConnectionCategoryId) => t.t(`features.connections.categories.${category}.name`)

  // `/` focuses the search unless typing already or a dialog or menu is open; Escape empties it.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey || event.repeat) return
      if (event.key === '/' && !open && !editable(event.target)) {
        if (document.querySelector('[role="dialog"], [role="menu"], [role="listbox"]')) return
        event.preventDefault()
        input.current?.focus()
      } else if (event.key === 'Escape' && document.activeElement === input.current && filter.query) {
        event.preventDefault()
        onFilterChange({ ...filter, query: '' })
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [filter, onFilterChange, open])

  const changeOpen = (next: boolean) => {
    setOpen(next)
    if (next) {
      setDraft(filter)
      setPickerOpen(false)
      setPickerQuery('')
    }
  }
  const status = (value: StatusFilter) =>
    t.t(
      value === 'any'
        ? 'features.connections.filters.all'
        : value === 'connected'
          ? 'features.connections.card.connected'
          : 'features.connections.card.notConnected',
    )
  const needle = pickerQuery.trim().toLowerCase()
  const visible = categories.filter(category => name(category).toLowerCase().includes(needle))
  const selected = draft.categories.map(name)

  return (
    <div className="conn-toolbar-wrap">
      <div className="conn-toolbar">
        <div className="conn-search">
          <Codicon aria-hidden className="conn-search-icon" name="search" />
          <input
            aria-label={placeholder}
            onChange={event => onFilterChange({ ...filter, query: event.target.value })}
            placeholder={placeholder}
            ref={input}
            spellCheck={false}
            type="text"
            value={filter.query}
          />
          {filter.query ? (
            <button
              aria-label={t.t('features.connections.search.clear')}
              className="conn-search-clear"
              onClick={() => {
                onFilterChange({ ...filter, query: '' })
                input.current?.focus()
              }}
              type="button"
            >
              <Codicon aria-hidden name="close" />
            </button>
          ) : (
            <kbd aria-hidden className="conn-keycap">
              /
            </kbd>
          )}
        </div>
        <Popover onOpenChange={changeOpen} open={open}>
          <PopoverTrigger asChild>
            <Button
              aria-expanded={open}
              className={cn('conn-filter-btn', (activeCount > 0 || open) && 'is-active')}
              type="button"
              variant="secondary"
            >
              <Codicon aria-hidden name="filter" />
              <span>{t.t('features.connections.filters.button')}</span>
              {activeCount > 0 ? <span className="conn-filter-count">{activeCount}</span> : null}
            </Button>
          </PopoverTrigger>
          <PopoverContent
            align="start"
            aria-labelledby={titleId}
            className="conn-filter-popover"
            collisionPadding={12}
            sideOffset={8}
            variant="menu"
          >
            <div className="conn-filter-form">
              <div className="conn-filter-head">
                <h2 className="conn-filter-title" id={titleId}>
                  {t.t('features.connections.filters.title')}
                </h2>
                <button
                  className="conn-filter-clear"
                  onClick={() => setDraft({ ...draft, categories: [], status: 'any' })}
                  type="button"
                >
                  {t.t('features.connections.filters.clear')}
                </button>
              </div>
              <section className="conn-filter-section">
                <span className="conn-filter-label">{t.t('features.connections.filters.status')}</span>
                <span className="conn-filter-hint">{t.t('features.connections.filters.chooseOne')}</span>
                <div
                  aria-label={t.t('features.connections.filters.status')}
                  className="conn-status-chips"
                  role="radiogroup"
                >
                  {(['any', 'connected', 'not_connected'] as const).map(value => (
                    <button
                      aria-checked={draft.status === value}
                      className={cn('conn-filter-pill', draft.status === value && 'is-selected')}
                      key={value}
                      onClick={() => setDraft({ ...draft, status: value })}
                      role="radio"
                      type="button"
                    >
                      <span>{status(value)}</span>
                      {value === 'any' ? null : (
                        <span className="conn-filter-count">{statusCounts[value]}</span>
                      )}
                    </button>
                  ))}
                </div>
              </section>
              <section className="conn-filter-section">
                <span className="conn-filter-label">{t.t('features.connections.filters.categories')}</span>
                <button
                  aria-expanded={pickerOpen}
                  aria-haspopup="listbox"
                  className={cn('conn-filter-area-toggle', 'conn-picker-trigger', pickerOpen && 'is-open')}
                  onClick={() => {
                    setPickerOpen(!pickerOpen)
                    setPickerQuery('')
                  }}
                  type="button"
                >
                  <span className="conn-filter-area-value">
                    {selected.length
                      ? selected.join(', ')
                      : t.t('features.connections.filters.allCategories')}
                  </span>
                  <Codicon
                    aria-hidden
                    className={cn('conn-filter-chevron', pickerOpen && 'is-open')}
                    name="chevron-down"
                  />
                </button>
                {pickerOpen ? (
                  <div className="conn-filter-area">
                    <div className="conn-filter-area-search conn-picker-search">
                      <Codicon aria-hidden name="search" />
                      <input
                        aria-label={t.t('features.connections.filters.findCategory')}
                        onChange={event => setPickerQuery(event.target.value)}
                        placeholder={t.t('features.connections.filters.findCategory')}
                        type="text"
                        value={pickerQuery}
                      />
                    </div>
                    <div
                      aria-label={t.t('features.connections.filters.categories')}
                      aria-multiselectable
                      className="conn-filter-area-list conn-picker-list"
                      role="listbox"
                    >
                      <button
                        aria-selected={draft.categories.length === 0}
                        className={cn(
                          'conn-filter-area-option',
                          'conn-picker-row',
                          draft.categories.length === 0 && 'is-selected',
                        )}
                        onClick={() => setDraft({ ...draft, categories: [] })}
                        role="option"
                        type="button"
                      >
                        <span className="conn-filter-area-name conn-picker-row-name">
                          {t.t('features.connections.filters.allCategories')}
                        </span>
                      </button>
                      {visible.map(category => {
                        const on = draft.categories.includes(category)
                        return (
                          <button
                            aria-selected={on}
                            className={cn('conn-filter-area-option', 'conn-picker-row', on && 'is-selected')}
                            key={category}
                            onClick={() =>
                              setDraft({
                                ...draft,
                                categories: toggleCategory(draft.categories, category, categories),
                              })
                            }
                            role="option"
                            type="button"
                          >
                            <span className="conn-filter-area-name conn-picker-row-name">
                              {name(category)}
                            </span>
                            <span className="conn-filter-count">{categoryCounts.get(category) ?? 0}</span>
                          </button>
                        )
                      })}
                    </div>
                  </div>
                ) : null}
              </section>
              <div className="conn-filter-foot">
                <Button
                  className="conn-filter-apply"
                  onClick={() => {
                    onFilterChange({ ...filter, categories: draft.categories, status: draft.status })
                    setOpen(false)
                  }}
                  type="button"
                >
                  {t.t('features.connections.filters.apply')}
                  <span className="conn-filter-count">{draftCount}</span>
                </Button>
              </div>
            </div>
          </PopoverContent>
        </Popover>
        {extraAction ? <div className="conn-toolbar-extra">{extraAction}</div> : null}
      </div>
    </div>
  )
}
