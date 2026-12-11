/**
 * Providers (the accounts the agent signs in to) and Machines/Gateways (which backend this app
 * dials, `connections.*` over IPC).
 *
 * The wire has no method that lists sign-in providers and their status, so the Accounts page
 * shows the recommended sign-in and "connect another" with no connected accounts; the API-key
 * sub-page lists the keys `secrets.list` knows.
 */

import type { ResultOf } from '@hermes/desktop-ipc'
import {
  IconChevronDown,
  IconChevronRight,
  IconCloud,
  IconDeviceDesktop,
  IconFileText,
  IconHelpCircle,
  IconServer,
  IconTerminal2,
  IconUser,
  IconWorld,
} from '@tabler/icons-react'
import { useEffect, useState, type ReactNode } from 'react'

import { useServices } from '../../app/services'
import nousPortal from '../../onboarding/images/nous-portal.png'
import { Button, Card } from '../blocks'
import { subpageOf, tabDef } from '../catalog'
import { PortalTabs } from '../portal/portal-tabs'
import { SettingRow } from '../row'
import { AppliesTo } from '../scope'
import type { PageViewProps } from './views'

/** Main's own copy for the recommended sign-in (not in the catalog). */
const NOUS = {
  name: 'Nous Portal',
  pitch: 'One subscription, 300+ frontier models — the recommended way to run Hermes',
} as const

/** The recommended sign-in. Signing in needs a method the wire does not have yet. */
const FeaturedProvider = ({ shell }: { readonly shell: 'portal' | 'classic' }) => {
  const { t } = useServices()
  return (
    <button className="s-provider-card" type="button">
      <span className="s-provider-copy">
        <span className="s-block-title">
          <img alt="" className="s-provider-logo" src={nousPortal} />
          <span className="s-provider-name">{NOUS.name}</span>{' '}
          <span className="s-provider-tag">
            <span aria-hidden className="s-dither" />
            {t.t('settings.localModels.recommended')}
          </span>
        </span>
        <p>{NOUS.pitch}</p>
      </span>
      {shell === 'portal' ? (
        <IconChevronRight aria-hidden className="s-provider-go" size={16} />
      ) : (
        <IconChevronRight className="s-provider-go" size={16} />
      )}
    </button>
  )
}

const MoreProviders = ({ shell }: { readonly shell: 'portal' | 'classic' }) => {
  const { t } = useServices()
  return (
    <button className="s-provider-more" type="button">
      <span>{t.t('settings.providers.connectAnother')}</span>
      {shell === 'portal' ? <IconChevronDown aria-hidden size={14} /> : <IconChevronDown size={14} />}
    </button>
  )
}

const Accounts = ({ shell }: { readonly shell: 'portal' | 'classic' }) => {
  const { t } = useServices()
  return (
    <div className={shell === 'portal' ? 's-section' : 's-accounts'}>
      <div className="s-section-head">
        {shell === 'portal' ? (
          <h3>{t.t('settings.providers.connectAccount')}</h3>
        ) : (
          <span className="s-block-title">
            <IconUser size={16} /> {t.t('settings.providers.connectAccount')}
          </span>
        )}
        <div className="s-section-aside">
          <button className="s-text-button" type="button">
            {t.t('settings.providers.haveApiKey')}
          </button>
        </div>
        <p>{t.t('settings.providers.intro')}</p>
      </div>
      {shell === 'portal' ? (
        <Card>
          <div className="s-provider-featured">
            <FeaturedProvider shell={shell} />
          </div>
          <div className="s-provider-actions">
            <MoreProviders shell={shell} />
          </div>
        </Card>
      ) : (
        <>
          <FeaturedProvider shell={shell} />
          <MoreProviders shell={shell} />
        </>
      )}
    </div>
  )
}

export const ProvidersPage = ({ shell, page }: PageViewProps) => {
  const { t } = useServices()
  const def = tabDef('providers')
  const current = subpageOf(def, page)?.id
  const body = current === 'accounts' ? <Accounts shell={shell} /> : null
  return shell === 'portal' ? (
    <>
      <PortalTabs def={def} page={page} title={t.t('settings.nav.providers')} />
      <AppliesTo />
      {body}
    </>
  ) : (
    <>
      <AppliesTo />
      {body}
    </>
  )
}

type Connections = ResultOf<'connections.list'>
type Kind = 'local' | 'remote' | 'cloud' | 'ssh'

const useConnections = (): Connections | null => {
  const { bridge } = useServices()
  const [view, setView] = useState<Connections | null>(null)
  useEffect(() => {
    let live = true
    bridge.invoke('connections.list').then(
      next => live && setView(next),
      () => undefined,
    )
    const off = bridge.on('connections.changed', setView)
    return () => {
      live = false
      off()
    }
  }, [bridge])
  return view
}

