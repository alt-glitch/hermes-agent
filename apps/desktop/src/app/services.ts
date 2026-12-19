/**
 * The composition root: every feature store, built once per window from what the window was
 * given (the bridge to Electron, a way to dial the backend, storage, a clock), and handed to
 * React through one context. Nothing here is module-level state.
 */

import type { Bridge } from '@hermes/desktop-ipc'
import type { Commands, ConfigSnapshot, ModelCatalog, Profiles } from '@hermes/wire'
import { createContext, useContext } from 'react'

import { profileChoice } from '../profiles/default'
import { createChatTabs } from '../panes/tabs'
import { shownStatus } from '../transcript/view'
import { appearancePrefs, profileMode, profileSkin, resolveSkin } from '../profiles/appearance'
import { paletteFor, type Skin } from '../profiles/skins'
import { createLayout, MODE_KEY } from '../panes/layout'
import { createUpdates, type Updates } from '../updates/state'
import type { Tutorial } from '../workspace/tour'
import type { ShownSplash } from '../onboarding/guidance'
import type { SetupPhase } from '../onboarding/flow'
import { withFinishedChat } from '../onboarding/landing'
import { LEDGER_KEY } from '../onboarding/guidance'
import { desktopRequests } from '../workspace/desktop-requests'
import { createWorkspace, type Workspace } from '../workspace/state'
import { worktreeUsers } from '../workspace/worktree-users'
import type { KeyValue } from '../core/kv'
import { createResource, type Resource } from '../core/latest'
import { createStore, derive, type ReadStore, type Store } from '../core/store'
import { isBundledLocale, loadTranslator, type Translator } from '../i18n/load'
import { createConversations, type Conversations } from '../session/conversations'
import { createMarkdownKit, type MarkdownKit } from '../conversation/markdown-kit'
import { AUTO_SPEAK } from '../voice/options'
import { createVoice, type Voice } from '../voice/conversation'
import { createPlayback, type Playback } from '../voice/playback'
import { chime, completionSound } from '../notify/sounds'
import { createToasts, type Toasts } from '../notify/toasts'
import { createChatAlerts } from '../notify/chats'
import { offerKeepAwake } from '../notify/keep-awake-offer'
import { announceRemoteDisplay } from '../notify/remote-display'
import { createF12, type F12 } from '../windows/f12'
import { openChat } from '../menus/session-actions'
import { chatName } from '../sessions/title'
import { createDesktopPlugins, type DesktopPlugins } from '../plugins/runtime'
import { createFeatureSwitches, type FeatureSwitches } from '../plugins/decisions'
import { watchMcpHealth } from '../capabilities/mcp-health'
import type { IncomingInstall } from './deep-links'
import { createBackends, type Backends, type Dial } from './backends'
import { createSettingsStore, pick, type SettingsStore } from '../settings/store'
import { sessionLists } from '../sessions/pages'
import { createSessionView, type SessionView } from '../sessions/view'
import { formatRoute, parseRoute, scopedNavigation, type Route } from './routes'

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
  readonly theme: 'light' | 'dark'
  readonly palette?: Skin['colors']
  readonly terminal?: Skin['terminal']
  readonly simple: boolean
}

