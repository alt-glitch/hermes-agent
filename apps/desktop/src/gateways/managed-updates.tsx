/**
 * Settings › Gateways › Managed updates (main's `managed-updates-section.tsx`): one Update button
 * per saved SSH host, one honest in-flight state (the run reports only at its end), then the
 * outcome, the receipt with the versions before and after, and which profiles came back.
 *
 * The state lives outside the page, so leaving Settings mid-run and coming back shows the run;
 * a second click while one runs joins it (main's in-flight map).
 */

import type { Bridge, ManagedUpdateResult, SavedConnection } from '@hermes/desktop-ipc'
import { IconDownload, IconLoader2 } from '@tabler/icons-react'
import { useSyncExternalStore } from 'react'

import { useServices } from '../app/services'
import { Button, Card, Note, Section } from '../settings/blocks'
import { SettingRow } from '../settings/row'
import { useGateways } from './use-gateways'

type Status = 'updating' | 'updated' | 'partial' | 'refused' | 'failed'

interface RunState {
  readonly status: Status
  readonly result: ManagedUpdateResult | null
  readonly message: string | null
}

const BUSY = /already in progress/i

const states = new Map<string, RunState>()
const running = new Map<string, Promise<void>>()
const listeners = new Set<() => void>()
let snapshot: ReadonlyMap<string, RunState> = new Map()

const publish = (id: string, state: RunState): void => {
  states.set(id, state)
  snapshot = new Map(states)
  for (const listener of listeners) listener()
}

const subscribe = (listener: () => void): (() => void) => {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

const statusOf = (result: ManagedUpdateResult): Status => {
  if (result.ok) return 'updated'
  if (result.outcome === 'refused') return 'refused'
  return result.outcome === 'restore-failed' ? 'partial' : 'failed'
}

export function runManagedUpdate(bridge: Bridge, id: string): Promise<void> {
  const existing = running.get(id)
  if (existing) return existing
  publish(id, { status: 'updating', result: null, message: null })
  const run = bridge
    .invoke('connections.updateManaged', { id })
    .then(
      result => publish(id, { status: statusOf(result), result, message: result.message }),
      (error: unknown) =>
        publish(id, {
          status: 'failed',
          result: null,
          message: error instanceof Error ? error.message : String(error),
        }),
    )
    .finally(() => running.delete(id))
  running.set(id, run)
  return run
}

const target = (row: SavedConnection): string | null =>
  row.host === null ? null : row.user === null ? row.host : `${row.user}@${row.host}`

export const ManagedUpdates = () => {
  const { t, bridge } = useServices()
  const { view, failed } = useGateways(bridge)
  const runs = useSyncExternalStore(subscribe, () => snapshot)
  const title = t.t('settings.managedUpdates.title')
  if (!view && !failed) return <Note>{t.t('settings.gateway.loading')}</Note>
  const hosts = view?.connections.filter(row => row.kind === 'ssh') ?? []
  if (failed || hosts.length === 0)
    return (
      <Section title={title}>
        <Note>
          {failed ? t.t('settings.gateway.failedLoad') : t.t('settings.subpages.gatewayManagedUpdatesEmpty')}
        </Note>
      </Section>
    )
  const label = (state: RunState): string => {
    switch (state.status) {
      case 'updating':
        return t.t('settings.managedUpdates.updating')
      case 'updated':
        return t.t('settings.managedUpdates.updated')
      case 'partial':
        return t.t('settings.managedUpdates.partial')
      case 'refused':
        return BUSY.test(state.message ?? '')
          ? t.t('settings.managedUpdates.alreadyRunning')
          : t.t('settings.managedUpdates.refused')
      case 'failed':
        return t.t('settings.managedUpdates.failed')
    }
  }
  const receipt = (result: ManagedUpdateResult): string => {
    const parts = [
      t.t('settings.managedUpdates.receipt', {
        id: result.correlationId.slice(0, 8),
        outcome: result.outcome,
      }),
    ]
    if (result.preVersion !== null && result.postVersion !== null)
      parts.push(
        t.t('settings.managedUpdates.receiptVersions', { pre: result.preVersion, post: result.postVersion }),
      )
    return parts.join(' · ')
  }
  return (
    <Section description={t.t('settings.managedUpdates.intro')} title={title}>
      <Card>
        {hosts.map(row => {
          const state = runs.get(row.id)
          const updating = state?.status === 'updating'
          const result = state?.result ?? null
          const restored = result?.scopes.filter(scope => scope.restored).map(scope => scope.profile) ?? []
          const lost = result?.scopes.filter(scope => !scope.restored) ?? []
          return (
            <div
              className="s-managed-update"
              data-connection={row.id}
              data-status={state?.status}
              key={row.id}
            >
              <SettingRow
                badge={
                  state && (
                    <span
                      className="s-pill"
                      data-tone={updating || state.status === 'updated' ? 'good' : 'warn'}
                    >
                      {label(state)}
                    </span>
                  )
                }
                control={
                  <Button disabled={updating} onClick={() => void runManagedUpdate(bridge, row.id)} size="sm">
                    {updating ? <IconLoader2 className="s-spin" size={14} /> : <IconDownload size={14} />}
                    {updating
                      ? t.t('settings.managedUpdates.updating')
                      : t.t('settings.managedUpdates.update')}
                  </Button>
                }
                description={target(row) ?? t.t('settings.managedUpdates.sshConnection')}
                label={row.label}
                status={
                  state && (
                    <span className="s-managed-update-detail">
                      {updating && <span>{t.t('settings.managedUpdates.progress')}</span>}
                      {!updating && state.message !== null && <span>{state.message}</span>}
                      {result !== null && result.outcome !== 'refused' && (
                        <span className="s-managed-update-receipt">{receipt(result)}</span>
                      )}
                      {restored.length > 0 && (
                        <span>
                          {t.t('settings.managedUpdates.scopesRestored', { profiles: restored.join(', ') })}
                        </span>
                      )}
                      {lost.map(scope => (
                        <span key={scope.profile}>
                          {t.t('settings.managedUpdates.scopeNotRestored', {
                            profile: scope.profile,
                            error: scope.error ?? t.t('settings.managedUpdates.failed'),
                          })}
                        </span>
                      ))}
                    </span>
                  )
                }
              />
            </div>
          )
        })}
      </Card>
    </Section>
  )
}