const ModeCard = ({
  title,
  description,
  icon,
  pressed,
  onPick,
  shell,
  more,
  kind,
}: {
  readonly title: string
  readonly description: string
  readonly icon: ReactNode
  readonly pressed: boolean
  readonly onPick: () => void
  readonly shell: 'portal' | 'classic'
  readonly more: boolean
  readonly kind: Kind
}) =>
  shell === 'portal' ? (
    <button aria-pressed={pressed} className="s-mode-card" data-mode={kind} onClick={onPick} type="button">
      <span aria-hidden className="s-mode-art" />
      <span className="s-block-title">
        {title}
        {(kind === 'remote' || kind === 'ssh') && (
          <span aria-hidden className="s-mode-help">
            <IconHelpCircle size={14} />
          </span>
        )}
      </span>{' '}
      <span className="s-mode-desc">{description}</span>
    </button>
  ) : (
    <button className="s-mode-card" data-pressed={pressed} onClick={onPick} type="button">
      <span className="s-mode-head">
        {icon}
        <span className="s-block-title">{title}</span>
        {kind === 'remote' || kind === 'ssh' ? (
          <span className="s-mode-help">
            <IconHelpCircle size={14} />
          </span>
        ) : (
          more && <IconChevronRight className="s-mode-go" size={14} />
        )}
      </span>
      <p>{description}</p>
    </button>
  )

export const GatewayPage = ({ shell, page }: PageViewProps) => {
  const { t, bridge } = useServices()
  const view = useConnections()
  const primary = view?.connections.find(connection => connection.id === view.primary)
  const [picked, setPicked] = useState<Kind | null>(null)
  const mode: Kind = picked ?? primary?.kind ?? 'local'
  if (shell === 'classic' && page !== null && page !== 'connection') return null
  const save = (reconnect: boolean) => {
    const target = view?.connections.find(connection => connection.kind === mode)
    if (target !== undefined && reconnect) void bridge.invoke('connections.setPrimary', { id: target.id })
  }
  const portal = shell === 'portal'
  const cards: readonly {
    readonly kind: Kind
    readonly title: string
    readonly description: string
    readonly icon: ReactNode
  }[] = portal
    ? [
        {
          kind: 'cloud',
          title: t.t('settings.gateway.cloudTitle'),
          description: t.t('settings.gateway.cloudDesc'),
          icon: <IconCloud size={16} />,
        },
        {
          kind: 'remote',
          title: t.t('settings.gateway.remoteTitle'),
          description: t.t('settings.gateway.remoteDesc'),
          icon: <IconWorld size={16} />,
        },
        {
          kind: 'ssh',
          title: t.t('settings.gateway.sshTitle'),
          description: t.t('settings.gateway.sshDesc'),
          icon: <IconTerminal2 size={16} />,
        },
        {
          kind: 'local',
          title: t.t('settings.gateway.localTitle'),
          description: t.t('settings.gateway.localDesc'),
          icon: <IconDeviceDesktop size={16} />,
        },
      ]
    : [
        {
          kind: 'local',
          title: t.t('settings.gateway.localTitle'),
          description: t.t('settings.gateway.localDesc'),
          icon: <IconDeviceDesktop size={14} />,
        },
        {
          kind: 'cloud',
          title: t.t('settings.gateway.cloudTitle'),
          description: t.t('settings.gateway.cloudDesc'),
          icon: <IconCloud size={14} />,
        },
        {
          kind: 'remote',
          title: t.t('settings.gateway.remoteTitle'),
          description: t.t('settings.gateway.remoteDesc'),
          icon: <IconServer size={14} />,
        },
        {
          kind: 'ssh',
          title: t.t('settings.gateway.sshTitle'),
          description: t.t('settings.gateway.sshDesc'),
          icon: <IconTerminal2 size={14} />,
        },
      ]
  return (
    <div className="s-stack">
      <section className={portal ? 's-section' : 's-mode-classic'}>
        {portal ? (
          <div className="s-section-head">
            <h3>{t.t('settings.gateway.modeTitle')}</h3>
          </div>
        ) : (
          <span className="s-mode-title">{t.t('settings.gateway.modeTitle')}</span>
        )}
        <div className="s-mode-cards">
          {cards.map(card => (
            <ModeCard
              description={card.description}
              icon={card.icon}
              key={card.kind}
              kind={card.kind}
              more={card.kind !== 'cloud'}
              onPick={() => setPicked(card.kind)}
              pressed={mode === card.kind}
              shell={shell}
              title={card.title}
            />
          ))}
        </div>
      </section>
      <div className="s-toolbar s-mode-save">
        <Button onClick={() => save(false)} tone="ghost">
          {t.t('settings.gateway.saveForRestart')}
        </Button>
        <Button onClick={() => save(true)} size="sm" tone="primary">
          {t.t('settings.gateway.saveAndReconnect')}
        </Button>
      </div>
      {!portal && (
        <SettingRow
          control={
            <button
              className="s-button"
              data-tone="ghost"
              onClick={() => bridge.send('log.reveal')}
              type="button"
            >
              <IconFileText size={14} />
              {t.t('settings.gateway.openLogs')}
            </button>
          }
          description={t.t('settings.gateway.diagnosticsDesc')}
          label={t.t('settings.gateway.diagnostics')}
        />
      )}
    </div>
  )
}
