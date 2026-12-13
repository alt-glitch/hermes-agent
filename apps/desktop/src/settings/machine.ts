/**
 * Settings that live on this machine rather than in an agent's config: the UI preferences file
 * (`prefs.*`, values are strings), and what the main process applies itself (`settings.*`,
 * `quickEntry.*`). A value is read when a page shows it and replaced by what main answers to a
 * write, so the control shows what is stored, not what was asked for.
 */

import type { DesktopSettings, ResultOf } from '@hermes/desktop-ipc'
import { useCallback, useEffect, useState } from 'react'

import { reportFailure } from '../notify/toasts'
import { useServices } from '../app/services'
import { useStore } from '../core/react'

export type QuickEntryState = ResultOf<'quickEntry.settings'>

/** A boolean UI preference (`'true'`/`'false'` on disk), with main's default when unset. */
export const usePrefFlag = (key: string, fallback: boolean): [boolean, (next: boolean) => void] => {
  const { prefs, writePrefs } = useServices()
  const raw = useStore(prefs, values => values[key])
  const value = raw === undefined ? fallback : raw === 'true'
  return [value, next => void writePrefs({ [key]: String(next) })]
}

/** A string UI preference, with a default when unset. */
export const usePrefText = (key: string, fallback: string): [string, (next: string) => void] => {
  const { prefs, writePrefs } = useServices()
  const value = useStore(prefs, values => values[key]) ?? fallback
  return [value, next => void writePrefs({ [key]: next })]
}

/** Main's own settings (tray, keep awake, zoom, F12); null until read or when main has none. */
export const useDesktopSettings = (): [
  DesktopSettings | null,
  (change: Partial<DesktopSettings>) => void,
] => {
  const { bridge, toasts, t } = useServices()
  const [value, setValue] = useState<DesktopSettings | null>(null)
  useEffect(() => {
    let live = true
    bridge.invoke('settings.get').then(
      next => live && setValue(next),
      error => live && reportFailure(toasts, t.t('common.error'))(error),
    )
    const off = bridge.on('settings.changed', next => setValue(next))
    return () => {
      live = false
      off()
    }
  }, [bridge])
  const set = useCallback(
    (change: Partial<DesktopSettings>) => {
      bridge
        .invoke('settings.set', change)
        .then(setValue, reportFailure(toasts, t.t('settings.config.autosaveFailed')))
    },
    [bridge, toasts, t],
  )
  return [value, set]
}

export const useQuickEntry = (): [
  QuickEntryState | null,
  (change: { enabled?: boolean; shortcut?: string }) => void,
] => {
  const { bridge, toasts, t } = useServices()
  const [value, setValue] = useState<QuickEntryState | null>(null)
  useEffect(() => {
    let live = true
    bridge.invoke('quickEntry.settings').then(
      next => live && setValue(next),
      error => live && reportFailure(toasts, t.t('common.error'))(error),
    )
    return () => {
      live = false
    }
  }, [bridge])
  const set = useCallback(
    (change: { enabled?: boolean; shortcut?: string }) => {
      bridge
        .invoke('quickEntry.configure', change)
        .then(setValue, reportFailure(toasts, t.t('settings.config.autosaveFailed')))
    },
    [bridge, toasts, t],
  )
  return [value, set]
}
