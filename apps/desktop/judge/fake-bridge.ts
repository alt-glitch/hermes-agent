/**
 * `window.hermes` as the judge's scenarios describe the machine: boot facts from the scenario's
 * settings, the machine's UI preferences, a backend that is always ready. Channels the judge has
 * no story for reject, so a screen that needs one shows its failure state rather than inventing.
 *
 * Only the judge builds this; the app never imports it.
 *
 * Between pages of one scenario (the judge's README, "Several windows") it also plays main's
 * Electron process: what a window sends for another goes out through the judge's `__judgeRelay`
 * binding and arrives in the other pages' `__judgeDeliver`, which keep what main's process
 * forwards to their window kind (`main/windows/` and `main/handlers.ts`). A window request
 * (`window.openSession`, `hud.open`) goes to the judge, which opens the page when a step asks.
 */

import type {
  Bridge,
  InvokeName,
  ParamsOf,
  PayloadOf,
  PushName,
  ResultOf,
  SendName,
  WindowRole,
} from '@hermes/desktop-ipc'

import type { Settings } from '../../../scripts/contracts/desktop/scenario'

/** The local entry's name in a fresh saved list (main/connections/registry.ts DEFAULT_LOCAL_LABEL). */
const LOCAL_LABEL = 'This device'

type Handler<K extends InvokeName> = (params: ParamsOf<K>) => ResultOf<K> | Promise<ResultOf<K>>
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
      // The judge's page is an X11-like host: the HUD stays solid and main moves it.
      return {
        kind: 'hud',
        sessionId: null,
        profile: null,
        windowing: { clickThrough: false, drag: 'main', cursorFeed: false },
      }
    case 'browser':
      return { kind: 'browser', tabId: '' }
    case 'quick':
      return { kind: 'quick-entry' }
    case 'overlay':
      return { kind: 'pet' }
    case 'wake':
      return { kind: 'wake' }
    case 'main':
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
  projectDir: null,
  dataUrlReadMaxMb: 16,
} as const

/* oxlint-disable no-underscore-dangle -- `__judgeRelay` and `__judgeDeliver` are the names the judge's runner gives */

interface JudgeDoors {
  __judgeRelay?: (channel: string, payload: unknown) => Promise<number>
  __judgeDeliver?: (channel: string, payload: unknown) => void
}

/** What main forwards to which window kind (the rest of a relay is dropped by the other kinds). */
const receiverOf = (channel: string, payload: unknown): WindowRole['kind'] | null => {
  switch (channel) {
    case 'quickEntry.submitted':
      return 'main'
    case 'quickEntry.ack':
      return 'quick-entry'
    case 'window.published':
      return (payload as { to: WindowRole['kind'] }).to
    default:
      return null
  }
}

