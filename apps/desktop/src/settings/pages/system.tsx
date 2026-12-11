/**
 * System (portal): this machine's Hermes at a glance, from the wire: whether messaging runs
 * (`gateway.status`), the agent's memory files (`memory.get`), and the maintenance actions.
 * Running doctor, audits, backups or the curator needs methods the wire does not have yet; the
 * buttons are drawn as main draws them.
 */

import type { GatewayStatus, Memory } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import type { MessageKey } from '../../i18n/types'
import { Button, Card, Section } from '../blocks'
import { SettingRow } from '../row'
import { MemoryLayers } from './config-custom'

/** Main's own English for the machine's name here (not in the catalog). */
const MACHINE = 'Hermes machine'

const useWire = <T,>(read: () => Promise<T>): T | null => {
  const [value, setValue] = useState<T | null>(null)
  useEffect(() => {
    let live = true
    read().then(
      next => live && setValue(next),
      () => undefined,
    )
    return () => {
      live = false
    }
    // oxlint-disable-next-line react-hooks/exhaustive-deps -- read once per page view
  }, [])
  return value
}

const size = (text: string | undefined, empty: string): string =>
  text === undefined || text.length === 0 ? empty : `${new TextEncoder().encode(text).length} B`

/** Whether messaging runs on the window's own profile server. */
export const useGateway = (): GatewayStatus | null => {
  const { backends } = useServices()
  return useWire<GatewayStatus>(async () => (await backends.client()).call('gateway.status'))
}

/** The version the window's backend said hello with. */
export const useServerVersion = (): string | null => {
  const { backends } = useServices()
  return useWire<string | null>(async () => (await backends.client()).hello?.server_version ?? null)
}

const ACTIONS: readonly (readonly [MessageKey, MessageKey])[] = [
  ['commandCenter.maintenance.doctor', 'commandCenter.maintenance.doctorDesc'],
  ['commandCenter.maintenance.securityAudit', 'commandCenter.maintenance.securityAuditDesc'],
  ['commandCenter.maintenance.debugShare', 'commandCenter.maintenance.debugShareDesc'],
  ['commandCenter.maintenance.backup', 'commandCenter.maintenance.backupDesc'],
]

/** Diagnostics, the curator and the memory files: the portal's Troubleshooting card and the
 *  classic Command Center's Maintenance section. */
export const Maintenance = () => {
  const { t, backends } = useServices()
  const memory = useWire<Memory>(async () => (await backends.client()).call('memory.get'))
  const empty = t.t('commandCenter.maintenance.empty')
  return (
    <>
      <div className="s-subhead">{t.t('commandCenter.maintenance.runOps')}</div>
      {ACTIONS.map(([title, description]) => (
        <SettingRow
          control={<Button>{t.t(title)}</Button>}
          description={t.t(description)}
          key={title}
          label={t.t(title)}
        />
      ))}
      <div className="s-subhead">{t.t('commandCenter.maintenance.curator')}</div>
      <SettingRow
        badge={
          <span className="s-pill" data-tone="good">
            {t.t('commandCenter.maintenance.curatorActive')}
          </span>
        }
        control={
          <>
            <Button>{t.t('commandCenter.maintenance.pause')}</Button>
            <Button>{t.t('commandCenter.maintenance.runNow')}</Button>
          </>
        }
        description={`${t.t('commandCenter.maintenance.curatorDesc')} · ${t.t('commandCenter.maintenance.curatorNeverRan')}`}
        label={t.t('commandCenter.maintenance.curator')}
      />
      <div className="s-subhead">{t.t('commandCenter.maintenance.memoryData')}</div>
      <MemoryLayers summary />
      <SettingRow
        control={
          <Button disabled={(memory?.memory ?? '') === ''}>
            {t.t('commandCenter.maintenance.resetMemory')}
          </Button>
        }
        label={
          <>
            {t.t('commandCenter.maintenance.memoryFile')}
            <span className="s-note">{size(memory?.memory, empty)}</span>
          </>
        }
      />
      <SettingRow
        control={
          <Button disabled={(memory?.user ?? '') === ''}>{t.t('commandCenter.maintenance.resetUser')}</Button>
        }
        label={
          <>
            {t.t('commandCenter.maintenance.userFile')}
            <span className="s-note">{size(memory?.user, empty)}</span>
          </>
        }
      />
    </>
  )
}

export const SystemPage = () => {
  const { t } = useServices()
  const gateway = useGateway()
  const version = useServerVersion()
  return (
    <div className="s-stack">
      <Section title={t.t('commandCenter.status')}>
        <Card>
          <SettingRow control={<Button>{t.t('commandCenter.restartGateway')}</Button>} label={MACHINE} />
          <dl className="s-facts">
            <dt>{t.t('shell.gatewayMenu.connectionLabel')}</dt>
            <dd>{t.t('shell.gatewayMenu.connected')}</dd>
            <dt>{t.t('shell.gatewayMenu.inferenceLabel')}</dt>
            <dd>{t.t('shell.gatewayMenu.inferenceReady')}</dd>
          </dl>
          <div className="s-status-line">
            <span>
              {t.t(
                gateway?.running === true ? 'commandCenter.gatewayRunning' : 'commandCenter.gatewayStopped',
              )}
            </span>{' '}
            <span className="s-note">{`${t.t('commandCenter.versionLabel')} ${version ?? 'unknown'} · ${t.t('commandCenter.activeChats')} 0`}</span>{' '}
            <span className="s-block-title">{t.t('shell.gatewayMenu.recentActivity')}</span>
          </div>
          <p className="s-note">{t.t('commandCenter.noLogs')}</p>
          <div className="s-toolbar s-toolbar-start">
            <Button>{t.t('shell.statusbar.agents')}</Button>
            <Button>{t.t('shell.statusbar.webhooks')}</Button>
          </div>
        </Card>
      </Section>
      <Section title={t.t('commandCenter.troubleshooting')}>
        <Card>
          <Maintenance />
        </Card>
      </Section>
      <details className="s-disclosure">
        <summary>{t.t('commandCenter.logs')}</summary>
      </details>
    </div>
  )
}
