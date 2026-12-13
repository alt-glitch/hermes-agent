/** The connected gateway and recent GUI activity for the window's own profile. */
import { useEffect, useMemo } from 'react'
import { createResource } from '../../core/latest'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { useMachineStatus } from '../../gateways/machine-status'
import { Button, Card, Section } from '../blocks'
import { Logs } from '../logs'
import { Startup } from '../startup'
import { Maintenance } from '../maintenance'

/** Main's own English for the machine's name here (not in the catalog). */
const MACHINE = 'Hermes machine'

const describe = (error: unknown) => (error instanceof Error ? error.message : String(error))
const recentActivity = (lines: readonly string[]) =>
  lines
    .map(line => line.trim())
    .filter(line => line && !/\bws (?:accepted|closed|response sent|ping|pong)\b/i.test(line))
    .slice(-8)
    .map(line =>
      line.replace(/^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}[,.\d]*\s+/, '').replace(/^\[[^\]]+\]\s+/, ''),
    )
    .join('\n')

/** Keep the same recent-chat window as the machine status endpoint. Failure of
 * a decorative count or log must not hide the gateway's own status. */
const useSystem = () => {
  const { backends, clock, confirmRestart } = useServices()
  const busy = useStore(confirmRestart)
  const machine = useMachineStatus()
  const { online } = machine
  const resource = useMemo(
    () =>
      createResource(async (_, signal) => {
        if (!online) throw new Error('The gateway is disconnected.')
        const client = await backends.client()
        signal.throwIfAborted()
        const hello = client.hello
        const [gateway, list, activity] = await Promise.allSettled([
          client.call('gateway.status'),
          client.call('sessions.list', { limit: 50 }),
          client.call('logs.read', { file: 'gui', lines: 20 }),
        ])
        if (!hello || client.hello !== hello || hello.profile !== backends.home())
          throw new Error('The gateway connection changed.')
        const since = clock() / 1000 - 300
        return {
          gateway: gateway.status === 'fulfilled' ? gateway.value : null,
          error: gateway.status === 'rejected' ? describe(gateway.reason) : null,
          count:
            list.status === 'fulfilled'
              ? list.value.sessions.filter(session => !session.ended && session.last_active_at > since).length
              : null,
          version: hello.server_version,
          recent: activity.status === 'fulfilled' ? recentActivity(activity.value.lines) : '',
          logError: activity.status === 'rejected' ? describe(activity.reason) : null,
        }
      }),
    [backends, clock, online],
  )
  const state = useStore(resource.state)
  const profile = backends.home()
  useEffect(() => {
    if (!online || busy) return
    const refresh = () => {
      if (!document.hidden && resource.state.get().status !== 'loading') void resource.load(profile)
    }
    void resource.load(profile)
    const timer = setInterval(refresh, 60_000)
    document.addEventListener('visibilitychange', refresh)
    window.addEventListener('focus', refresh)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', refresh)
      window.removeEventListener('focus', refresh)
    }
  }, [busy, online, profile, resource])
  const current = online && state.scope === profile && state.status !== 'failed' ? state.value : null
  const error = online && state.status === 'failed' ? describe(state.error) : current?.error
  return {
    current,
    error,
    busy,
    machine,
    restart: () => confirmRestart.set(true),
    retry: () => resource.load(profile),
  }
}

export const SystemPage = () => {
  const { t, navigate } = useServices()
  const { current, error, busy, machine, restart, retry } = useSystem()
  const gateway = current?.gateway
  return (
    <div className="s-stack">
      <Section title={t.t('commandCenter.status')}>
        <Card>
          <div className="s-sys">
            <div className="s-sys-head">
              <div className="s-sys-name">{MACHINE}</div>
              <Button disabled={busy} onClick={restart}>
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
            {error && (
              <p role="alert">
                {error}{' '}
                <button type="button" onClick={() => void retry()}>
                  {t.t('common.retry')}
                </button>
              </p>
            )}
            {gateway && (
              <div className="s-sys-line">
                {t.t(gateway.running ? 'commandCenter.gatewayRunning' : 'commandCenter.gatewayStopped')}
              </div>
            )}
            <div className="s-sys-meta">{`${t.t('commandCenter.versionLabel')} ${current?.version ?? 'unknown'} · ${t.t('commandCenter.activeChats')} ${current?.count ?? '…'}`}</div>{' '}
            <section className="s-sys-activity">
              <div className="s-sys-label">{t.t('shell.gatewayMenu.recentActivity')}</div>
              {current?.logError ? (
                <p role="alert">
                  {current.logError}{' '}
                  <button type="button" onClick={() => void retry()}>
                    {t.t('common.retry')}
                  </button>
                </p>
              ) : current?.recent ? (
                <div
                  className="s-sys-meta"
                  role="region"
                  aria-label={t.t('shell.gatewayMenu.recentActivity')}
                  tabIndex={0}
                >
                  {current.recent}
                </div>
              ) : (
                // main draws an empty log as a quiet line, not a scroll region.
                <p className="s-sys-meta">
                  {current
                    ? t.t('commandCenter.noLogs')
                    : machine.online
                      ? t.t('common.loading')
                      : machine.connection}
                </p>
              )}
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
