/**
 * The composition root: every feature store, built once per window from what the window was
 * given (the bridge to Electron, a way to dial the backend, storage, a clock), and handed to
 * React through one context. Nothing here is module-level state.
 */

import type { Bridge } from '@hermes/desktop-ipc'
import type {
  AttachmentId,
  Commands,
  ConfigSnapshot,
  ModelCatalog,
  Profiles,
  SessionPage,
} from '@hermes/wire'
import { createContext, useContext } from 'react'

import type { KeyValue } from '../core/kv'
import { createResource, type Resource } from '../core/latest'
import { createStore, type ReadStore, type Store } from '../core/store'
import { field } from '@hermes/wire'
import { isBundledLocale, loadTranslator, type Shell, type Translator } from '../i18n/load'
import { createConversations, type Conversations } from '../session/conversations'
import { createMarkdownLoader, type MarkdownLoader } from '../conversation/markdown-loader'
import { createToasts, type Toasts } from '../notify/toasts'
import { createBackends, type Backends, type Dial } from './backends'
import { createSettingsStore, type SettingsStore } from '../settings/store'
import { createPanes, type Panes } from '../panes/panes'
import type { PaneScreen, ScreenLook } from '../panes/screen'
import { terminalPort } from '../panes/terminals'
import { yieldsToApp } from '../panes/yields'
import { DEFAULT_VIEW, type SessionView } from '../sessions/view'
import { formatRoute, parseRoute, type Route } from './routes'
import { focusOf, type FocusedChat, type NewChatFolder } from './workspace'

/** What a window is given by its entry point. */
export interface AppDeps {
  readonly bridge: Bridge
  readonly dial: Dial
  readonly kv: KeyValue
  /** Where the route lives: the location hash in a window. */
  readonly location: {
    read(): string
    write(hash: string): void
    subscribe(listener: () => void): () => void
  }
  /** Milliseconds since the epoch (the judge's page clock in a judge run). */
  readonly clock: () => number
  /** The judge's value for a named pick (main's, behind the text main shows); undefined: draw. */
  readonly pick?: (site: PickSite) => number | undefined
}

/**
 * A random pick the UI shows, by name: the resting composer placeholder, the intro line's seed,
 * the search field's first hint. Named so the judge can give each the value main drew for it.
 */
export type PickSite = 'composer.placeholder' | 'intro.seed' | 'search.hint'

/** The machine's UI preferences that decide what the shell looks like. */
export interface Look {
  readonly shell: Shell
  readonly theme: 'light' | 'dark'
}

/** What a window has before its backend answers: enough to paint the boot screens. */
export interface WindowBasics {
  readonly bridge: Bridge
  /** The translator the window started with; `translator` is the current one. */
  readonly t: Translator
  /** The translator for the current language and shell; the root re-provides `t` from it. */
  readonly translator: ReadStore<Translator>
  readonly look: ReadStore<Look>
  /** The machine's UI preferences as stored (`prefs.read`), kept current. */
  readonly prefs: ReadStore<Readonly<Record<string, string>>>
  /** Write machine UI preferences (null removes a key); the look follows the stored result. */
  writePrefs(changes: Readonly<Record<string, string | null>>): Promise<void>
  /** Show the window in `locale` (the shell keeps deciding the wording). */
  speak(locale: string): Promise<void>
  readonly route: ReadStore<Route>
  navigate(route: Route): void
  readonly clock: () => number
  /** This machine's renderer storage (localStorage in the app). */
  readonly kv: KeyValue
  /** A number in [0, 1) for a named random pick (see PickSite). */
  draw(site: PickSite): number
}

