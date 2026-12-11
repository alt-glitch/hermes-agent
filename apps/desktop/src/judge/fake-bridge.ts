/**
 * `window.hermes` as the judge's scenarios describe the machine: boot facts from the scenario's
 * settings, the machine's UI preferences, a backend that is always ready. Channels the judge has
 * no story for reject, so a screen that needs one shows its failure state rather than inventing.
 *
 * Only the judge builds this; the app never imports it.
 */

import type {
  Bridge,
  InvokeName,
  ParamsOf,
  PayloadOf,
  PushName,
  ResultOf,
  WindowRole,
} from '@hermes/desktop-ipc'

import type { Settings } from '../../../../scripts/contracts/desktop/scenario'

type Handler<K extends InvokeName> = (params: ParamsOf<K>) => ResultOf<K>
type Handlers = { readonly [K in InvokeName]?: Handler<K> }

/** The UI preferences a returning user's machine holds (the judge's main target sets the same). */
export const preferencesFor = (settings: Settings): Record<string, string> => {
  const guidance = settings.firstRun
    ? {}
    : {
        checkIn: 'dismissed',
        developerViewOffer: 'declined',
        firstTimeSplash: 'seen',
        renameSplash: 'seen',
        usageStatsOffer: 'cleared',
      }
  return {
    'hermes-desktop-mode-v1': settings.theme,
    'hermes.desktop.guidance.v1': JSON.stringify(guidance),
    ...(settings.shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {}),
  }
}

const roleFor = (settings: Settings): WindowRole => {
  switch (settings.window ?? 'main') {
    case 'secondary':
      return { kind: 'session', sessionId: '', profile: null }
    case 'hud':
      return {
        kind: 'hud',
        sessionId: null,
        profile: null,
        windowing: { clickThrough: true, transparent: true, drag: true, cursorFeed: true },
      } as unknown as WindowRole
    case 'browser':
      return { kind: 'browser', tabId: '' }
    case 'quick':
      return { kind: 'quick-entry' }
    case 'overlay':
      return { kind: 'pet' }
    case 'wake':
      return { kind: 'wake' }
    default:
      return { kind: 'main' }
  }
}

/** Preference writes survive a reload, as ui-preferences.json does; a new page starts clean. */
const PREFS_KEY = 'hermes-judge-prefs'

const storedPrefs = (): Record<string, string> | null => {
  if (typeof sessionStorage === 'undefined') return null
  const raw = sessionStorage.getItem(PREFS_KEY)
  return raw === null ? null : (JSON.parse(raw) as Record<string, string>)
}

/** What main's own settings are on a machine nobody changed them on. */
const DESKTOP_DEFAULTS = {
  minimizeToTray: false,
  keepAwake: 'while-working',
  zoomLevel: 0,
  backgroundPrestage: true,
  disableF12: false,
} as const

export const fakeBridge = (settings: Settings, defaultProfile: string): Bridge => {
  let values = storedPrefs() ?? preferencesFor(settings)
  let revision = 1
  let desktop: ResultOf<'settings.get'> = DESKTOP_DEFAULTS
  let quickEntry: ResultOf<'quickEntry.settings'> = {
    enabled: true,
    shortcut: 'CommandOrControl+Shift+Space',
    registered: true,
    error: null,
  }
  const snapshot = () => ({ generation: 'judge', revision, values })
  const handlers: Handlers = {
    'prefs.read': () => snapshot(),
    'prefs.write': ({ changes }) => {
      const next = { ...values }
      for (const change of changes) {
        if (change.value === null) delete next[change.key]
        else next[change.key] = change.value
      }
      values = next
      revision += 1
      if (typeof sessionStorage !== 'undefined') sessionStorage.setItem(PREFS_KEY, JSON.stringify(values))
      return { snapshot: snapshot(), conflicts: [], changed: true }
    },
    'settings.get': () => desktop,
    'settings.set': change => {
      desktop = { ...desktop, ...change }
      return desktop
    },
    'quickEntry.settings': () => quickEntry,
    'quickEntry.configure': change => {
      quickEntry = { ...quickEntry, ...change }
      return quickEntry
    },
    'updates.status': () => ({ state: 'idle', current: '0.0.0-judge', checkedAt: null }),
    'backend.connect': ({ profile }) => ({
      ok: true,
      connection: {
        profile: (profile ?? defaultProfile) as never,
        wsUrl: 'judge:',
        httpOrigin: 'judge:',
        token: 'judge',
      },
    }),
  }
  return {
    boot: {
      window: roleFor(settings),
      platform: 'linux',
      arch: 'x64',
      version: '0.0.0-judge',
      packaged: false,
      locale: settings.locale,
      dark: settings.theme === 'dark',
      titleBar: 'custom',
      flags: { local: false, freshInstall: settings.firstRun ?? false },
    },
    invoke: <K extends InvokeName>(channel: K, ...args: unknown[]): Promise<ResultOf<K>> => {
      const handler = handlers[channel] as ((params: unknown) => ResultOf<K>) | undefined
      if (handler === undefined) return Promise.reject(new Error(`the judge's machine has no ${channel}`))
      return Promise.resolve(handler(args[0]))
    },
    send: () => undefined,
    on:
      <K extends PushName>(_channel: K, _listener: (payload: PayloadOf<K>) => void) =>
      () =>
        undefined,
    pathForFile: () => '',
  }
}
