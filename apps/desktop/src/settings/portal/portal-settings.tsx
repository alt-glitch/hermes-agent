/**
 * Settings in the portal shell: a page in the shell's card beside the rail. The home lists every
 * page in groups; each page has a breadcrumb back to the home, a title, an optional lede, and its
 * body. Sub-pages are tabs under the title.
 */

import type { Profile } from '@hermes/wire'
import { openLink } from '../../app/open-link'
import { Codicon } from '../../ui/icon'
import { PixelIcon } from '../../ui/pixel-icon'
import { useEffect, useRef, type ReactNode } from 'react'

import { useChatProfile } from '../../app/chat-profile'
import { useCommands } from '../../commands/commands'
import { usePrefFlag } from '../machine'
import type { Route } from '../../app/routes'
import { profileLabel } from '../../profiles/label'
import { useServices } from '../../app/services'
import type { MessageKey } from '../../i18n/types'
import { PORTAL_HOME, say, tabDef } from '../catalog'
import { settingsRoute, type SettingsPlace, type SettingsTab } from '../tabs'
import { PortalPageBody } from './portal-pages'
import { LinkedSetting } from '../row'
import './portal-settings.css'

const DOCS_URL = 'https://hermes-agent.nousresearch.com/docs'

export const PortalFrame = ({
  parent,
  crumb,
  title,
  lede,
  ledeTag = 'div',
  aside,
  hero,
  children,
}: {
  readonly parent?: { readonly label: string; readonly to: Route } | undefined
  readonly crumb: string | null
  /** The band of artwork main draws behind the top of some pages. */
  readonly hero?: 'veil' | 'stream' | undefined
  readonly title: string
  readonly lede?: ReactNode
  readonly ledeTag?: 'div' | 'p' | undefined
  readonly aside?: ReactNode
  readonly children: ReactNode
}) => {
  const { t, navigate } = useServices()
  const settings = parent?.label ?? t.t('commandCenter.settings')
  const Lede = ledeTag
  const main = useRef<HTMLElement>(null)
  // Each page takes focus as it opens, so keyboard and screen-reader users start on it.
  useEffect(() => main.current?.focus({ preventScroll: true }), [title])
  return (
    <div className="sp-card">
      <main className="sp-main" data-home={crumb === null} ref={main} tabIndex={-1}>
        {hero !== undefined && (
          <>
            <div aria-hidden className="sp-hero" data-art={hero} />
            <div aria-hidden className="sp-hero-scrim" />
          </>
        )}
        <header className="sp-header">
          <div className="sp-header-inner">
            {crumb !== null && (
              <nav aria-label={settings} className="sp-crumbs">
                <span className="sp-crumb">
                  <button onClick={() => navigate(parent?.to ?? settingsRoute('home'))} type="button">
                    {settings}
                  </button>
                </span>
                <span className="sp-crumb">
                  <span aria-hidden>›</span>
                  <span className="sp-crumb-here">{crumb}</span>
                </span>
              </nav>
            )}
            <div className="sp-title" data-aside={aside !== undefined}>
              <h1>{title}</h1>
              {lede !== undefined && lede !== null && <Lede className="sp-lede">{lede}</Lede>}
              {aside}
            </div>
          </div>
        </header>
        <section className="sp-body">
          <div className="sp-scroll dt-portal-scrollbar">{children}</div>
        </section>
      </main>
    </div>
  )
}

