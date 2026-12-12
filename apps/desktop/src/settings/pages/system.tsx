/**
 * System (portal): this machine's Hermes at a glance, from the wire: whether messaging runs
 * (`gateway.status`), the agent's memory files (`memory.get`), and the maintenance actions.
 */

import type { GatewayStatus } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { useMachineStatus } from '../../gateways/machine-status'
import { Button, Card, Section } from '../blocks'
import { Logs } from '../logs'
import { Startup } from '../startup'
import { Maintenance } from '../maintenance'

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

/** Whether messaging runs on the window's own profile server. */
export const useGateway = () => {
  const services = useServices()
  const busy = useStore(services.confirmRestart)
  const [gateway, setGateway] = useState<GatewayStatus | null>(null)
  const machine = useMachineStatus()
  const { online } = machine
  useEffect(() => {
    if (!online || busy) return
    let active = true
    void services.backends
      .client()
      .then(client => client.call('gateway.status'))
      .then(
        status => active && setGateway(status),
        () => active && setGateway(null),
      )
    return () => {
      active = false
    }
  }, [services.backends, online, busy])
  const restart = () => services.confirmRestart.set(true)
  const count = useWire(async () => {
    const page = await (await services.backends.client()).call('sessions.list', { limit: 50 })
    const since = services.clock() / 1000 - 300
    return page.sessions.filter(session => !session.ended && session.last_active_at > since).length
  })
  return { gateway: online ? gateway : null, busy, restart, count, machine }
}

/** The version the window's backend said hello with. */
export const useServerVersion = (): string | null => {
  const { backends } = useServices()
  return useWire<string | null>(async () => (await backends.client()).hello?.server_version ?? null)
}

export const SystemPage = () => {
  const { t } = useServices()
  const { gateway, busy, restart, count, machine } = useGateway()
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
                <dd style={{ color: machine.online ? undefined : 'var(--ui-red)' }}>
                  <span aria-hidden className="s-fact-dot" />
                  {machine.connection}
                </dd>
              </div>
              <div>
                <dt>{t.t('shell.gatewayMenu.inferenceLabel')}</dt>
                <dd style={{ color: machine.ready ? undefined : 'var(--ui-red)' }}>
                  <span aria-hidden className="s-fact-dot" />
                  {machine.inference}
                </dd>
              </div>
            </dl>
            {gateway && (
              <div className="s-sys-line">
                {t.t(gateway.running ? 'commandCenter.gatewayRunning' : 'commandCenter.gatewayStopped')}
              </div>
            )}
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
      <Startup />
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
