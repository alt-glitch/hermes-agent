import { mediaProviders, type MediaProvider } from '@hermes/desktop-ipc'
import { useMemo } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'

export const MODE = 'hermes.desktop.embed-mode'
export const ALLOWED = 'hermes.desktop.embed-allowed'

const grants = (raw: string | undefined): MediaProvider[] => {
  if (!raw) return []
  try {
    const value: unknown = JSON.parse(raw)
    if (!Array.isArray(value)) return []
    return [
      ...new Set(
        value.filter(
          (provider): provider is MediaProvider =>
            typeof provider === 'string' && Object.hasOwn(mediaProviders, provider),
        ),
      ),
    ]
  } catch {
    return []
  }
}

export const useEmbedSettings = () => {
  const { prefs, writePrefs, toasts, t } = useServices()
  const raw = useStore(prefs, values => values[MODE])
  const mode = raw === 'always' || raw === 'off' ? raw : 'ask'
  const stored = useStore(prefs, values => values[ALLOWED])
  const allowed = useMemo(() => grants(stored), [stored])
  const save = (change: Record<string, string | null>) =>
    void writePrefs(change).catch((error: unknown) =>
      toasts.show({
        kind: 'error',
        title: t.t('settings.appearance.embedsTitle'),
        message: error instanceof Error ? error.message : String(error),
      }),
    )
  return {
    mode,
    allowed,
    setMode: (value: string) => save({ [MODE]: value }),
    reset: () => save({ [ALLOWED]: null }),
    allow: (key: MediaProvider) =>
      save({ [ALLOWED]: JSON.stringify([...new Set([...grants(prefs.get()[ALLOWED]), key])]) }),
  }
}
