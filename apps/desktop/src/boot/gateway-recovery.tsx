/** A saved gateway can fail before Settings exists. Offer a replacement credential
 * or a local launch without deleting that gateway or changing the user's primary. */
import { useState } from 'react'
import type { Bridge, SavedConnection } from '@hermes/desktop-ipc'
import { checked, reachable, useGatewayAction, useGateways } from '../gateways/use-gateways'
import type { Translator } from '../i18n/load'
import { Button } from './button'

export const GatewayRecovery = ({ bridge, t }: { readonly bridge: Bridge; readonly t: Translator }) => {
  const { view } = useGateways(bridge)
  if (!view || view.active === 'local') return null
  if (view.override !== null) return <p className="boot-hint">{t.t('settings.gateway.envOverrideTitle')}</p>
  const saved = view.connections.find(row => row.id === view.active)
  if (!saved) return null
  return (
    <RecoveryForm
      key={JSON.stringify([view.generation, saved.id, saved.label])}
      saved={saved}
      generation={view.generation}
      bridge={bridge}
      t={t}
    />
  )
}

const RecoveryForm = ({
  saved,
  generation,
  bridge,
  t,
}: {
  readonly saved: SavedConnection
  readonly generation: number
  readonly bridge: Bridge
  readonly t: Translator
}) => {
  const [token, setToken] = useState('')
  const { run, busy, action } = useGatewayAction()
  const repair = () =>
    run(async () => {
      if (saved.authMode === 'oauth') checked(await bridge.invoke('connections.signIn', { id: saved.id }))
      else {
        const draft = {
          id: saved.id,
          kind: saved.kind,
          label: saved.label,
          token,
          repairGeneration: generation,
        }
        reachable(await bridge.invoke('connections.test', { draft }))
        checked(await bridge.invoke('connections.save', draft))
      }
      return t.t('settings.gateway.signedIn')
    })
  const local = () =>
    run(async () => {
      checked(await bridge.invoke('connections.select', { id: 'local' }))
      return t.t('settings.gateway.restartingTitle')
    })
  return (
    <>
      <strong>{saved.label}</strong>
      {saved.kind === 'remote' && saved.authMode === 'token' && (
        <label className="boot-field">
          <span className="boot-field-title">{t.t('settings.gateway.tokenTitle')}</span>
          <input
            type="password"
            autoComplete="off"
            value={token}
            onChange={event => setToken(event.target.value)}
            disabled={busy}
          />
        </label>
      )}
      <div className="boot-actions">
        {(saved.authMode === 'oauth' || (token.trim() && saved.kind === 'remote')) && (
          <Button onClick={repair} disabled={busy}>
            {t.t(
              saved.authMode === 'oauth' ? 'settings.gateway.signIn' : 'settings.gateway.saveAndReconnect',
            )}
          </Button>
        )}
        <Button variant="secondary" disabled={busy} onClick={local}>
          {t.t('settings.gateway.localTitle')}
        </Button>
      </div>
      {action.state === 'error' && (
        <p className="boot-refused" role="alert">
          {action.message}
        </p>
      )}
    </>
  )
}