export interface Services extends WindowBasics {
  readonly backends: Backends
  readonly profiles: Resource<Profiles>
  /** The chat list of one profile. */
  sessions(profile: string): Resource<SessionPage>
  /** A profile's archived chats, read when the list is asked to show them. */
  archivedSessions(profile: string): Resource<SessionPage>
  /** How the chat lists are ordered and narrowed (the Filters menu). */
  readonly sessionView: Store<SessionView>
  /** The slash commands a profile's server offers (null: the window's own), read on first use. */
  slashCommands(profile: string | null): Resource<Commands>
  readonly models: Resource<ModelCatalog>
  readonly config: Resource<ConfigSnapshot>
  /** Every conversation this window has open, followed while it lives. */
  readonly conversations: Conversations
  /** The chat panel beside the rail is shown. */
  readonly chatsOpen: Store<boolean>
  readonly statusBarOpen: Store<boolean>
  /** Settings: config per profile, schema defaults, unconfirmed edits. */
  readonly settings: SettingsStore
  /**
   * What this window can draw for an image the user attached: a URL for its bytes (the file on
   * this machine, or the pasted image held in memory), kept for the window's life. The wire's
   * stored attachment names no path yet, so history read back after a restart has none.
   */
  readonly previews: Store<ReadonlyMap<AttachmentId, string>>
  /** Show the app in `locale` and save it as the agent's `display.language`. */
  setLocale(locale: string): Promise<void>
  /** The window's toasts. */
  readonly toasts: Toasts
  /** What the new-chat composer holds: main names the new chat's tab with it. */
  readonly newChatDraft: Store<string>
  /** How replies draw (streamdown, KaTeX, the highlighter), loaded after the first paint. */
  readonly markdown: MarkdownLoader
  /** The chat the window showed last (a page keeps it): the status bar's folder chip names its folder. */
  readonly focusedChat: ReadStore<FocusedChat>
  /** Where the next new chat starts (the folder chip's menu on the new-chat landing changes it). */
  readonly newChatFolder: Store<NewChatFolder>
  /** The desktop's default project directory (`settings.get` `projectDir`); null: not set. */
  readonly projectDir: ReadStore<string | null>
  /** The right sidebar and its terminals. */
  readonly panes: Panes<PaneScreen>
}

const SHELL_KEY = 'hermes.desktop.agentShell.v1'
const THEME_KEY = 'hermes-desktop-mode-v1'

/**
 * The browser window keeps the classic look and wording whichever shell the user chose. The theme
 * is main's rule (`themes/context.tsx`): a saved `light` or `dark` wins; anything else, or nothing
 * saved, is `system` and follows the operating system's appearance.
 */
const lookFrom = (values: Readonly<Record<string, string>>, kind: string, systemDark: boolean): Look => {
  const saved = values[THEME_KEY]
  return {
    shell: kind === 'browser' || values[SHELL_KEY] === 'false' ? 'classic' : 'portal',
    theme: saved === 'light' || saved === 'dark' ? saved : systemDark ? 'dark' : 'light',
  }
}

/** The operating system's appearance as the window sees it (`prefers-color-scheme`). */
const systemAppearance = (): { dark(): boolean; subscribe(listener: () => void): void } => {
  const query = globalThis.matchMedia?.('(prefers-color-scheme: dark)')
  return {
    dark: () => query?.matches ?? false,
    subscribe: listener => query?.addEventListener('change', listener),
  }
}

