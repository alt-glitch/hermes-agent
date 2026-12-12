import type { CloudDiscovery, CloudMachine, ConnectionsView } from '@hermes/desktop-ipc'
import { useEffect, useState } from 'react'
import { useServices } from '../app/services'
import { ConfirmDialog } from '../menus/dialogs'
import { Button, Card, Note, Section } from '../settings/blocks'
import { Feedback } from './registry'
import { checked, reachable, useGatewayAction } from './use-gateways'

const Machine = ({
  machine,
  accountId,
  view,
}: {
  readonly machine: CloudMachine
  readonly accountId: string
  readonly view: ConnectionsView
}) => {
  const { t, bridge, backends } = useServices()
  const { run, action, busy } = useGatewayAction()
  const [confirm, setConfirm] = useState(false)
  const row = view.connections.find(
    item => item.cloudLink?.accountId === accountId && item.cloudLink.machineId === machine.id,
  )
  const exists = !!machine.url && machine.status !== 'STARTING'
  const active = view.active === row?.id
  const open = () =>
    run(async () => {
      if (!row) {
        checked(await bridge.invoke('cloud.reconnect', { accountId, machineId: machine.id }))
        return t.t('features.cloudMachines.saved')
      }
      const id = row.id
      reachable(await bridge.invoke('connections.test', { id }))
      if (active) await backends.reconnect(backends.home())
      else checked(await bridge.invoke('connections.select', { id }))
      return t.t('shell.gatewayMenu.connected')
    })
  const state = machine.sleeping
    ? t.t('features.cloudMachines.status.sleeping')
    : machine.status === 'RUNNING'
      ? t.t('features.cloudMachines.status.running')
      : machine.status === 'STARTING'
        ? t.t('features.cloudMachines.status.starting')
        : machine.status === 'STOPPED'
          ? t.t('features.cloudMachines.status.stopped')
          : machine.status
  return (
    <div className="gateway-row" role="group" aria-label={machine.name} data-cloud-machine={machine.id}>
      <div>
        <div className="s-row-title">
          <strong>{machine.name}</strong>
          <span className="s-pill">{state}</span>
          {exists && (
            <span className="s-pill">
              {t.t(
                active
                  ? 'settings.connections.currentPill'
                  : row
                    ? 'features.cloudMachines.saved'
                    : 'features.cloudMachines.disconnected',
              )}
            </span>
          )}
        </div>
        <div className="s-row-desc">{machine.url}</div>
        {busy && machine.sleeping && (
          <div role="status">{t.t('features.cloudMachines.waking', { label: machine.name })}</div>
        )}
        <Feedback action={action} />
      </div>
      <div className="gateway-tools">
        {exists && (
          <Button size="sm" disabled={busy} onClick={open}>
            {t.t(row && !active ? 'common.connect' : 'features.cloudMachines.reconnect')}
          </Button>
        )}
        {row && (
          <Button size="sm" disabled={busy} onClick={() => setConfirm(true)}>
            {t.t('features.cloudMachines.disconnect')}
          </Button>
        )}
      </div>
      {row && (
        <ConfirmDialog
          open={confirm}
          onOpenChange={setConfirm}
          title={t.t('features.cloudMachines.disconnectConfirmTitle')}
          description={t.t('features.cloudMachines.disconnectConfirmDesc', {
            active: String(active),
            label: row.label,
          })}
          confirmLabel={t.t('features.cloudMachines.disconnect')}
          busyLabel={t.t('settings.connections.saving')}
          failedLabel={t.t('features.cloudMachines.disconnectFailed')}
          onConfirm={async () => {
            checked(await bridge.invoke('connections.remove', { id: row.id }))
            setConfirm(false)
          }}
        />
      )}
    </div>
  )
}

export const CloudMachines = ({ view }: { readonly view: ConnectionsView }) => {
  const { bridge, t } = useServices()
  const [list, setList] = useState<CloudDiscovery | null>(null)
  const [request, refresh] = useState(0)
  useEffect(() => {
    let live = true
    void bridge.invoke('cloud.discover').then(
      result => live && setList(result),
      () => live && setList({ ok: false, message: t.t('features.cloudMachines.loadFailed') }),
    )
    return () => {
      live = false
    }
  }, [bridge, request, t])
  return (
    <Section
      region
      title={
        list?.ok && list.team
          ? t.t('features.cloudMachines.rowTeam', { team: list.team })
          : t.t('features.cloudMachines.title')
      }
      description={t.t('features.cloudMachines.desc')}
      aside={
        <Button
          size="sm"
          disabled={!list}
          onClick={() => {
            setList(null)
            refresh(n => n + 1)
          }}
        >
          {t.t('features.cloudMachines.refresh')}
        </Button>
      }
    >
      <Card>
        {!list ? (
          <Note>{t.t('features.cloudMachines.loading')}</Note>
        ) : !list.ok ? (
          <div className="s-note" role="alert">
            {list.message}
          </div>
        ) : list.machines.length === 0 ? (
          <Note>{t.t('features.cloudMachines.noMachines')}</Note>
        ) : (
          list.machines.map(machine => (
            <Machine key={machine.id} machine={machine} accountId={list.accountId} view={view} />
          ))
        )}
      </Card>
    </Section>
  )
}
