import { useServices } from '../app/services'
import { useStore } from '../core/react'

/** The selected machine's live socket and home profile are authoritative
 * even while a different agent is active in Chats. */
export const useMachineStatus = () => {
  const { backends, models, t } = useServices()
  const online = useStore(backends.connected)
  const configured = useStore(models.state, state => {
    const catalog = state.value
    if (catalog === null) return null
    return catalog.providers.some(row => row.id === catalog.current?.provider && row.configured)
  })
  const ready = online && configured === true
  return {
    online,
    ready,
    connection: t.t(online ? 'shell.gatewayMenu.connected' : 'shell.gatewayMenu.offline'),
    inference: t.t(
      ready
        ? 'shell.gatewayMenu.inferenceReady'
        : online && configured === null
          ? 'shell.gatewayMenu.checkingInference'
          : 'shell.gatewayMenu.inferenceNotReady',
    ),
  }
}
