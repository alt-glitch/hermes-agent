import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { ConfirmDialog } from '../menus/dialogs'
import { restartGateway } from '../settings/gateway'

/** Restarting the window's machine interrupts its running turns. The same
 * confirmation covers the machine menu, System and the command palette. */
export const GatewayRestartDialog = () => {
  const services = useServices()
  const { t, confirmRestart } = services
  const open = useStore(confirmRestart)
  return (
    <ConfirmDialog
      open={open}
      onOpenChange={confirmRestart.set}
      title={t.t('shell.gatewayMenu.restartTitle')}
      description={t.t('shell.gatewayMenu.restartBody')}
      confirmLabel={t.t('commandCenter.restartGateway')}
      busyLabel={t.t('settings.gateway.restartingTitle')}
      failedLabel={t.t('commandCenter.gatewayRestartFailed')}
      onConfirm={async () => {
        if (!(await restartGateway(services))) throw new Error(t.t('commandCenter.gatewayRestartFailed'))
      }}
    />
  )
}
