/**
 * The classic status bar's backend item and its menu: the connection's state, and the three
 * things a user does about it (reconnect, open the system panel, restart the gateway).
 */

import { IconCommand, IconPower, IconRefresh, IconWaveSine } from '@tabler/icons-react'
import { DropdownMenu } from 'radix-ui'
import { useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { checked, reachable, useGateways } from '../gateways/use-gateways'
import { restartGateway } from '../settings/gateway'
import { ConfirmDialog } from './dialogs'
import { MenuEntries } from './menu'
import './backend-menu.css'

export const BackendMenu = ({ className, label }: { readonly className: string; readonly label: string }) => {
  const services = useServices()
  const { t, bridge, navigate, models, backends, toasts } = services
  const { view } = useGateways(bridge)
  const active = view?.connections.find(row => row.id === view.active)
  const [confirming, setConfirming] = useState(false)
  const switchTo = async (id: string) => {
    try {
      if (id === backends.connection) {
        await backends.reconnect(backends.home())
        toasts.show({ kind: 'success', message: t.t('shell.gatewayMenu.connected') })
      } else {
        reachable(await bridge.invoke('connections.test', { id }))
        checked(await bridge.invoke('connections.select', { id }))
      }
    } catch (error) {
      toasts.show({
        kind: 'error',
        title: t.t('settings.gateway.applyFailed'),
        message: error instanceof Error ? error.message : String(error),
      })
    }
  }
  // The shell draws only over a backend it reached; whether a model is set decides inference.
  const inference = useStore(models.state, state => (state.value?.current ?? null) !== null)
  return (
    <>
      <DropdownMenu.Root>
        <DropdownMenu.Trigger className={className} type="button">
          <IconWaveSine size={12} />
          {active && (view?.connections.length ?? 0) > 1 ? active.label : label}
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content
            align="start"
            className="backend-menu"
            collisionPadding={8}
            side="top"
            sideOffset={4}
          >
            <div className="backend-menu-row">
              <div className="backend-menu-state">
                <span className="backend-menu-line">
                  <span aria-hidden className="backend-menu-dot" />
                  {t.t('shell.gatewayMenu.connected')}
                </span>
                <span className="backend-menu-line backend-menu-quiet">
                  <span aria-hidden className="backend-menu-dot" />
                  {t.t(
                    inference ? 'shell.gatewayMenu.inferenceReady' : 'shell.gatewayMenu.inferenceNotReady',
                  )}
                </span>
              </div>
              <div className="backend-menu-tools">
                <button
                  aria-label={t.t('shell.gatewayMenu.reconnectGateway')}
                  className="backend-menu-tool"
                  onClick={() => void switchTo(backends.connection)}
                  type="button"
                >
                  <IconRefresh size={12} />
                </button>
                <button
                  aria-label={t.t('shell.gatewayMenu.openSystem')}
                  className="backend-menu-tool"
                  onClick={() =>
                    navigate({ kind: 'page', page: 'command-center', query: { section: 'system' } })
                  }
                  type="button"
                >
                  <IconCommand size={12} />
                </button>
                <span aria-hidden className="backend-menu-divider" />
                <button
                  aria-label={t.t('commandCenter.restartGateway')}
                  className="backend-menu-tool"
                  onClick={() => setConfirming(true)}
                  type="button"
                >
                  <IconPower size={12} />
                </button>
              </div>
            </div>
            <MenuEntries
              entries={[
                ...(view?.override === null
                  ? view.connections
                      .filter(row => row.id !== view.active)
                      .map(row => ({
                        kind: 'item' as const,
                        key: row.id,
                        label: row.label,
                        icon: 'plug',
                        onSelect: () => void switchTo(row.id),
                      }))
                  : []),
                {
                  kind: 'item',
                  key: 'manage-gateways',
                  label: t.t('profiles.connectGateway'),
                  icon: 'settings-gear',
                  onSelect: () => navigate({ kind: 'page', page: 'settings', query: { tab: 'gateway' } }),
                },
              ]}
            />
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={t.t('shell.gatewayMenu.restartTitle')}
        description={t.t('shell.gatewayMenu.restartBody')}
        confirmLabel={t.t('commandCenter.restartGateway')}
        busyLabel={t.t('settings.gateway.restartingTitle')}
        failedLabel={t.t('commandCenter.gatewayRestartFailed')}
        onConfirm={async () => {
          if (!(await restartGateway(services))) throw new Error(t.t('commandCenter.gatewayRestartFailed'))
        }}
      />
    </>
  )
}
