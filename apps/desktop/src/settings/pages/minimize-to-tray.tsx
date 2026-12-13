/**
 * Settings > Appearance > Advanced, "Minimize to tray": a device setting main applies itself. The
 * row shows what main says is true (`tray.status`, `tray.changed`), so every mounted copy agrees
 * and a desktop without a tray host reads "unavailable" instead of a switch that does nothing.
 * Until main answers the row is not drawn, as `main` draws nothing on a preload without the
 * feature; the read is a local getter, so in the app it answers at once.
 */

import type { TrayStatus } from '@hermes/desktop-ipc'
import { useEffect, useRef, useState } from 'react'

import { useServices } from '../../app/services'
import { Toggle } from '../controls'
import { SettingRow } from '../row'

export const MinimizeToTrayRow = () => {
  const { bridge, t, toasts } = useServices()
  const [status, setStatus] = useState<TrayStatus | null>(null)
  const [saving, setSaving] = useState(false)
  // Each read, write and push takes a number; an answer older than the newest is dropped, so a
  // slow first read cannot undo a change another window made meanwhile.
  const revision = useRef(0)
  useEffect(() => {
    const read = ++revision.current
    bridge.invoke('tray.status').then(
      next => revision.current === read && setStatus(next),
      () => undefined,
    )
    const off = bridge.on('tray.changed', next => {
      revision.current++
      setStatus(next)
    })
    return () => {
      revision.current++
      off()
    }
  }, [bridge])
  if (status === null) return null
  const save = async (enabled: boolean): Promise<void> => {
    const previous = status
    const write = ++revision.current
    setSaving(true)
    setStatus({ enabled, available: status.available })
    try {
      const next = await bridge.invoke('tray.set', { enabled })
      if (revision.current === write) setStatus(next)
    } catch (error) {
      if (revision.current === write) setStatus(previous)
      toasts.show({
        kind: 'error',
        title: t.t('settings.config.autosaveFailed'),
        message: error instanceof Error ? error.message : String(error),
      })
    } finally {
      setSaving(false)
    }
  }
  const label = t.t('settings.config.minimizeToTrayTitle')
  return (
    <SettingRow
      setting="appearance.minimize-to-tray"
      control={
        <Toggle checked={status.enabled} disabled={saving} label={label} onChange={on => void save(on)} />
      }
      description={t.t(
        status.enabled && !status.available && !saving
          ? 'settings.config.minimizeToTrayUnavailable'
          : 'settings.config.minimizeToTrayDesc',
      )}
      label={label}
    />
  )
}
