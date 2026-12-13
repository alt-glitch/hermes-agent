/**
 * The model menu's search and filter row, as main's Portal picker draws it
 * (`app/shell/model-picker/filter-controls.tsx`): a search field, a Filter button opening a
 * dialog (favorites only, sort, best for), and a provider button opening a menu. Each control
 * describes its applied filter to screen readers. The layers are Radix popovers and menus
 * nested in the picker, so Escape and outside clicks close the topmost one only.
 */

import {
  IconCheck,
  IconChevronDown,
  IconExternalLink,
  IconFilter2,
  IconInfoCircle,
  IconSearch,
} from '@tabler/icons-react'
import { DropdownMenu, Popover } from 'radix-ui'
import { useId, useState, type KeyboardEvent, type RefObject } from 'react'

import { useServices } from '../app/services'
import type { Translator } from '../i18n/load'
import './model-filters.css'

export type ModelSort = 'alphabetical' | 'recent' | 'coding' | 'everyday'

export interface FilterState {
  readonly providerId: string | null
  readonly favoritesOnly: boolean
  readonly sort: ModelSort
}

export const NO_FILTER: FilterState = { providerId: null, favoritesOnly: false, sort: 'alphabetical' }

interface ProviderChoice {
  readonly id: string
  readonly name: string
}

/** Keys the search field keeps; the rest drive the menu (arrows, Enter, Escape, Tab). */
const MENU_KEYS = new Set(['ArrowDown', 'ArrowUp', 'Enter', 'Escape', 'Tab'])

const keepKeys = (event: KeyboardEvent) => {
  if (!MENU_KEYS.has(event.key)) event.stopPropagation()
}

const BENCH_URL = 'https://portal.nousresearch.com/bench'

/** main `providerDisplayName`: a bare lowercase `custom` reads as Custom. */
export const providerName = (name: string): string => (name.trim() === 'custom' ? 'Custom' : name)

const sortLabel = (t: Translator, sort: ModelSort): string =>
  sort === 'recent'
    ? t.t('features.modelPicker.mostRecentlyUsed')
    : sort === 'coding'
      ? t.t('features.modelPicker.codingTasks')
      : sort === 'everyday'
        ? t.t('features.modelPicker.everydayTasks')
        : t.t('features.modelPicker.alphabetical')

/** main `describeTaskFilter`. */
export const describeTaskFilter = (t: Translator, state: FilterState): string => {
  const sorted = state.sort !== 'alphabetical'
  if (state.favoritesOnly)
    return sorted
      ? t.t('features.modelPicker.taskFilterFavoritesAndSort', { sort: sortLabel(t, state.sort) })
      : t.t('features.modelPicker.taskFilterFavorites')
  return sorted
    ? t.t('features.modelPicker.taskFilterSort', { sort: sortLabel(t, state.sort) })
    : t.t('features.modelPicker.taskFilterNone')
}

/** main `describeProviderFilter`. */
const describeProviderFilter = (t: Translator, state: FilterState, providers: readonly ProviderChoice[]) =>
  state.providerId === null
    ? t.t('features.modelPicker.providerFilterAll')
    : t.t('features.modelPicker.providerFilterActive', {
        provider: providerName(providers.find(p => p.id === state.providerId)?.name ?? state.providerId),
      })

const Option = ({
  checked,
  label,
  role,
  onSelect,
}: {
  readonly checked: boolean
  readonly label: string
  readonly role: 'radio' | 'checkbox'
  readonly onSelect: () => void
}) => (
  <button
    aria-checked={checked}
    className={role === 'checkbox' ? 'mp-option mp-option-checkbox' : 'mp-option'}
    data-selected={role === 'radio' ? checked : undefined}
    onClick={onSelect}
    role={role}
    type="button"
  >
    {role === 'checkbox' && (
      <span className="mp-checkbox" data-checked={checked}>
        {checked && <IconCheck aria-hidden size={10} stroke={3} />}
      </span>
    )}
    <span className="mp-option-label">{label}</span>
    {role === 'radio' && checked && <IconCheck aria-hidden className="mp-option-check-icon" size={14} />}
  </button>
)

