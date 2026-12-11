/**
 * The classic status bar's backend item and its menu: the connection's state, and the three
 * things a user does about it (reconnect, open the system panel, restart the gateway).
 */

import { IconCommand, IconPower, IconRefresh, IconWaveSine } from '@tabler/icons-react'
import { DropdownMenu } from 'radix-ui'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import './backend-menu.css'

export const BackendMenu = ({ className, label }: { readonly className: string; readonly label: string }) => {
  const { t, bridge, navigate, models } = useServices()
  // The shell draws only over a backend it reached; whether a model is set decides inference.
  const inference = useStore(models.state, state => (state.value?.current ?? null) !== null)
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger className={className} type="button">
        <IconWaveSine size={12} />
        {label}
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
                {t.t(inference ? 'shell.gatewayMenu.inferenceReady' : 'shell.gatewayMenu.inferenceNotReady')}
              </span>
            </div>
            <div className="backend-menu-tools">
              <button
                aria-label={t.t('shell.gatewayMenu.reconnectGateway')}
                className="backend-menu-tool"
                onClick={() => void bridge.invoke('backend.retry').catch(() => undefined)}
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
                type="button"
              >
                <IconPower size={12} />
              </button>
            </div>
          </div>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  )
}
