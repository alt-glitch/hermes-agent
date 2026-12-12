import type { ConnectionsView, SavedConnection } from '@hermes/desktop-ipc'
import { useState } from 'react'
import { useServices } from '../app/services'
import { ConfirmDialog } from '../menus/dialogs'
import { Button, Card, Section } from '../settings/blocks'
import { SettingRow } from '../settings/row'
import { Toggle } from '../settings/controls'
import { checked, reachable, useGatewayAction } from './use-gateways'

interface RegistryProps {
  readonly view: ConnectionsView
  readonly edit: (row: SavedConnection | null) => void
}

export const Feedback = ({ action }: { readonly action: ReturnType<typeof useGatewayAction>['action'] }) => {
  if (!('message' in action) || !action.message) return null
  return (
    <div className="s-note gateway-feedback" role={action.state === 'error' ? 'alert' : 'status'}>
      {action.message}
    </div>
  )
}

const GatewayRow = ({ view, edit, row }: RegistryProps & { readonly row: SavedConnection }) => {
  const services = useServices()
  const { t, bridge, backends } = services
  const { action, run, busy } = useGatewayAction()
  const [remove, setRemove] = useState(false)
  const active = view.active === row.id
  const primary = view.primary === row.id
  const id = row.id
  const test = async () => {
    reachable(await bridge.invoke('connections.test', { id }))
    return t.t('settings.connections.testOk')
  }
  const choose = (makePrimary: boolean) =>
    run(async () => {
      await test()
      if (makePrimary) checked(await bridge.invoke('connections.setPrimary', { id, now: false }))
      else if (active) await backends.reconnect(backends.home())
      else checked(await bridge.invoke('connections.select', { id }))
      return t.t(makePrimary ? 'settings.gateway.savedMessage' : 'shell.gatewayMenu.connected')
    })
  const authorize = () =>
    run(async () => {
      if (row.signedIn) await bridge.invoke('connections.signOut', { id })
      else checked(await bridge.invoke('connections.signIn', { id }))
      return t.t(row.signedIn ? 'settings.gateway.signedOutTitle' : 'settings.gateway.signedIn')
    })
  const subtitle = row.url ?? row.host ?? t.t('settings.gateway.localTitle')
  return (
    <div className="gateway-row" role="group" aria-label={row.label} data-gateway={id}>
      <div>
        <div className="s-row-title">
          <strong>{row.label}</strong>
          {active && (
            <span className="s-pill" data-tone="good">
              {t.t('settings.connections.currentPill')}
            </span>
          )}
          {primary && <span className="s-pill">{t.t('settings.connections.primaryPill')}</span>}
        </div>
        <div className="s-row-desc">{subtitle}</div>
        <Feedback action={action} />
      </div>
      <div className="gateway-tools">
        <Button size="sm" disabled={busy} onClick={() => run(test)}>
          {t.t('settings.connections.testConnection')}
        </Button>
        {row.authMode === 'oauth' && row.kind === 'remote' && (
          <Button size="sm" disabled={busy} onClick={authorize}>
            {t.t(row.signedIn ? 'settings.gateway.signOut' : 'settings.gateway.signIn')}
          </Button>
        )}
        <Button size="sm" disabled={busy} onClick={() => choose(false)}>
          {t.t(active ? 'shell.gatewayMenu.reconnectDevice' : 'common.connect')}
        </Button>
        {!primary && (
          <Button size="sm" disabled={busy} onClick={() => choose(true)}>
            {t.t('settings.connections.makePrimary')}
          </Button>
        )}
        <Button size="sm" disabled={busy} onClick={() => edit(row)}>
          {t.t('settings.connections.editConnection')}
        </Button>
        {row.kind !== 'local' && (
          <Button size="sm" disabled={busy} onClick={() => setRemove(true)}>
            {t.t('settings.connections.removeConnection')}
          </Button>
        )}
      </div>
      <ConfirmDialog
        open={remove}
        onOpenChange={setRemove}
        title={t.t('settings.connections.removeConfirmTitle')}
        description={t.t('settings.connections.removeConfirmDesc', { label: row.label })}
        confirmLabel={t.t('settings.connections.removeConnection')}
        busyLabel={t.t('settings.connections.saving')}
        failedLabel={t.t('settings.connections.removeFailed')}
        onConfirm={async () => {
          checked(await bridge.invoke('connections.remove', { id }))
        }}
      />
    </div>
  )
}

export const Registry = ({ view, edit }: RegistryProps) => {
  const { t, bridge } = useServices()
  const { action, run, busy } = useGatewayAction()
  const [search, setSearch] = useState('')
  const query = view.connections.length >= 6 ? search.trim().toLowerCase() : ''
  const rows = view.connections.filter(row =>
    [row.label, row.host, row.url, row.kind].some(value => value?.toLowerCase().includes(query)),
  )
  const title = t.t('settings.connections.launchModeTitle')
  return (
    <Section
      title={t.t('settings.connections.title')}
      region
      aside={
        <Button size="sm" onClick={() => edit(null)}>
          {t.t('settings.connections.addConnection')}
        </Button>
      }
    >
      <Card>
        {view.connections.length >= 6 && (
          <input
            className="s-input"
            type="search"
            value={search}
            onChange={e => setSearch(e.target.value)}
            placeholder={t.t('settings.connections.searchPlaceholder')}
          />
        )}
        {rows.map(row => (
          <GatewayRow key={row.id} view={view} row={row} edit={edit} />
        ))}
        {rows.length === 0 && <div className="s-note">{t.t('settings.connections.noSearchResults')}</div>}
      </Card>
      <SettingRow
        label={title}
        description={t.t('settings.connections.launchModeDesc')}
        control={
          <Toggle
            label={title}
            checked={view.launchMode === 'last-used'}
            disabled={busy}
            onChange={last =>
              run(async () => {
                checked(await bridge.invoke('connections.launchMode', last ? 'last-used' : 'primary'))
                return t.t('settings.gateway.savedTitle')
              })
            }
          />
        }
      />
      <Feedback action={action} />
    </Section>
  )
}
