/** Connection status and gateway actions on the active machine in Chats. */

import { IconCommand, IconPower, IconRefresh } from '@tabler/icons-react'
import { DropdownMenu } from 'radix-ui'
import { useId, useState } from 'react'

import { useServices } from '../app/services'
import { useMachineStatus } from '../gateways/machine-status'
import { checked, reachable, useGateways } from '../gateways/use-gateways'
import { PixelIcon } from '../ui/pixel-icon'
import { MenuEntries } from './menu'
import './backend-menu.css'

/**
 * The machine row's status slot (main `simplified-gateway-header.tsx`): the status text at rest, an
 * ellipsis in its place on hover or while open, both in one button named "Device details and
 * actions"; the status itself is announced from a live span beside it. It opens the machine's menu.
 */
export const BackendMenu = ({ label }: { readonly label: string }) => {
  const services = useServices()
  const { t, bridge, navigate, backends, toasts } = services
  const { view } = useGateways(bridge)
  const { online, connection, inference, ready } = useMachineStatus()
  const [reconnecting, setReconnecting] = useState(false)
  const switchTo = async (id: string) => {
    try {
      if (id === backends.connection) {
        setReconnecting(true)
        await backends.reconnect(backends.home())
        toasts.show({ kind: 'success', message: t.t('shell.gatewayMenu.connected') })
      } else {
        reachable(await bridge.invoke('connections.test', { id }))
        checked(await bridge.invoke('connections.select', { id }))
      }
    } catch (error) {
      toasts.show({
        kind: 'error',
        title: t.t(
          id === backends.connection
            ? 'features.cloudMachines.reconnectFailed'
            : 'settings.gateway.applyFailed',
        ),
        message: error instanceof Error ? error.message : String(error),
      })
    } finally {
      setReconnecting(false)
    }
  }
  const statusId = useId()
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger
        aria-describedby={statusId}
        aria-label={label}
        className="portal-machine-status"
        data-online={online}
        type="button"
      >
        <span aria-hidden className="portal-status-value">
          {connection}
        </span>
        <span aria-hidden className="portal-status-more">
          <PixelIcon name="more-horizontal" />
        </span>
      </DropdownMenu.Trigger>
      {/* The status stays announced when the visible text gives way to the ellipsis. */}
      <span aria-live="polite" className="sr-only" id={statusId}>
        {connection}
      </span>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="start"
          className="backend-menu"
          collisionPadding={8}
          side="bottom"
          sideOffset={4}
        >
          <div className="backend-menu-row">
            <div className="backend-menu-state">
              <span className="backend-menu-line">
                <span aria-hidden className="backend-menu-dot" data-ready={online} />
                {connection}
              </span>
              <span className="backend-menu-line backend-menu-quiet">
                <span aria-hidden className="backend-menu-dot" data-ready={ready} />
                {inference}
              </span>
            </div>
            <div className="backend-menu-tools">
              <button
                aria-label={t.t('shell.gatewayMenu.reconnectGateway')}
                className="backend-menu-tool"
                disabled={reconnecting}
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
                disabled={!online || reconnecting}
                onClick={() => services.confirmRestart.set(true)}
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
  )
}
