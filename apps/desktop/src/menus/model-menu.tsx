/**
 * The composer's model pill menu and effort pill menu. Each wraps the pill its composer draws (the
 * two shells draw different pills) and opens the same list: models grouped by provider with a
 * search, favorites and a check on the current one; Thinking and the effort levels.
 */

import { DropdownMenu } from 'radix-ui'
import { useRef, useState, type ReactNode } from 'react'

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
  EFFORTS,
  modelSections,
  readFavorites,
  refreshModels,
  toggleFavorite,
  type ModelRow,
} from './model-choice'
import './model-menu.css'

/** The effort the next turn uses: the config value, `medium` when unset. */
export const useEffort = (): string => {
  const { config } = useServices()
  return useStore(config.state, state => effortOf(state.value?.values[EFFORT_KEY]))
}

/** Keys the search field keeps; the rest drive the menu (arrows, Enter, Escape, Tab). */
const MENU_KEYS = new Set(['ArrowDown', 'ArrowUp', 'Enter', 'Escape', 'Tab'])

const Row = ({ row, effort, onStar }: { row: ModelRow; effort: string; onStar: () => void }) => {
  const services = useServices()
  const { t } = services
  return (
    <DropdownMenu.Item
      className="model-menu-row"
      data-current={row.current}
      onSelect={() => void chooseModel(services, { provider: row.provider, model: row.model })}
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
          <span>{effortShort(effort)}</span>
        </span>
      )}
      {row.current && <Codicon className="model-menu-check" name="check" />}
      <Codicon className="model-menu-more" name="chevron-right" />
    </DropdownMenu.Item>
  )
}

export const ModelMenu = ({
  label,
  className,
  children,
}: {
  readonly label: string
  readonly className: string
  readonly children: ReactNode
}) => {
  const services = useServices()
  const { t, models, kv } = services
  const portal = t.shell === 'portal'
  const catalog = useStore(models.state, state => state.value)
  const effort = useEffort()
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
                  effort={effort}
                  key={`${row.provider}::${row.model}`}
                  onStar={() => setFavorites(toggleFavorite(kv, row.provider, row.model))}
                  row={row}
                />
              ))}
            </DropdownMenu.Group>
          ))}
        </div>
        <DropdownMenu.Separator className="menu-separator model-menu-rule" />
        <DropdownMenu.Item className="model-menu-action" onSelect={() => void refreshModels(services)}>
          <Codicon name="sync" />
          {t.t('shell.modelMenu.refreshModels')}
        </DropdownMenu.Item>
        {/* Custom models and the visible-models list are settings pages not built yet. */}
        <DropdownMenu.Item className="model-menu-action">
          <Codicon name="add" />
          {t.t('modelPicker.addCustomModelAction')}
        </DropdownMenu.Item>
        <DropdownMenu.Item className="model-menu-action">
          <Codicon name="settings-gear" />
          {t.t('shell.modelMenu.editModels')}
        </DropdownMenu.Item>
      </MenuSurface>
    </DropdownMenu.Root>
  )
}

export const EffortMenu = ({
  label,
  className,
  children,
}: {
  readonly label: string
  readonly className: string
  readonly children: ReactNode
}) => {
  const services = useServices()
  const { t, models } = services
  const effort = useEffort()
  const current = useStore(models.state, state => state.value?.current?.model ?? null)
  const thinking = effort !== 'none'
  // Thinking back on returns to the level the menu shows checked, else the default.
  const shown = thinking ? effort : ''
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger aria-label={label} className={className} type="button">
        {children}
      </DropdownMenu.Trigger>
      <MenuSurface align="end" className="effort-menu menu-panel" side="top" sideOffset={8}>
        {t.shell === 'portal' && current !== null && (
          <>
            <div className="effort-menu-title">
              {t.t('features.modelPicker.effortForModel', { model: modelParts(current).name })}
            </div>
            <DropdownMenu.Separator className="menu-separator model-menu-rule" />
          </>
        )}
        <DropdownMenu.Label className="menu-heading">{t.t('shell.modelOptions.options')}</DropdownMenu.Label>
        <DropdownMenu.Item
          className="menu-item effort-menu-item"
          onSelect={event => {
            event.preventDefault()
            void chooseEffort(services, thinking ? 'none' : 'medium')
          }}
        >
          <span className="menu-label">{t.t('shell.modelOptions.thinking')}</span>
          <button aria-checked={thinking} className="effort-switch" role="switch" tabIndex={-1} type="button">
            <span />
          </button>
        </DropdownMenu.Item>
        <DropdownMenu.Separator className="menu-separator model-menu-rule" />
        <DropdownMenu.Label className="menu-heading">{t.t('shell.modelOptions.effort')}</DropdownMenu.Label>
        <DropdownMenu.RadioGroup
          onValueChange={value => void chooseEffort(services, value as (typeof EFFORTS)[number])}
          value={shown}
        >
          {EFFORTS.map(level => (
            <DropdownMenu.RadioItem className="menu-item effort-menu-item" key={level} value={level}>
              <span className="menu-label">{t.t(`shell.modelOptions.${level}`)}</span>
              <DropdownMenu.ItemIndicator className="effort-menu-check">
                <Codicon name="check" />
              </DropdownMenu.ItemIndicator>
            </DropdownMenu.RadioItem>
          ))}
        </DropdownMenu.RadioGroup>
      </MenuSurface>
    </DropdownMenu.Root>
  )
}