/** The window's look, words and route; no backend is needed, so the first paint waits on nothing slow. */
export const createWindow = async (deps: AppDeps): Promise<WindowBasics> => {
  const { bridge } = deps
  const prefs = await bridge.invoke('prefs.read')
  const kind = bridge.boot.window.kind
  const system = systemAppearance()
  const stored = createStore<Readonly<Record<string, string>>>(prefs.values)
  const look = createStore(lookFrom(prefs.values, kind, system.dark()))
  const t = await loadTranslator(bridge.boot.locale, look.get().shell)
  const translator = createStore(t)
  // The shell decides the wording too: switch the translator before the look, so the new shell
  // never draws a frame in the old shell's words.
  const applyPrefs = async (values: Readonly<Record<string, string>>): Promise<void> => {
    stored.set(values)
    const next = lookFrom(values, kind, system.dark())
    const current = translator.get()
    if (next.shell !== current.shell) translator.set(await loadTranslator(current.locale, next.shell))
    look.set(next)
  }
  bridge.on('prefs.changed', snapshot => void applyPrefs(snapshot.values))
  system.subscribe(() => look.set(lookFrom(stored.get(), kind, system.dark())))
  const route = createStore(parseRoute(deps.location.read()))
  deps.location.subscribe(() => route.set(parseRoute(deps.location.read())))
  return {
    bridge,
    t,
    translator,
    look,
    prefs: stored,
    writePrefs: async changes => {
      const written = await bridge.invoke('prefs.write', {
        changes: Object.entries(changes).map(([key, value]) => ({ key, value })),
      })
      await applyPrefs(written.snapshot.values)
    },
    speak: async locale => translator.set(await loadTranslator(locale, look.get().shell)),
    route,
    navigate: next => deps.location.write(formatRoute(next)),
    clock: deps.clock,
    kv: deps.kv,
    draw: site => deps.pick?.(site) ?? Math.random(),
  }
}