/** What a window has before its backend answers: enough to paint the boot screens. */
export interface WindowBasics {
  readonly bridge: Bridge
  /** The translator the window started with; `translator` is the current one. */
  readonly t: Translator
  /** The translator for the current language and shell; the root re-provides `t` from it. */
  readonly translator: ReadStore<Translator>
  readonly look: ReadStore<Look>
  focusAppearance(profile: string): void
  /** The machine's UI preferences as stored (`prefs.read`), kept current. */
  readonly prefs: ReadStore<Readonly<Record<string, string>>>
  /** Write machine UI preferences (null removes a key); the look follows the stored result. */
  writePrefs(
    changes: Readonly<Record<string, string | null>>,
    expected?: Readonly<Record<string, string | null>>,
  ): Promise<void>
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

type ChatRoute = Extract<Route, { kind: 'session' | 'new-chat' }>

/** Windows that show chats, and so notify about the chats they follow. */
const CHAT_WINDOWS: ReadonlySet<string> = new Set(['main', 'session', 'instance'])

export interface Services extends WindowBasics {
  /** The chat beneath an overlay, including the profile that owns it. */
  readonly chat: ReadStore<ChatRoute>
  /** This window's hold on F12 for its keybindings (windows/f12.ts). */
  readonly f12: F12
  readonly backends: Backends
  readonly confirmRestart: Store<boolean>
  readonly tutorial: Store<Tutorial | null>
  /** Where the first-run provider setup stands (onboarding/layer.tsx SetupLayer writes it): `settled`
   *  once it is off screen for good this launch (a usable route, or set up later). */
  readonly setupPhase: Store<SetupPhase>
  /** The check-in brought back from the notifications tray for this window (onboarding/landing.ts). */
  readonly checkInReopened: Store<boolean>
  /** The discovery splash over the chat area (onboarding/splash-layer.tsx), null while none is up. */
  readonly splash: Store<ShownSplash | null>
  readonly profiles: Resource<Profiles>
  readonly choice: ReturnType<typeof profileChoice>
  /** The chat list of one profile. */
  readonly sessions: ReturnType<typeof sessionLists>
  /** A profile's archived chats, read when the list is asked to show them. */
  readonly archivedSessions: ReturnType<typeof sessionLists>
  /** How the chat lists are ordered and narrowed (the Filters menu). */
  readonly sessionView: Store<SessionView>
  /** The slash commands a profile's server offers (null: the window's own), read on first use. */
  slashCommands(profile: string | null, cwd?: string | null): Resource<Commands>
  /** The home catalog used at startup and for window-level status. */
  readonly models: Resource<ModelCatalog>
  modelCatalog(profile: string): Resource<ModelCatalog>
  readonly config: Resource<ConfigSnapshot>
  /** Every conversation this window has open, followed while it lives. */
  readonly conversations: Conversations
  readonly workspace: Workspace
  readonly updates: Updates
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
  /** Show the app in `locale` and save it as the agent's `display.language`. */
  setLocale(locale: string): Promise<void>
  /** The window's toasts. */
  readonly toasts: Toasts
  readonly playback: Playback
  readonly voice: Voice
  /** A skill picked in Capabilities, consumed once by the target agent's next composer. */
  readonly skillDraft: Store<{ readonly profile: string; readonly command: string } | null>
  readonly incomingInstall: Store<IncomingInstall | null>
  readonly desktopPlugins: DesktopPlugins
  /** The built-in features main shipped as desktop plugins (Agents, Kanban, Radio): on or off on this machine. */
  readonly features: FeatureSwitches
  /** How replies draw: the code highlighter and the Markdown plugins, with their caches. */
  readonly markdown: MarkdownKit
}

/** Follow the system unless the user explicitly chose a light or dark theme. */
const lookFrom = (values: Readonly<Record<string, string>>, systemDark: boolean, profile: string): Look => {
  const saved = profileMode(values, profile)
  const theme = saved === 'system' ? (systemDark ? 'dark' : 'light') : saved
  const skin = resolveSkin(values, profileSkin(values, profile))
  return {
    simple: values[MODE_KEY] === 'simple',
    ...(skin ? paletteFor(skin, theme) : { theme }),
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
  const system = systemAppearance()
  const stored = createStore<Readonly<Record<string, string>>>(prefs.values)
  let appearanceOwner = 'default'
  const appearance = () => lookFrom(appearancePrefs(stored.get(), deps.kv), system.dark(), appearanceOwner)
  const look = createStore(appearance())
  const t = await loadTranslator(bridge.boot.locale)
  const translator = createStore(t)
  const applyPrefs = (values: Readonly<Record<string, string>>): void => {
    stored.set(values)
    look.set(appearance())
  }
  bridge.on('prefs.changed', snapshot => applyPrefs(snapshot.values))
  system.subscribe(() => look.set(appearance()))
  let hash = deps.location.read()
  const route = createStore(parseRoute(hash))
  // Chromium queues hashchange. Two tab actions in one frame (close, then
  // reopen) must see each other's location immediately. History traversal
  // still arrives via the browser listener, once per actual change.
  const readLocation = () => {
    const current = deps.location.read()
    if (hash === current) return
    hash = current
    route.set(parseRoute(current))
  }
  deps.location.subscribe(readLocation)
  return {
    bridge,
    t,
    translator,
    look,
    focusAppearance: profile => {
      if (profile === appearanceOwner) return
      appearanceOwner = profile
      look.set(appearance())
    },
    prefs: stored,
    writePrefs: async (changes, expected) => {
      const written = await bridge.invoke('prefs.write', {
        changes: Object.entries(changes).map(([key, value]) =>
          expected?.[key] !== undefined ? { key, value, expected: expected[key] } : { key, value },
        ),
      })
      applyPrefs(written.snapshot.values)
    },
    speak: async locale => translator.set(await loadTranslator(locale)),
    route,
    navigate: next => {
      deps.location.write(formatRoute(next))
      readLocation()
    },
    clock: deps.clock,
    kv: deps.kv,
    draw: site => deps.pick?.(site) ?? Math.random(),
  }
}

/** The window's services on its backend; throws what `deps.dial` throws when there is none. */
export const createServices = async (deps: AppDeps, basics?: WindowBasics): Promise<Services> => {
  const initial = basics ?? (await createWindow(deps))
  const desktop = deps.bridge.boot.window.kind === 'main' ? desktopRequests() : null
  const backends = await createBackends(deps.dial, deps.bridge.boot.version, desktop?.forProfile)
  const window = { ...initial, ...scopedNavigation(initial, backends.connection, backends.home()) }

  const layout = createLayout(deps.kv, window.look)
  const home = await backends.client()
  const sessions = sessionLists(backends, false)
  const archivedSessions = sessionLists(backends, true)

  const commandLists = new Map<string, Map<string | null, Resource<Commands>>>()
  const slashCommands = (profile: string | null, cwd: string | null = null): Resource<Commands> => {
    const owner = profile ?? backends.home()
    const folders = commandLists.get(owner) ?? new Map<string | null, Resource<Commands>>()
    let resource = folders.get(cwd)
    if (resource === undefined) {
      resource = createResource(async () => (await backends.client(owner)).call('commands.list', { cwd }))
      folders.set(cwd, resource)
      commandLists.set(owner, folders)
    }
    return resource
  }

  // OS notifications for the chats this window follows (notify/chats.ts); chat windows only.
  const chatAlerts = createChatAlerts({
    bridge: deps.bridge,
    translator: window.translator,
    prefs: window.prefs,
    kv: window.kv,
    active: () => {
      const chat = services.chat.get()
      return chat.kind === 'session' ? chat.session : null
    },
    away: () => document.hidden || !document.hasFocus(),
    name: (profile, session) => {
      const live = conversations.peek(profile, session)
      return live ? chatName(live.transcript.get()) : null
    },
    open: (profile, session, prompt) =>
      conversations
        .peek(profile, session)
        ?.transcript.get()
        .prompts.some(p => p.id === prompt) ?? false,
    respond: async (profile, session, prompt, answer) => {
      const live = conversations.peek(profile, session)
      if (!live) throw new Error('The chat is no longer open in this window.')
      return live.respond(prompt, answer)
    },
    show: (profile, session) => openChat(services, { profile, session }),
  })
  const chatWindow = CHAT_WINDOWS.has(deps.bridge.boot.window.kind)

  const toasts = createToasts({
    after: (ms, run) => {
      const timer = setTimeout(run, ms)
      return () => clearTimeout(timer)
    },
  })
  const conversations = createConversations(backends, {
    kv: window.kv,
    clock: deps.clock,
    answered: (turn, session) => {
      chime(completionSound(window.prefs.get()), turn)
      // A newcomer's finished-task chats (onboarding/landing.ts): the greeting and the check-in read them.
      const before = services.prefs.get()[LEDGER_KEY] ?? null
      const counted = withFinishedChat(before ?? undefined, session)
      if (counted !== null)
        void services.writePrefs({ [LEDGER_KEY]: counted }, { [LEDGER_KEY]: before }).catch(() => undefined)
    },
    ...(chatWindow ? { observe: chatAlerts.observe } : {}),
    listChanged: profile => void sessions(profile).load(profile),
    // Keyed by the notice's id: the same notice again replaces its toast. No chat owns it.
    notice: (profile, notice) =>
      void toasts.show({ id: `notice:${profile}:${notice.id}`, kind: notice.level, message: notice.text }),
    turnStarted: (profile, cwd) => workspace.reviewTurns.started(profile, cwd),
    observed: (session, observed) => services.desktopPlugins.observed(session, observed),
  })

  const choice = profileChoice(window.bridge, backends.terminal)
  const scope = backends.home()
  // The home's server stream from the start: its notices (the chat-history index build) come before any chat opens.
  conversations.follow(scope)
  const profiles = createResource(async () => {
    const roster = await home.call('profiles.list')
    // A complete machine inventory always contains the base profile.
    // A missing or mismatched inventory cannot confirm a deletion.
    if (roster.serving !== scope || !roster.profiles.some(profile => profile.name === 'default'))
      throw new Error('The gateway returned an incomplete agent list.')
    return roster
  })
  const catalogs = new Map<string, Resource<ModelCatalog>>()
  const modelCatalog = (profile: string): Resource<ModelCatalog> => {
    let resource = catalogs.get(profile)
    if (!resource) {
      resource = createResource(async () => (await backends.client(profile)).call('models.list'))
      catalogs.set(profile, resource)
    }
    return resource
  }
  const models = modelCatalog(backends.home())
  const config = createResource(() => home.call('config.get', {}))
  await Promise.all([choice.load(), profiles.load(scope), models.load(scope), config.load(scope)])
  const awaitingRoster = profiles.state.get().status !== 'ready'
  const profileNames = new Set([scope, ...(profiles.state.get().value?.profiles.map(p => p.name) ?? [])])
  const tabs = createChatTabs(window, {
    home: scope,
    connection: backends.connection,
    splits: layout.splits,
    persist: window.bridge.boot.window.kind === 'main',
    initial: backends.terminal?.ssh && scope !== 'default' ? null : (choice.state.get()?.initial ?? null),
    profiles: profileNames,
    awaitingRoster,
    running: (profile, session) => {
      const transcript = conversations.peek(profile, session)?.transcript.get()
      return !!transcript && (shownStatus(transcript).running || transcript.prompts.length > 0)
    },
  })
  const chat = derive(tabs.active, tab => tab.route)
  const workspace = createWorkspace(window.bridge, backends, layout, tabs, {
    kv: window.kv,
    profiles: profileNames,
    awaitingRoster,
  })
  await workspace.ready
  // The agent's saved language wins over the machine's, as in main (`display.language`).
  const display = config.state.get().value?.values['display']
  const saved =
    display !== null && typeof display === 'object' && !Array.isArray(display)
      ? (display as Readonly<Record<string, unknown>>)['language']
      : undefined
  if (typeof saved === 'string' && isBundledLocale(saved) && saved !== window.translator.get().locale)
    await window.speak(saved)
  // A manual settings target persists across pages. Switching the focused
  // agent resets it, including on a restored or split chat.
  let focused = tabs.active.get().profile
  const settings = createSettingsStore({ client: profile => backends.client(profile), home: scope })
  // A profile name can be reused immediately after a rename or deletion.
  // Only an authoritative roster refresh retires peers. An offline gateway
  // must keep its streams, drafts and reconnect cursors.
  profiles.state.subscribe(() => {
    const { status, value, scope: source } = profiles.state.get()
    if (status !== 'ready' || !value || source !== scope) return
    const current = new Set(value.profiles.map(profile => profile.name))
    for (const name of profileNames) {
      if (name === scope || current.has(name)) continue
      profileNames.delete(name)
      conversations.retire(name)
      backends.retire(name)
      sessions.retire(name)
      archivedSessions.retire(name)
      workspace.projectsFor.retire(name)
      settings.retire(name)
      commandLists.delete(name)
      catalogs.delete(name)
    }
    for (const name of current) profileNames.add(name)
    if (awaitingRoster) {
      workspace.terminals.restoreProfiles()
      tabs.restoreProfiles()
    }
  })
  const snapshot = config.state.get().value
  if (snapshot) {
    settings.config(scope).push(scope, {
      values: snapshot.values,
      revision: snapshot.revision,
      auxiliaryPins: snapshot.auxiliary_pins,
    })
  }
  window.focusAppearance(backends.connection === 'local' ? focused : 'default')
  settings.scope.set(focused)
  tabs.active.subscribe(() => {
    const next = tabs.active.get().profile
    if (next !== focused) {
      focused = next
      if (backends.connection === 'local') window.focusAppearance(next)
      settings.scope.set(next)
    }
  })
  watchBackend(window, backends, toasts)
  // Lives as long as the window, like the toasts it shows.
  watchMcpHealth({
    connection: backends.connection,
    connected: backends.connected,
    profile: derive(tabs.active, tab => tab.profile),
    client: profile => backends.client(profile),
    kv: window.kv,
    toasts,
    t: window.translator,
    now: window.clock,
    every: (ms, run) => {
      const timer = setInterval(run, ms)
      return () => clearInterval(timer)
    },
    open: (profile, server) =>
      window.navigate({ kind: 'page', page: 'connections', query: { agentProfile: profile, server } }),
  })
  const playback = createPlayback(async (profile, text) =>
    (await backends.client(profile)).call('voice.speak', { text }),
  )
  const voice = createVoice(backends, playback, toasts)
  // Import the old local preference once. Main's atomic seed preserves a choice
  // another window made during startup, even when this window loaded earlier.
  const legacy = pick(config.state.get().value?.values ?? {}, 'voice.auto_tts')
  if (
    backends.connection === 'local' &&
    typeof legacy === 'boolean' &&
    window.prefs.get()[AUTO_SPEAK] === undefined
  ) {
    void window.bridge
      .invoke('prefs.write', { seed: true, changes: [{ key: AUTO_SPEAK, value: String(legacy) }] })
      .catch(() => undefined)
  }
  window.prefs.subscribe(() => {
    if (window.prefs.get()[AUTO_SPEAK] !== 'true' && playback.state.get()?.source === 'automatic')
      playback.stop()
  })
  let speakingTab = tabs.active.get().buffer
  tabs.active.subscribe(() => {
    const selected = tabs.active.get().buffer
    if (selected === speakingTab) return
    speakingTab = selected
    voice.end()
    playback.stop()
  })
  window.route.subscribe(() => {
    const current = window.route.get()
    if (current.kind === 'page' || current.kind === 'extension') voice.end()
  })

  const services: Services = {
    ...window,
    t: window.translator.get(),
    backends,
    profiles,
    choice,
    sessions,
    archivedSessions,
    sessionView: createSessionView(window, error => {
      toasts.show({ kind: 'error', message: error instanceof Error ? error.message : String(error) })
    }),
    slashCommands,
    models,
    modelCatalog,
    config,
    conversations,
    workspace,
    updates: createUpdates(window.bridge),
    confirmRestart: createStore(false),
    tutorial: createStore<Tutorial | null>(null),
    splash: createStore<ShownSplash | null>(null),
    checkInReopened: createStore(false),
    setupPhase: createStore<SetupPhase>('unknown'),
    chat,
    chatsOpen: layout.chats,
    statusBarOpen: layout.status,
    settings,
    setLocale: async locale => {
      await window.speak(locale)
      await settings.write(scope, 'display.language', locale)
    },
    toasts,
    playback,
    voice,
    skillDraft: createStore<{ readonly profile: string; readonly command: string } | null>(null),
    incomingInstall: createStore<IncomingInstall | null>(null),
    desktopPlugins: createDesktopPlugins(window, backends.connected, toasts, () => backends.client()),
    features: createFeatureSwitches(window.kv),
    markdown: createMarkdownKit(),
    f12: chatWindow
      ? createF12(deps.bridge, window.prefs, () => document.activeElement ?? document.body)
      : { record: () => () => undefined },
  }
  desktop?.attach(services)
  if (chatWindow) chatAlerts.listen()
  if (deps.bridge.boot.window.kind === 'main') offerKeepAwake(deps.bridge, toasts, window.translator)
  if (deps.bridge.boot.window.kind === 'main')
    announceRemoteDisplay(deps.bridge.boot, toasts, window.translator)
  window.bridge.on('git.worktreeCheck', request => {
    const uses = backends.connection === 'local' ? worktreeUsers(services) : null
    window.bridge.send('git.worktreeUsage', { request, uses })
  })
  return services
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