const Home = () => {
  const services = useServices()
  const { t, navigate, bridge, backends } = services
  const { context } = useCommands()
  const active = useChatProfile()
  const [dismissed, dismiss] = usePrefFlag('hermes.desktop.settingsHomeBannerDismissed', false)
  const openAgents = () => navigate({ kind: 'page', page: 'profiles', query: {} })
  const search = (
    <div className="sp-home-search">
      <button
        aria-label={t.t('settings.search.menuLabel')}
        className="sp-search"
        type="button"
        onClick={context.togglePalette}
      >
        <Codicon name="search" />
        <span className="sp-search-text">{t.t('settings.search.menuPlaceholder')}</span>
        <span aria-hidden className="sp-search-keys">
          {bridge.boot.platform === 'darwin' ? '⌘K' : 'Ctrl K'}
        </span>
      </button>
    </div>
  )
  return (
    <PortalFrame
      aside={search}
      crumb={null}
      lede={
        dismissed ? (
          <>
            {t.t('features.settingsHome.description.dismissed')}{' '}
            <button type="button" className="sp-agent-link" onClick={openAgents}>
              {t.t('features.settingsHome.agentSettingsLink')}
            </button>
          </>
        ) : (
          t.t('features.settingsHome.description.firstVisit')
        )
      }
      title={t.t('commandCenter.settings')}
    >
      <div className="sp-home">
        {!dismissed && (
          <section aria-label={t.t('features.settingsHome.banner.title')} className="sp-banner">
            <div className="sp-banner-copy">
              <p className="sp-banner-title">{t.t('features.settingsHome.banner.title')}</p>
              <p className="sp-banner-body">{t.t('features.settingsHome.banner.body')}</p>
            </div>
            <div className="sp-banner-actions">
              <button className="sp-ghost" type="button" onClick={() => dismiss(true)}>
                {t.t('features.settingsHome.banner.dismiss')}
              </button>
              <button className="sp-outline" onClick={openAgents} type="button">
                {t.t('features.settingsHome.banner.agentSettings')}
              </button>
            </div>
          </section>
        )}
        {PORTAL_HOME.map(section => (
          <section className="sp-group" key={section.title}>
            <div className="sp-group-head">
              <h3>{t.t(section.title)}</h3>
              <p>{t.t(section.description)}</p>
            </div>
            <div className="sp-list">
              {section.rows.map(row => (
                <button
                  className="sp-list-row"
                  key={row.to}
                  onClick={() =>
                    row.to === 'docs'
                      ? openLink(services, DOCS_URL)
                      : row.to === 'providers'
                        ? navigate({
                            kind: 'page',
                            page: 'settings',
                            query: {
                              tab: 'providers',
                              agentProfile: active,
                              connection: backends.connection,
                            },
                          })
                        : navigate(settingsRoute(row.to))
                  }
                  type="button"
                >
                  <PixelIcon className="sp-list-icon" name={row.icon} />
                  <span className="sp-list-copy">
                    <span className="sp-list-label">{t.t(row.label)}</span>
                    <span className="sp-list-desc">{t.t(row.description)}</span>
                  </span>
                  <Codicon className="sp-list-chevron" name="chevron-right" />
                </button>
              ))}
            </div>
          </section>
        ))}
      </div>
    </PortalFrame>
  )
}

/** The lede under a page's title, where the portal has one, and the element main draws it in. */
const LEDES: Partial<Record<SettingsTab, { readonly key: MessageKey; readonly tag: 'div' | 'p' }>> = {
  'config:model': { key: 'pageDescriptions.mainModel', tag: 'div' },
  'config:chat': { key: 'pageDescriptions.behavior', tag: 'div' },
  'config:workspace': { key: 'pageDescriptions.projectsDiscovery', tag: 'div' },
  'config:appearance': { key: 'features.appearanceOverview.intro', tag: 'p' },
  providers: { key: 'pageDescriptions.providers', tag: 'div' },
  keys: { key: 'pageDescriptions.toolsKeys', tag: 'div' },
  notifications: { key: 'features.settingsPages.hostIntro.notifications.device', tag: 'p' },
  keybinds: { key: 'features.settingsPages.hostIntro.keybinds.device', tag: 'p' },
  billing: { key: 'features.settingsPages.intro.account', tag: 'p' },
  gateway: { key: 'features.settingsPages.intro.gateways', tag: 'p' },
  sessions: { key: 'features.settingsPages.intro.sessions', tag: 'p' },
  about: { key: 'features.settingsPages.intro.about', tag: 'p' },
  backup: { key: 'settings.backup.intro', tag: 'p' },
  plugins: { key: 'settings.pluginPages.blurb', tag: 'p' },
  usage: { key: 'commandCenter.sectionEntries.usage.detail', tag: 'p' },
  system: { key: 'commandCenter.sectionEntries.system.detail', tag: 'p' },
}

/** Main's page heroes: Machines wears the veil, Account & Plan's overview the stream. */
const HEROES: Partial<Record<SettingsTab, 'veil' | 'stream'>> = { gateway: 'veil', billing: 'stream' }

export const PortalSettings = ({
  place,
  agent,
}: {
  readonly place: SettingsPlace
  readonly agent?: Profile | null
}) => {
  const { t, backends } = useServices()
  if (place.view === 'home') return <Home />
  const def = tabDef(place.view)
  const title = say(t, def.label)
  const lede = LEDES[place.view]
  return (
    <PortalFrame
      crumb={title}
      parent={
        agent
          ? {
              label: profileLabel(agent),
              to: {
                kind: 'page',
                page: 'settings',
                query: { agentProfile: agent.name, connection: backends.connection },
              },
            }
          : undefined
      }
      hero={HEROES[place.view]}
      lede={lede === undefined ? null : t.t(lede.key)}
      ledeTag={lede?.tag}
      title={title}
    >
      <LinkedSetting target={place.setting}>
        <PortalPageBody key={place.setting} def={def} page={place.page} title={title} />
      </LinkedSetting>
    </PortalFrame>
  )
}
