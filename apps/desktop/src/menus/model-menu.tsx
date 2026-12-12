/** The Portal and HUD composers share these menus and their selection. */
import { DropdownMenu } from 'radix-ui'
import { useEffect, useRef, useState, useSyncExternalStore, type PointerEvent, type ReactNode } from 'react'

import type { LiveSession } from '../session/live'
import { pick } from '../settings/store'
import { runAction } from './session-actions'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { effortKey, effortOf } from '../model/effort'
import { effortShort, modelParts } from '../model/labels'
import { Codicon } from '../ui/icon'
import { MenuSurface } from './menu'
import {
  chooseEffort,
  chooseModel,
  followPicker,
  modelSelection,
  modelSections,
  readFavorites,
  readRecent,
  rememberModel,
  toggleFavorite,
  type ModelRow,
} from './model-choice'
import './model-menu.css'

const noSubscription = () => () => undefined

/** The stream owns the session's confirmed choice. Drafts use the profile
 * defaults and keep using them until this particular composer starts a chat. */
export const useModelPicker = (profile: string, live: LiveSession | null) => {
  const { modelCatalog, settings } = useServices()
  const models = modelCatalog(profile)
  const config = settings.config(profile)
  useEffect(() => {
    if (models.state.get().status === 'idle') void models.load(profile)
    if (config.state.get().status === 'idle') void config.load(profile)
  }, [models, config, profile])
  const catalog = useStore(models.state, state => state.value)
  const defaultEffort = useStore(config.state, state => {
    const values = state.value?.values ?? {}
    return effortOf(pick(values, effortKey(values['model'])))
  })
  const header = useSyncExternalStore(
    live?.transcript.subscribe ?? noSubscription,
    () => live?.transcript.get().header ?? null,
  )
  const selection = modelSelection(catalog, header, defaultEffort)
  const session = live?.id ?? null
  const key = JSON.stringify([profile, session, selection.current?.provider, selection.current?.model])
  return { profile, session, key, ...selection }
}

type Picker = ReturnType<typeof useModelPicker>

interface MenuProps {
  readonly tour?: boolean
  readonly picker: Picker
  readonly label: string
  readonly className: string
  readonly children: ReactNode
}

/** Keys the search field keeps; the rest drive the menu (arrows, Enter, Escape, Tab). */
const MENU_KEYS = new Set(['ArrowDown', 'ArrowUp', 'Enter', 'Escape', 'Tab'])

/** Filtering moves rows underneath a stationary mouse. Let Radix clear a hovered
 * row's focus only if it still owns focus, or the keyboard submenu closes. */
const leaveRow = (event: PointerEvent<HTMLElement>) => {
  if (event.currentTarget !== document.activeElement) event.preventDefault()
}

const Row = ({ row, picker, onStar }: { row: ModelRow; picker: Picker; onStar: () => void }) => {
  const services = useServices()
  const { t } = services
  return (
    <DropdownMenu.Item
      className="model-menu-row"
      data-current={row.current}
      onPointerLeave={leaveRow}
      onClick={event => {
        if (!event.shiftKey) return
        event.preventDefault()
        onStar()
      }}
      onSelect={() =>
        void runAction(services, 'shell.modelOptions.updateFailed', async () => {
          const choice = { provider: row.provider, model: row.model }
          await chooseModel(services, picker, choice)
          rememberModel(services.kv, choice, services.clock())
        })
      }
    >
      <button
        aria-label={row.favorite ? t.t('shell.modelMenu.removeFavorite') : t.t('shell.modelMenu.addFavorite')}
        className="model-menu-star"
        data-on={row.favorite || row.current}
        onClick={event => {
          event.preventDefault()
          event.stopPropagation()
          onStar()
        }}
        onPointerDown={event => event.stopPropagation()}
        tabIndex={-1}
        type="button"
      >
        <Codicon name={row.favorite ? 'star-full' : 'star-empty'} />
      </button>
      <span className="model-menu-name">
        <span>{row.name}</span>
        {row.tag !== '' && <span className="model-menu-tag">{row.tag}</span>}
      </span>
      {row.current && (
        <span className="model-menu-effort">
          <span>{effortShort(picker.effort)}</span>
        </span>
      )}
      {row.current && <Codicon className="model-menu-check" name="check" />}
      <Codicon className="model-menu-more" name="chevron-right" />
    </DropdownMenu.Item>
  )
}

export const ModelMenu = ({ picker, label, className, children, tour }: MenuProps) => {
  const search = useRef<HTMLInputElement>(null)
  return (
    <DropdownMenu.Root modal={false}>
      <DropdownMenu.Trigger
        data-tour={tour ? 'model-pill' : undefined}
        aria-label={label}
        className={className}
        type="button"
      >
        {children}
      </DropdownMenu.Trigger>
      <MenuSurface
        align="end"
        className="model-menu menu-panel"
        focusTarget={search}
        side="top"
        sideOffset={8}
      >
        <ModelList key={picker.key} picker={picker} search={search} />
      </MenuSurface>
    </DropdownMenu.Root>
  )
}