export const fakeBridge = (settings: Settings, defaultProfile: string, cwd: string): Bridge => {
  const role = roleFor(settings)
  const doors = window as unknown as JudgeDoors
  const relay = (channel: string, payload: unknown): Promise<number> =>
    doors.__judgeRelay === undefined
      ? Promise.resolve(0)
      : doors.__judgeRelay(channel, payload).then(
          heard => heard,
          () => 0,
        )
  const listeners = new Map<string, Set<(payload: unknown) => void>>()
  const emit = (channel: string, payload: unknown): void => {
    for (const listener of listeners.get(channel) ?? []) listener(payload)
  }
  const pendingSubmits = new Map<string, (result: ResultOf<'quickEntry.submit'>) => void>()
  let submits = 0
  doors.__judgeDeliver = (channel, payload) => {
    if (receiverOf(channel, payload) !== role.kind) return
    if (channel === 'quickEntry.ack') {
      const { correlationId, ...answer } = payload as ParamsOf<'quickEntry.ack'>
      const resolve = pendingSubmits.get(correlationId)
      pendingSubmits.delete(correlationId)
      resolve?.(
        answer.ok
          ? { ok: true }
          : {
              ok: false,
              code: answer.code ?? 'failed',
              message: answer.message ?? '',
              retryable: answer.retryable ?? false,
            },
      )
      return
    }
    if (channel === 'window.published') {
      emit(channel, (payload as { state: string }).state)
      return
    }
    emit(channel, payload)
  }
  const sends: { readonly [K in SendName]?: (params: ParamsOf<K>) => void } = {
    'quickEntry.ack': params => void relay('quickEntry.ack', params),
    'window.publish': params => void relay('window.published', params),
  }

  let values = storedPrefs() ?? preferencesFor(settings)
  let revision = 1
  // main's stand-in names the scenario's working folder as the default project directory's
  // fallback (scripts/contracts/desktop/main/target.ts `defaultProjectDir`); the field is the one
  // desktop-main is asked to add (`projectDirDefault`, main: `app.getPath('home')`).
  const projectDirDefault = { projectDirDefault: cwd }
  let desktop: ResultOf<'settings.get'> = { ...DESKTOP_DEFAULTS, ...projectDirDefault }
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
      return { snapshot: snapshot(), changed: true }
    },
    // Main hands the prompt to the main window by correlation id and resolves with its ack.
    // Alone (no main window page) the prompt counts as accepted.
    'quickEntry.submit': ({ text, target }) =>
      new Promise(resolve => {
        const correlationId = `judge-qe-${(submits += 1)}`
        pendingSubmits.set(correlationId, resolve)
        const unheard = (heard: number): void => {
          if (heard > 0) return
          pendingSubmits.delete(correlationId)
          resolve({ ok: true })
        }
        void relay('quickEntry.submitted', { correlationId, target: target ?? 'current', text }).then(unheard)
      }),
    'window.openSession': ({ sessionId }) => {
      void relay('window.open', { window: 'secondary', path: `/${encodeURIComponent(sessionId)}` })
    },
    'hud.open': ({ sessionId }) => {
      const path = sessionId === undefined ? '/' : `/${encodeURIComponent(sessionId)}`
      void relay('window.open', { window: 'hud', path })
      return { open: true, sessionId: sessionId ?? null }
    },
    'hud.reset': () => true,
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
    // A fresh machine's saved list: this device only, signed out of Hermes Cloud (main's stand-in
    // has no registry either, and its portal is Nous Portal).
    'connections.list': () => ({
      active: 'local',
      generation: 0,
      launchMode: 'primary',
      primary: 'local',
      connections: [
        {
          id: 'local',
          kind: 'local',
          label: LOCAL_LABEL,
          url: null,
          authMode: null,
          tokenSet: false,
          headerNames: [],
          signedIn: false,
          host: null,
          user: null,
          port: null,
          keyPath: null,
          remoteHermesPath: null,
          remoteProfile: null,
        },
      ],
      override: null,
      cloud: { signedIn: false, portal: 'https://portal.nousresearch.com' },
      notices: [],
      canRecover: false,
    }),
    'backend.connect': ({ profile }) => ({
      ok: true,
      connection: {
        gateway: 'local',
        generation: 0,
        profile: (profile ?? defaultProfile) as never,
        wsUrl: 'judge:',
        httpOrigin: 'judge:',
        token: 'judge',
      },
    }),
  }
  return {
    boot: {
      window: role,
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
      const handler = handlers[channel] as
        | ((params: unknown) => ResultOf<K> | Promise<ResultOf<K>>)
        | undefined
      if (handler === undefined) return Promise.reject(new Error(`the judge's machine has no ${channel}`))
      return Promise.resolve(handler(args[0]))
    },
    send: (channel: SendName, ...args: unknown[]): void => {
      const handler = sends[channel] as ((params: unknown) => void) | undefined
      handler?.(args[0])
    },
    on: <K extends PushName>(channel: K, listener: (payload: PayloadOf<K>) => void) => {
      const set = listeners.get(channel) ?? new Set()
      const entry = listener as (payload: unknown) => void
      set.add(entry)
      listeners.set(channel, set)
      return () => {
        set.delete(entry)
      }
    },
    pathForFile: () => '',
  }
}