/** main `BenchmarkHelpPopover`: hover or focus shows it, a click pins it. */
const BenchmarkHelp = () => {
  const { t } = useServices()
  const [hovered, setHovered] = useState(false)
  const [pinned, setPinned] = useState(false)
  const titleId = useId()
  return (
    <Popover.Root
      open={hovered || pinned}
      onOpenChange={open => {
        if (!open) {
          setPinned(false)
          setHovered(false)
        }
      }}
    >
      <span className="mp-help-anchor">
        <Popover.Trigger
          aria-label={t.t('features.modelPicker.aboutTaskRankings')}
          className="mp-help-trigger"
          onClick={event => {
            event.preventDefault()
            setPinned(!pinned)
          }}
          onPointerEnter={event => event.pointerType !== 'touch' && setHovered(true)}
          onPointerLeave={event => event.pointerType !== 'touch' && setHovered(false)}
          type="button"
        >
          <IconInfoCircle aria-hidden size={16} />
        </Popover.Trigger>
      </span>
      <Popover.Portal>
        <Popover.Content
          aria-labelledby={titleId}
          className="mp-help-panel mp-help-panel--open"
          collisionPadding={8}
          data-model-picker-layer="help"
          data-slot="benchmark-help-popover"
          onOpenAutoFocus={event => {
            if (!pinned) event.preventDefault()
          }}
          onPointerEnter={() => setHovered(true)}
          onPointerLeave={() => setHovered(false)}
          side="right"
          sideOffset={8}
        >
          <p className="mp-help-title" id={titleId}>
            {t.t('features.modelPicker.aboutTaskRankings')}
          </p>
          <p className="mp-help-body">{t.t('features.modelPicker.taskRankingsBody')}</p>
          <a
            aria-label={`${t.t('features.modelPicker.viewBench')}${t.t('features.modelPicker.opensInNewTab')}`}
            className="mp-help-link"
            href={BENCH_URL}
            rel="noopener noreferrer"
            target="_blank"
          >
            <span>{t.t('features.modelPicker.viewBench')}</span>
            <IconExternalLink aria-hidden size={14} />
          </a>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}

export const ModelFilterBar = ({
  query,
  onQuery,
  search,
  state,
  onState,
  providers,
}: {
  readonly query: string
  readonly onQuery: (value: string) => void
  readonly search: RefObject<HTMLInputElement | null>
  readonly state: FilterState
  readonly onState: (next: FilterState) => void
  readonly providers: readonly ProviderChoice[]
}) => {
  const { t } = useServices()
  const filterDescription = useId()
  const providerDescription = useId()
  const selected = providers.find(p => p.id === state.providerId) ?? null
  const searchLabel = t.t('shell.modelMenu.search')
  return (
    <div className="mp-bar" data-slot="model-picker-filter-bar">
      <div className="mp-search" data-slot="dropdown-menu-search">
        <IconSearch aria-hidden className="mp-search-icon" size={16} />
        <input
          aria-label={searchLabel}
          className="mp-search-input"
          onChange={event => onQuery(event.currentTarget.value)}
          onKeyDown={keepKeys}
          placeholder={searchLabel}
          ref={search}
          spellCheck={false}
          type="text"
          value={query}
        />
      </div>
      <div className="mp-anchor">
        <Popover.Root>
          <Popover.Trigger
            aria-describedby={filterDescription}
            className="mp-control mp-filter-trigger"
            data-applied={state.favoritesOnly || state.sort !== 'alphabetical'}
            type="button"
          >
            <IconFilter2 aria-hidden size={16} />
            <span className="mp-filter-label">{t.t('features.modelPicker.filter')}</span>
          </Popover.Trigger>
          <span className="sr-only" id={filterDescription}>
            {describeTaskFilter(t, state)}
          </span>
          <Popover.Portal>
            <Popover.Content
              align="start"
              aria-label={t.t('features.modelPicker.filterMenuLabel')}
              className="mp-menu"
              collisionPadding={8}
              data-slot="model-picker-filter-menu"
              onKeyDown={event => {
                if (event.key === 'ArrowDown' || event.key === 'ArrowUp') event.stopPropagation()
              }}
              sideOffset={6}
            >
              <div className="mp-section">
                <div className="mp-section-label">{t.t('features.modelPicker.show')}</div>
                <Option
                  checked={state.favoritesOnly}
                  label={t.t('features.modelPicker.favoritesOnly')}
                  onSelect={() => onState({ ...state, favoritesOnly: !state.favoritesOnly })}
                  role="checkbox"
                />
              </div>
              <div
                aria-label={t.t('features.modelPicker.sortBy')}
                className="mp-sort-groups"
                role="radiogroup"
              >
                <div className="mp-section">
                  <div className="mp-section-label">{t.t('features.modelPicker.sortBy')}</div>
                  {(['recent', 'alphabetical'] as const).map(sort => (
                    <Option
                      checked={state.sort === sort}
                      key={sort}
                      label={sortLabel(t, sort)}
                      onSelect={() => onState({ ...state, sort })}
                      role="radio"
                    />
                  ))}
                </div>
                <div className="mp-section">
                  <div className="mp-section-label-row">
                    <span className="mp-section-label">{t.t('features.modelPicker.bestFor')}</span>
                    <BenchmarkHelp />
                  </div>
                  {(['coding', 'everyday'] as const).map(sort => (
                    <Option
                      checked={state.sort === sort}
                      key={sort}
                      label={sortLabel(t, sort)}
                      onSelect={() => onState({ ...state, sort })}
                      role="radio"
                    />
                  ))}
                </div>
              </div>
            </Popover.Content>
          </Popover.Portal>
        </Popover.Root>
      </div>
      {providers.length > 1 && (
        <div className="mp-anchor">
          <DropdownMenu.Root modal={false}>
            <DropdownMenu.Trigger
              aria-describedby={providerDescription}
              aria-label={selected ? providerName(selected.name) : t.t('features.modelPicker.allProviders')}
              className="mp-control mp-provider-trigger"
              data-applied={state.providerId !== null}
              type="button"
            >
              <span className="mp-provider-label">
                {selected ? providerName(selected.name) : t.t('features.modelPicker.allProviders')}
              </span>
              <IconChevronDown aria-hidden className="mp-provider-caret" size={12} />
            </DropdownMenu.Trigger>
            <span className="sr-only" id={providerDescription}>
              {describeProviderFilter(t, state, providers)}
            </span>
            <DropdownMenu.Portal>
              <DropdownMenu.Content
                align="start"
                aria-label={t.t('features.modelPicker.providerMenuLabel')}
                className="mp-menu mp-provider-menu"
                collisionPadding={8}
                data-slot="model-picker-provider-menu"
                sideOffset={6}
              >
                <DropdownMenu.RadioGroup
                  onValueChange={value => onState({ ...state, providerId: value === '' ? null : value })}
                  value={state.providerId ?? ''}
                >
                  {[{ id: '', name: t.t('features.modelPicker.allProviders') }, ...providers].map(p => (
                    <DropdownMenu.RadioItem
                      className="mp-option"
                      data-selected={(state.providerId ?? '') === p.id}
                      key={p.id}
                      value={p.id}
                    >
                      <span className="mp-option-label">{providerName(p.name)}</span>
                      <DropdownMenu.ItemIndicator>
                        <IconCheck aria-hidden className="mp-option-check-icon" size={14} />
                      </DropdownMenu.ItemIndicator>
                    </DropdownMenu.RadioItem>
                  ))}
                </DropdownMenu.RadioGroup>
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
        </div>
      )}
    </div>
  )
}
