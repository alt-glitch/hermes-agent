/** The login service belongs to the computer running Electron. A remote agent cannot change it. */
import type { GatewayServiceStatus } from '@hermes/desktop-ipc'
import { useEffect, useState } from 'react'

import { useServices } from '../app/services'
import { Toggle } from './controls'
import { SettingRow } from './row'

export const Startup = () => {
  const { t, bridge, backends } = useServices()
  const [status, setStatus] = useState<GatewayServiceStatus | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [retry, setRetry] = useState(0)
  const local = backends.connection === 'local'
  useEffect(() => {
    if (!local) return
    let current = true
    const unsubscribe = bridge.on('gatewayService.changed', value => {
      current = false
      setStatus(value)
      setError(null)
    })
    bridge.invoke('gatewayService.status').then(
      result => {
        if (!current) return
        setStatus(result.status)
        return setError(result.ok ? null : result.message)
      },
      () => current && setError(t.t('gatewayAutostart.loadFailed')),
    )
    return () => {
      current = false
      unsubscribe()
    }
  }, [bridge, local, retry, t])
  if (!local || (!status?.available && !error)) return null
  const change = async (enabled: boolean) => {
    setBusy(true)
    setError(null)
    try {
      const result = await bridge.invoke('gatewayService.set', { enabled })
      setStatus(result.status)
      if (!result.ok) setError(result.message)
    } catch {
      setError(t.t('gatewayAutostart.saveFailed'))
    } finally {
      setBusy(false)
    }
  }
  const label = t.t('gatewayAutostart.title')
  return (
    <SettingRow
      label={label}
      description={t.t('gatewayAutostart.tooltip')}
      status={
        error ? <span role="alert">{error}</span> : busy ? t.t('gatewayAutostart.status.updating') : null
      }
      control={
        status?.available ? (
          <Toggle
            label={label}
            disabled={busy || status.managed}
            checked={status.enabled}
            onChange={value => void change(value)}
          />
        ) : (
          <button className="s-button" type="button" onClick={() => setRetry(n => n + 1)}>
            {t.t('common.retry')}
          </button>
        )
      }
    />
  )
}
