/**
 * System (portal): this machine's Hermes at a glance, from the wire: whether messaging runs
 * (`gateway.status`), the agent's memory files (`memory.get`), and the maintenance actions.
 * Running doctor, audits, backups or the curator needs methods the wire does not have yet; the
 * buttons are drawn as main draws them.
 */

import type { GatewayStatus, Memory } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import type { MessageKey } from '../../i18n/types'
import { Button, Card, Section } from '../blocks'
import { restartGateway } from '../gateway'
import { Logs } from '../logs'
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
export const useGateway = () => {
  const services = useServices()
  const [busy, setBusy] = useState(false)
  const [updated, setUpdated] = useState<GatewayStatus | null>(null)
  const gateway = useWire<GatewayStatus>(async () =>
    (await services.backends.client()).call('gateway.status'),
  )
  const restart = (): void => {
    if (busy) return
    setBusy(true)
    void restartGateway(services)
      .then(setUpdated)
      .finally(() => setBusy(false))
  }
  const count = useWire(async () => {
    const page = await (await services.backends.client()).call('sessions.list', { limit: 50 })
    const since = services.clock() / 1000 - 300
    return page.sessions.filter(session => !session.ended && session.last_active_at > since).length
  })
  const inference = useStore(services.models.state, state => {
    const catalog = state.value
    if (catalog === null) return null
    return catalog.providers.some(row => row.id === catalog.current?.provider && row.configured)
  })
  return { gateway: updated ?? gateway, busy, restart, count, inference }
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
        <div className="s-op" key={title}>
          <div className="s-op-copy">
            <div className="s-op-title">{t.t(title)}</div> <div className="s-op-desc">{t.t(description)}</div>
          </div>
          <button className="s-op-run" type="button">
            {t.t(title)}
          </button>
        </div>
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
  const { gateway, busy, restart, count, inference } = useGateway()
  const { backends, navigate } = useServices()
  const recent = useWire(async () =>
    (await backends.client()).call('logs.read', { file: 'gateway', lines: 5 }),
  )
  const version = useServerVersion()
  return (
    <div className="s-stack">
      <Section title={t.t('commandCenter.status')}>
        <Card>
          <div className="s-sys">
            <div className="s-sys-head">
              <div className="s-sys-name">{MACHINE}</div>
              <Button disabled={busy || !gateway?.running} onClick={restart}>
                {t.t('commandCenter.restartGateway')}
              </Button>
            </div>
            <dl className="s-facts">
              <div>
                <dt>{t.t('shell.gatewayMenu.connectionLabel')}</dt>
                <dd>
                  <span aria-hidden className="s-fact-dot" />
                  {t.t(
                    busy || gateway === null ? 'shell.gatewayMenu.connecting' : 'shell.gatewayMenu.connected',
                  )}
                </dd>
              </div>
              <div>
                <dt>{t.t('shell.gatewayMenu.inferenceLabel')}</dt>
                <dd>
                  <span aria-hidden className="s-fact-dot" />
                  {t.t(
                    inference === null
                      ? 'shell.gatewayMenu.checkingInference'
                      : inference
                        ? 'shell.gatewayMenu.inferenceReady'
                        : 'shell.gatewayMenu.inferenceNotReady',
                  )}
                </dd>
              </div>
            </dl>
            <div className="s-sys-line">
              {t.t(
                gateway?.running === true ? 'commandCenter.gatewayRunning' : 'commandCenter.gatewayStopped',
              )}
            </div>{' '}
            <div className="s-sys-meta">{`${t.t('commandCenter.versionLabel')} ${version ?? 'unknown'} · ${t.t('commandCenter.activeChats')} ${count ?? '…'}`}</div>{' '}
            <section className="s-sys-activity">
              <div className="s-sys-label">{t.t('shell.gatewayMenu.recentActivity')}</div>
              <p className="s-sys-meta">{recent?.lines.join('\n') || t.t('commandCenter.noLogs')}</p>
            </section>
            <div className="s-sys-links">
              <button
                className="s-sys-link"
                type="button"
                onClick={() => navigate({ kind: 'page', page: 'agents', query: {} })}
              >
                {t.t('shell.statusbar.agents')}
              </button>
              <button
                className="s-sys-link"
                type="button"
                onClick={() => navigate({ kind: 'page', page: 'messaging', query: {} })}
              >
                {t.t('shell.statusbar.webhooks')}
              </button>
            </div>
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
        <Logs />
      </details>
    </div>
  )
}
