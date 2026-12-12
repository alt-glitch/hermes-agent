import type { GatewayStatus } from '@hermes/wire'
import type { Services } from '../app/services'

/** The gateway owns our socket. Wait for a new server epoch before reporting a restart. */
export const restartGateway = async (
  services: Services,
  profile = services.backends.home(),
): Promise<GatewayStatus | null> => {
  const { backends, t, toasts } = services
  try {
    const client = await backends.client(profile)
    const previous = client.hello?.epoch
    await client.call('gateway.restart')
    const deadline = Date.now() + 60_000
    const reconnect = async (): Promise<GatewayStatus> => {
      if (Date.now() >= deadline) throw new Error('Timed out waiting for the gateway to restart.')
      await new Promise(resolve => setTimeout(resolve, 750))
      try {
        await backends.reconnect(profile)
        if (client.hello?.epoch !== previous) {
          const status = await client.call('gateway.status')
          if (status.running) return status
        }
      } catch {
        // While the listener is being replaced no ticket is available.
      }
      return reconnect()
    }
    const status = await reconnect()
    toasts.show({ kind: 'success', message: t.t('commandCenter.gatewayRunning') })
    return status
  } catch (error) {
    toasts.show({
      kind: 'error',
      title: t.t('commandCenter.gatewayRestartFailed'),
      message: error instanceof Error ? error.message : String(error),
    })
    return null
  }
}
