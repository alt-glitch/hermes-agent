/**
 * Settings in the classic shell: a dialog over the dimmed window. The left column lists every
 * tab; a tab with sub-pages folds open under it. The right column shows the breadcrumb and the
 * page. A search pill floats over the window's title bar.
 */

import { IconChevronRight, IconDownload, IconRefresh, IconSearch, IconUpload } from '@tabler/icons-react'
import { useState } from 'react'

import { useServices } from '../../app/services'
import { Codicon } from '../../ui/icon'
import { CLASSIC_NAV, say, subpageOf, tabDef, type SubpageDef, type TabDef } from '../catalog'
import { Rows } from '../fields'
import { CONFIG_ROWS } from '../pages/config-rows'
import { PAGE_VIEWS } from '../pages/views'
import { AppliesTo } from '../scope'
import { settingsRoute, type SettingsPlace, type SettingsTab } from '../tabs'
import { ResetConfirm, useConfigTransfer } from '../transfer'
import { CommandCenter } from './command-center'
import './classic-settings.css'

const NavIcon = ({
  icon: Icon,
  size,
}: {
  readonly icon: TabDef['icon'] | SubpageDef['icon']
  readonly size: number
}) =>
  typeof Icon === 'string' ? (
    <span className="sc-nav-codicon">
      <Codicon name={Icon} />
    </span>
  ) : (
    <Icon className="sc-nav-icon" size={size} stroke={1.75} />
  )

const NavGroup = ({
  def,
  active,
  page,
  open,
  onToggle,
}: {
  readonly def: TabDef
  readonly active: boolean
  readonly page: string | null
  readonly open: boolean
  readonly onToggle: () => void
}) => {
  const { t, navigate } = useServices()
  const label = say(t, def.label)
  const current = active ? subpageOf(def, page) : null
  return (
    <>
      <div className="sc-nav-group" data-gap={def.gapBefore === true}>
        <button
          className="sc-nav-row"
          data-active={active && def.subpages.length > 0 ? 'group' : active ? 'page' : undefined}
          onClick={() => navigate(settingsRoute(def.tab))}
          type="button"
        >
          <NavIcon icon={def.icon} size={16} />
          <span className="sc-nav-label">{label}</span>
        </button>
        {def.subpages.length > 0 && (
          <button
            aria-expanded={open}
            aria-label={`${t.t(open ? 'common.collapse' : 'common.expand')}: ${label}`}
            className="sc-nav-fold"
            onClick={onToggle}
            type="button"
          >
            <Codicon name={open ? 'chevron-down' : 'chevron-right'} />
          </button>
        )}
      </div>
      {open && (
        <div className="sc-nav-children">
          {def.subpages.map(subpage => (
            <button
              className="sc-nav-row sc-nav-child"
              data-active={current?.id === subpage.id ? 'page' : undefined}
              key={subpage.id}
              onClick={() => navigate(settingsRoute(def.tab, subpage.id))}
              type="button"
            >
              <NavIcon icon={subpage.icon} size={14} />
              <span className="sc-nav-label">{say(t, subpage.label)}</span>
            </button>
          ))}
        </div>
      )}
    </>
  )
}

const Nav = ({ tab, page }: { readonly tab: SettingsTab; readonly page: string | null }) => {
  const [folds, setFolds] = useState<Readonly<Record<string, boolean>>>({})
  const transfer = useConfigTransfer()
  return (
    <aside className="sc-nav">
      {CLASSIC_NAV.map(def => {
        const open = folds[def.tab] ?? def.tab === tab
        return (
          <NavGroup
            active={def.tab === tab}
            def={def}
            key={def.tab}
            onToggle={() => setFolds(current => ({ ...current, [def.tab]: !open }))}
            open={open && def.subpages.length > 0}
            page={page}
          />
        )
      })}
      <div className="sc-nav-foot">
        <button
          className="sc-icon-button"
          onClick={() => void transfer.exportConfig().catch(() => undefined)}
          type="button"
        >
          <IconDownload size={14} />
        </button>
        <button
          className="sc-icon-button"
          onClick={() => void transfer.importConfig().catch(() => undefined)}
          type="button"
        >
          <IconUpload size={14} />
        </button>
        <button className="sc-icon-button" onClick={transfer.askReset} type="button">
          <IconRefresh size={14} />
        </button>
      </div>
      <ResetConfirm transfer={transfer} />
    </aside>
  )
}

const Crumbs = ({ def, page }: { readonly def: TabDef; readonly page: string | null }) => {
  const { t, navigate } = useServices()
  const label = say(t, def.label)
  const current = subpageOf(def, page)
  return (
    <div className="sc-crumbs-row">
      <nav aria-label={label} className="sc-crumbs">
        <button onClick={() => navigate(settingsRoute('config:model'))} type="button">
          {t.t('commandCenter.settings')}
        </button>
        <IconChevronRight aria-hidden size={12} />
        {current !== null && current.id !== def.subpages[0]?.id ? (
          <button onClick={() => navigate(settingsRoute(def.tab))} type="button">
            {label}
          </button>
        ) : (
          <span>{label}</span>
        )}
        {current !== null && (
          <>
            <IconChevronRight aria-hidden size={12} />
            <span className="sc-crumb-here">{say(t, current.label)}</span>
          </>
        )}
      </nav>
    </div>
  )
}

const Body = ({ def, page }: { readonly def: TabDef; readonly page: string | null }) => {
  const View = PAGE_VIEWS[def.tab]
  if (View !== undefined) return <View page={page} shell="classic" />
  const rows = CONFIG_ROWS[def.tab]
  if (rows === undefined) return null
  const current = subpageOf(def, page)
  return (
    <>
      <AppliesTo />
      <div className="sc-rows">
        <Rows rows={rows[current?.id ?? ''] ?? []} />
      </div>
    </>
  )
}

export const ClassicSettings = ({ place }: { readonly place: SettingsPlace }) => {
  const { t, navigate } = useServices()
  const tab = place.view === 'home' ? 'config:model' : place.view
  // Classic has no Usage or System settings pages: those links open the Command Center's panels.
  if (tab === 'usage' || tab === 'system') return <CommandCenter section={tab} />
  const def = tabDef(tab)
  return (
    <>
      <div className="sc-backdrop" data-overlay-surface="">
        <div className="sc-dialog" data-glass-raised="">
          <div className="sc-close-row">
            <button
              aria-label={t.t('settings.closeSettings')}
              className="sc-close"
              onClick={() => navigate({ kind: 'new-chat' })}
              type="button"
            >
              <Codicon name="close" />
            </button>
          </div>
          <div className="sc-columns">
            <Nav page={place.page} tab={tab} />
            <main className="sc-main">
              <Crumbs def={def} page={place.page} />
              <section className="sc-body">
                <div className="sc-scroll">
                  <Body def={def} page={place.page} />
                </div>
              </section>
            </main>
          </div>
        </div>
      </div>
      <div className="sc-search-pill">
        <button className="sc-search" data-glass-opaque="" type="button">
          <IconSearch size={12} />
          <span className="sc-search-text">{t.t('settings.search.pill')}</span>
          <span aria-label="Ctrl K" className="sc-search-keys">
            <kbd>Ctrl</kbd>
            <kbd>K</kbd>
          </span>
        </button>
      </div>
    </>
  )
}
