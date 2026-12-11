/**
 * Machines/Gateways: which backend this app dials (`connections.*` over IPC). "Save for next
 * restart" makes the choice primary for the next launch and keeps this one on its target
 * (`now: false`); "Save and reconnect" re-dials now.
 */

import type { ResultOf } from '@hermes/desktop-ipc'
import {
  IconChevronRight,
  IconCloud,
  IconDeviceDesktop,
  IconFileText,
  IconHelpCircle,
  IconServer,
  IconTerminal2,
  IconWorld,
} from '@tabler/icons-react'
import { useEffect, useState, type ReactNode } from 'react'

import { useServices } from '../../app/services'
import { Button, EmptyState } from '../blocks'
import { SettingRow } from '../row'
import type { PageViewProps } from './views'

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
  // Updating Hermes on an SSH host from here is not kept (the host's Hermes updates itself).
  if (page === 'managed-updates')
    return (
      <EmptyState
        description={t.t('settings.subpages.gatewayManagedUpdatesUnavailable')}
        title={t.t('settings.managedUpdates.title')}
      />
    )
  if (shell === 'classic' && page !== null && page !== 'connection') return null
  const save = (reconnect: boolean) => {
    const target = view?.connections.find(connection => connection.kind === mode)
    if (target !== undefined) void bridge.invoke('connections.setPrimary', { id: target.id, now: reconnect })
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
