/** The Portal and HUD composers share these menus and their selection. */
import { DropdownMenu } from 'radix-ui'
import { useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'

import type { LiveSession } from '../session/live'
import { pick } from '../settings/store'
import { runAction } from './session-actions'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { effortShort, modelParts } from '../model/labels'
import { Codicon } from '../ui/icon'
import { MenuSurface } from './menu'
import {
  chooseEffort,
  chooseModel,
  EFFORT_KEY,
  effortOf,
  modelSelection,
  modelSections,
  readFavorites,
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
  const defaultEffort = useStore(config.state, state => effortOf(pick(state.value?.values ?? {}, EFFORT_KEY)))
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
  readonly picker: Picker
  readonly label: string
  readonly className: string
  readonly children: ReactNode
}

/** Keys the search field keeps; the rest drive the menu (arrows, Enter, Escape, Tab). */
const MENU_KEYS = new Set(['ArrowDown', 'ArrowUp', 'Enter', 'Escape', 'Tab'])

const Row = ({ row, picker, onStar }: { row: ModelRow; picker: Picker; onStar: () => void }) => {
  const services = useServices()
  const { t } = services
  return (
    <DropdownMenu.Item
      className="model-menu-row"
      data-current={row.current}
      onSelect={() =>
        void runAction(services, 'shell.modelOptions.updateFailed', () =>
          chooseModel(services, picker, { provider: row.provider, model: row.model }),
        )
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

export const ModelMenu = ({ picker, label, className, children }: MenuProps) => {
  const services = useServices()
  const { t, kv } = services
  const portal = t.shell === 'portal'
  const { catalog, profile } = picker
  const configure = (query: Record<string, string>) =>
    services.navigate({
      kind: 'page',
      page: 'settings',
      query: { ...query, agentProfile: profile, connection: services.backends.connection },
    })
  const [query, setQuery] = useState('')
  const [favorites, setFavorites] = useState(() => readFavorites(kv))
  const search = useRef<HTMLInputElement>(null)
  const sections = catalog === null ? [] : modelSections(catalog, favorites, query)
  return (
    <DropdownMenu.Root modal={!portal} onOpenChange={open => (open ? undefined : setQuery(''))}>
      <DropdownMenu.Trigger aria-label={label} className={className} type="button">
        {children}
      </DropdownMenu.Trigger>
      <MenuSurface
        align="end"
        className="model-menu menu-panel"
        focusTarget={search}
        side="top"
        sideOffset={8}
      >
        <div className="model-menu-head">
          <label className="model-menu-search">
            {portal && <Codicon name="search" />}
            <input
              aria-label={t.t('shell.modelMenu.search')}
              onChange={event => setQuery(event.currentTarget.value)}
              onKeyDown={event => {
                if (!MENU_KEYS.has(event.key)) event.stopPropagation()
              }}
              placeholder={t.t('shell.modelMenu.search')}
              ref={search}
              value={query}
            />
          </label>
          {portal && (
            <>
              <div className="model-menu-tool">
                <button className="model-menu-button" type="button">
                  <Codicon name="filter" />
                  <span>{t.t('features.modelPicker.filter')}</span>
                </button>
                <span className="sr-only">{t.t('features.modelPicker.taskFilterNone')}</span>
              </div>
              <div className="model-menu-tool">
                <button className="model-menu-button" type="button">
                  <span>{t.t('features.modelPicker.allProviders')}</span>
                  <Codicon name="chevron-down" />
                </button>
                <span className="sr-only">{t.t('features.modelPicker.providerFilterAll')}</span>
              </div>
            </>
          )}
        </div>
        <DropdownMenu.Separator className="menu-separator model-menu-rule" />
        <div className="model-menu-list">
          {sections.map(section => (
            <DropdownMenu.Group className="model-menu-group" key={section.provider ?? ''}>
              <DropdownMenu.Item className="model-menu-provider" onSelect={event => event.preventDefault()}>
                <span>{section.provider ?? t.t('shell.modelMenu.favorites')}</span>
                <Codicon className="model-menu-fold" name="chevron-right" />
              </DropdownMenu.Item>
              {section.rows.map(row => (
                <Row
                  picker={picker}
                  key={`${row.provider}::${row.model}`}
                  onStar={() => setFavorites(toggleFavorite(kv, row.provider, row.model))}
                  row={row}
                />
              ))}
            </DropdownMenu.Group>
          ))}
        </div>
        <DropdownMenu.Separator className="menu-separator model-menu-rule" />
        <DropdownMenu.Item
          className="model-menu-action"
          onSelect={() => void services.modelCatalog(profile).load(profile)}
        >
          <Codicon name="sync" />
          {t.t('shell.modelMenu.refreshModels')}
        </DropdownMenu.Item>
        <DropdownMenu.Item
          className="model-menu-action"
          onSelect={() => configure({ tab: 'providers', pview: 'custom-endpoints' })}
        >
          <Codicon name="add" />
          {t.t('modelPicker.addCustomModelAction')}
        </DropdownMenu.Item>
        <DropdownMenu.Item
          className="model-menu-action"
          onSelect={() => configure({ tab: 'config:model', page: 'main' })}
        >
          <Codicon name="settings-gear" />
          {t.t('shell.modelMenu.editModels')}
        </DropdownMenu.Item>
      </MenuSurface>
    </DropdownMenu.Root>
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