const ModelList = ({
  picker,
  search,
}: {
  picker: Picker
  search: React.RefObject<HTMLInputElement | null>
}) => {
  const services = useServices()
  const { t, kv } = services
  const { catalog, profile } = picker
  const configure = (query: Record<string, string>) =>
    services.navigate({
      kind: 'page',
      page: 'settings',
      query: { ...query, agentProfile: profile, connection: services.backends.connection },
    })
  const [query, setQuery] = useState('')
  const [favorites, setFavorites] = useState(() => readFavorites(kv))
  const [recent, setRecent] = useState(() => readRecent(kv))
  useEffect(() => followPicker(kv, setFavorites, setRecent), [kv])
  const [recentFirst, setRecentFirst] = useState(false)
  const [favoritesOnly, setFavoritesOnly] = useState(false)
  const [selected, setSelected] = useState('')
  const [folded, setFolded] = useState<readonly (string | null)[]>([])
  const providers = catalog?.providers.filter(p => p.configured) ?? []
  const provider = providers.find(p => p.id === selected)
  const filters = { provider: provider?.id ?? null, favoritesOnly, recent: recentFirst ? recent : null }
  const sections = catalog === null ? [] : modelSections(catalog, favorites, query, filters)
  const all = t.t('features.modelPicker.allProviders')
  return (
    <>
      <div className="model-menu-head">
        <label className="model-menu-search">
          <Codicon name="search" />
          <input
            aria-label={t.t('shell.modelMenu.search')}
            onChange={event => {
              setQuery(event.currentTarget.value)
              setFolded([])
            }}
            onKeyDown={event => {
              if (!MENU_KEYS.has(event.key)) event.stopPropagation()
            }}
            placeholder={t.t('shell.modelMenu.search')}
            ref={search}
            value={query}
          />
        </label>
        <DropdownMenu.Sub>
          <DropdownMenu.SubTrigger
            className="model-menu-button"
            data-active={favoritesOnly || recentFirst}
            aria-label={t.t('features.modelPicker.filterMenuLabel')}
          >
            <Codicon name="filter" />
            <span>{t.t('features.modelPicker.filter')}</span>
          </DropdownMenu.SubTrigger>
          <DropdownMenu.Portal>
            <DropdownMenu.SubContent className="menu model-menu-filters" collisionPadding={8}>
              <DropdownMenu.CheckboxItem
                className="menu-item"
                checked={favoritesOnly}
                onCheckedChange={setFavoritesOnly}
                onSelect={event => event.preventDefault()}
              >
                <span className="menu-label">{t.t('features.modelPicker.favoritesOnly')}</span>
                <DropdownMenu.ItemIndicator>
                  <Codicon name="check" />
                </DropdownMenu.ItemIndicator>
              </DropdownMenu.CheckboxItem>
              <DropdownMenu.Separator className="menu-separator" />
              <DropdownMenu.Label className="menu-heading">
                {t.t('features.modelPicker.sortBy')}
              </DropdownMenu.Label>
              <DropdownMenu.RadioGroup
                value={recentFirst ? 'mostRecentlyUsed' : 'alphabetical'}
                onValueChange={value => setRecentFirst(value === 'mostRecentlyUsed')}
              >
                {(['alphabetical', 'mostRecentlyUsed'] as const).map(sort => (
                  <DropdownMenu.RadioItem
                    className="menu-item"
                    key={sort}
                    value={sort}
                    onSelect={event => event.preventDefault()}
                  >
                    <span className="menu-label">{t.t(`features.modelPicker.${sort}`)}</span>
                    <DropdownMenu.ItemIndicator>
                      <Codicon name="check" />
                    </DropdownMenu.ItemIndicator>
                  </DropdownMenu.RadioItem>
                ))}
              </DropdownMenu.RadioGroup>
            </DropdownMenu.SubContent>
          </DropdownMenu.Portal>
        </DropdownMenu.Sub>
        <label className="model-menu-button model-menu-source" data-active={!!provider}>
          <span>{provider?.name ?? all}</span>
          <Codicon name="chevron-down" />
          <select
            aria-label={t.t('features.modelPicker.providerMenuLabel')}
            value={provider?.id ?? ''}
            onChange={event => setSelected(event.target.value)}
            onKeyDown={event => event.stopPropagation()}
          >
            <option value="">{all}</option>
            {providers.map(p => (
              <option value={p.id} key={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      <DropdownMenu.Separator className="menu-separator model-menu-rule" />
      <div className="model-menu-list">
        {!sections.length && (
          <DropdownMenu.Item className="menu-item" disabled onPointerLeave={leaveRow}>
            {t.t('shell.modelMenu.noModels')}
          </DropdownMenu.Item>
        )}
        {sections.map(section => {
          const collapsed = folded.includes(section.id)
          return (
            <DropdownMenu.Group className="model-menu-group" key={section.id ?? ''}>
              <DropdownMenu.Item
                className="model-menu-provider"
                aria-expanded={!collapsed}
                onPointerLeave={leaveRow}
                onSelect={event => {
                  event.preventDefault()
                  setFolded(collapsed ? folded.filter(id => id !== section.id) : [...folded, section.id])
                }}
              >
                <span>{section.provider ?? t.t('shell.modelMenu.favorites')}</span>
                <Codicon className="model-menu-fold" name={collapsed ? 'chevron-right' : 'chevron-down'} />
              </DropdownMenu.Item>
              {!collapsed &&
                section.rows.map(row => (
                  <Row
                    picker={picker}
                    key={`${row.provider}::${row.model}`}
                    onStar={() => setFavorites(toggleFavorite(kv, row.provider, row.model, row.favorite))}
                    row={row}
                  />
                ))}
            </DropdownMenu.Group>
          )
        })}
      </div>
      <DropdownMenu.Separator className="menu-separator model-menu-rule" />
      <DropdownMenu.Item
        className="model-menu-action"
        onPointerLeave={leaveRow}
        onSelect={() => void services.modelCatalog(profile).load(profile)}
      >
        <Codicon name="sync" />
        {t.t('shell.modelMenu.refreshModels')}
      </DropdownMenu.Item>
      <DropdownMenu.Item
        className="model-menu-action"
        onPointerLeave={leaveRow}
        onSelect={() => configure({ tab: 'providers', pview: 'custom-endpoints' })}
      >
        <Codicon name="add" />
        {t.t('modelPicker.addCustomModelAction')}
      </DropdownMenu.Item>
      <DropdownMenu.Item
        className="model-menu-action"
        onPointerLeave={leaveRow}
        onSelect={() => configure({ tab: 'config:model', page: 'main' })}
      >
        <Codicon name="settings-gear" />
        {t.t('shell.modelMenu.editModels')}
      </DropdownMenu.Item>
    </>
  )
}

export const EffortMenu = ({ picker, label, className, children }: MenuProps) => {
  const services = useServices()
  const { t } = services
  const { current, levels, effort, pinned, canDisable } = picker
  const thinking = effort !== 'none'
  const remembered = useRef<string | null>(null)
  const select = (level: string) =>
    void runAction(services, 'shell.modelOptions.updateFailed', () => chooseEffort(services, picker, level))
  const toggle = () => {
    if (thinking) {
      remembered.current = effort
      select('none')
    } else {
      const level =
        levels.find(item => item === remembered.current) ??
        levels.find(item => item === 'medium') ??
        levels[0]
      if (level) select(level)
    }
  }
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger aria-label={label} className={className} type="button">
        {children}
      </DropdownMenu.Trigger>
      <MenuSurface align="end" className="effort-menu menu-panel" side="top" sideOffset={8}>
        {t.shell === 'portal' && current !== null && (
          <>
            <div className="effort-menu-title">
              {t.t('features.modelPicker.effortForModel', { model: modelParts(current.model).name })}
            </div>
            <DropdownMenu.Separator className="menu-separator model-menu-rule" />
          </>
        )}
        {pinned && (
          <DropdownMenu.Item className="menu-item effort-menu-item" onSelect={() => select('inherit')}>
            <span className="menu-label">{t.t('shell.modelMenu.followDefault')}</span>
          </DropdownMenu.Item>
        )}
        {levels.length === 0 ? (
          <DropdownMenu.Item disabled className="menu-item">
            {t.t('shell.modelOptions.noOptions')}
          </DropdownMenu.Item>
        ) : (
          <>
            {canDisable && (
              <>
                <DropdownMenu.Label className="menu-heading">
                  {t.t('shell.modelOptions.options')}
                </DropdownMenu.Label>
                <DropdownMenu.Item
                  className="menu-item effort-menu-item"
                  onSelect={event => {
                    event.preventDefault()
                    toggle()
                  }}
                >
                  <span className="menu-label">{t.t('shell.modelOptions.thinking')}</span>
                  <button
                    aria-checked={thinking}
                    className="effort-switch"
                    role="switch"
                    tabIndex={-1}
                    type="button"
                  >
                    <span />
                  </button>
                </DropdownMenu.Item>
                <DropdownMenu.Separator className="menu-separator model-menu-rule" />
              </>
            )}
            <DropdownMenu.Label className="menu-heading">
              {t.t('shell.modelOptions.effort')}
            </DropdownMenu.Label>
            <DropdownMenu.RadioGroup onValueChange={select} value={effort}>
              {levels.map(level => (
                <DropdownMenu.RadioItem className="menu-item effort-menu-item" key={level} value={level}>
                  <span className="menu-label">{t.t(`shell.modelOptions.${level}`)}</span>
                  <DropdownMenu.ItemIndicator className="effort-menu-check">
                    <Codicon name="check" />
                  </DropdownMenu.ItemIndicator>
                </DropdownMenu.RadioItem>
              ))}
            </DropdownMenu.RadioGroup>
          </>
        )}
      </MenuSurface>
    </DropdownMenu.Root>
  )
}