/** The window's services on its backend; throws what `deps.dial` throws when there is none. */
export const createServices = async (deps: AppDeps, basics?: WindowBasics): Promise<Services> => {
  const window = basics ?? (await createWindow(deps))
  const backends = await createBackends(deps.dial, deps.bridge.boot.version)

  const home = await backends.client()
  const sessionLists = new Map<string, Resource<SessionPage>>()
  const sessions = (profile: string): Resource<SessionPage> => {
    let resource = sessionLists.get(profile)
    if (resource === undefined) {
      resource = createResource(async () => (await backends.client(profile)).call('sessions.list', {}))
      sessionLists.set(profile, resource)
      void resource.load(profile)
    }
    return resource
  }

  const archivedLists = new Map<string, Resource<SessionPage>>()
  const archivedSessions = (profile: string): Resource<SessionPage> => {
    let resource = archivedLists.get(profile)
    if (resource === undefined) {
      resource = createResource(async () =>
        (await backends.client(profile)).call('sessions.list', { archived: true }),
      )
      archivedLists.set(profile, resource)
    }
    return resource
  }

  const commandLists = new Map<string, Resource<Commands>>()
  const slashCommands = (profile: string | null): Resource<Commands> => {
    const key = profile ?? backends.home()
    let resource = commandLists.get(key)
    if (resource === undefined) {
      resource = createResource(async () => (await backends.client(key)).call('commands.list'))
      commandLists.set(key, resource)
    }
    return resource
  }

  const conversations = createConversations(backends, {
    clock: deps.clock,
    listChanged: profile => void sessions(profile).load(profile),
  })

  const profiles = createResource(() => home.call('profiles.list'))
  const models = createResource(() => home.call('models.list'))
  const config = createResource(() => home.call('config.get', {}))
  const scope = backends.home()
  await Promise.all([profiles.load(scope), models.load(scope), config.load(scope)])
  // The agent's saved language wins over the machine's, as in main (`display.language`).
  const display = config.state.get().value?.values['display']
  const saved =
    display !== null && typeof display === 'object' && !Array.isArray(display)
      ? (display as Readonly<Record<string, unknown>>)['language']
      : undefined
  if (typeof saved === 'string' && isBundledLocale(saved) && saved !== window.translator.get().locale)
    await window.speak(saved)
  const settings = createSettingsStore({ client: profile => backends.client(profile), home: scope })
  const toasts = createToasts({
    after: (ms, run) => {
      const timer = setTimeout(run, ms)
      return () => clearTimeout(timer)
    },
  })
  watchBackend(window, backends, toasts)

  const focusedChat = createStore<FocusedChat>(focusOf(window.route.get()) ?? { kind: 'new-chat' })
  window.route.subscribe(() => {
    const focus = focusOf(window.route.get())
    if (focus !== null) focusedChat.set(focus)
  })
  // Reply rendering loads beside the first paint, not in front of it.
  const markdown = createMarkdownLoader()
  void markdown.load()
  const projectDir = createStore<string | null>(null)
  const bridge = deps.bridge
  bridge.invoke('settings.get').then(
    desktop => projectDir.set(desktop.projectDir),
    () => undefined,
  )
  bridge.on('settings.changed', desktop => projectDir.set(desktop.projectDir))
  // The terminal's look: the window's light or dark, and `terminal.font_family` from config.yaml.
  const screenLook = (): ScreenLook => {
    const family = field(config.state.get().value?.values['terminal'], 'font_family')
    return { dark: window.look.get().theme === 'dark', fontFamily: typeof family === 'string' ? family : '' }
  }
  const look: ReadStore<ScreenLook> = {
    get: screenLook,
    subscribe: listener => {
      const stops = [window.look.subscribe(listener), config.state.subscribe(listener)]
      return () => stops.forEach(stop => stop())
    },
  }
  const panes = createPanes<PaneScreen>({
    port: terminalPort(deps.bridge),
    // The one seam to xterm.js: loaded when the first terminal opens, not with the window.
    makeScreen: async () => {
      const { createScreen } = await import('../panes/xterm-screen')
      const options = {
        look,
        platform: deps.bridge.boot.platform,
        openLink: (url: string) => void deps.bridge.invoke('shell.openExternal', { url }),
        readClipboard: () => deps.bridge.invoke('clipboard.readText'),
        writeClipboard: (text: string) => deps.bridge.send('clipboard.writeText', { text }),
        yields: (event: KeyboardEvent) => yieldsToApp(event, deps.bridge.boot.platform, window.prefs.get()),
      }
      return () => createScreen(options)
    },
    // The open chat's folder; none: main's default project directory, else home.
    cwd: () => {
      const route = window.route.get()
      if (route.kind !== 'session') return null
      const profile = route.owner?.profile ?? scope
      const row = sessions(profile)
        .state.get()
        .value?.sessions.find(s => s.id === route.session)
      return row?.cwd === undefined || row.cwd === null || row.cwd === '' ? null : row.cwd
    },
    failed: reason =>
      toasts.show({ kind: 'error', title: window.t.t('rightSidebar.terminal'), message: reason }),
  })

  return {
    ...window,
    t: window.translator.get(),
    backends,
    profiles,
    sessions,
    archivedSessions,
    sessionView: createStore<SessionView>(DEFAULT_VIEW),
    slashCommands,
    models,
    config,
    conversations,
    chatsOpen: createStore(true),
    statusBarOpen: createStore(true),
    settings,
    previews: createStore<ReadonlyMap<AttachmentId, string>>(new Map()),
    setLocale: async locale => {
      await window.speak(locale)
      await settings.write(scope, 'display.language', locale)
    },
    toasts,
    newChatDraft: createStore(''),
    markdown,
    focusedChat,
    newChatFolder: createStore<NewChatFolder>({ kind: 'default' }),
    projectDir,
    panes,
  }
}

/**
 * A ready backend that stops answering gets main's toast: "Hermes stopped working in the
 * background", with Restart Hermes, which replaces the server and resumes every stream.
 */
const watchBackend = (window: WindowBasics, backends: Backends, toasts: Toasts): void => {
  const { t } = window
  window.bridge.on('backend.exited', ({ profile }) => {
    toasts.show({
      id: `backend-exited-${profile}`,
      kind: 'error',
      title: t.t('boot.errors.backendStopped'),
      message: t.t('boot.errors.backgroundExited'),
      action: {
        label: t.t('boot.errors.restartHermes'),
        run: () =>
          void backends.restart(profile).catch((error: unknown) =>
            toasts.show({
              id: `backend-exited-${profile}`,
              kind: 'error',
              title: t.t('notifications.errors.restartHermesFailed'),
              message: error instanceof Error ? error.message : String(error),
            }),
          ),
      },
    })
  })
}

export const ServicesContext = createContext<Services | null>(null)

export const useServices = (): Services => {
  const services = useContext(ServicesContext)
  if (services === null) throw new Error('useServices outside the app root')
  return services
}
