/**
 * The composition root: every feature store, built once per window from what the window was
 * given (the bridge to Electron, a way to dial the backend, storage, a clock), and handed to
 * React through one context. Nothing here is module-level state.
 */

import type { Bridge } from '@hermes/desktop-ipc'
import type { ConfigSnapshot, ModelCatalog, Profiles, SessionPage } from '@hermes/wire'
import { createContext, useContext } from 'react'

import type { KeyValue } from '../core/kv'
import { createResource, type Resource } from '../core/latest'
import { createStore, type ReadStore, type Store } from '../core/store'
import { loadTranslator, type Shell, type Translator } from '../i18n/load'
import { createConversations, type Conversations } from '../session/conversations'
import { createBackends, type Backends, type Dial } from './backends'
import { formatRoute, parseRoute, type Route } from './routes'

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
}

/** The machine's UI preferences that decide what the shell looks like. */
export interface Look {
  readonly shell: Shell
  readonly theme: 'light' | 'dark'
}

/** What a window has before its backend answers: enough to paint the boot screens. */
export interface WindowBasics {
  readonly bridge: Bridge
  readonly t: Translator
  readonly look: ReadStore<Look>
  readonly route: ReadStore<Route>
  navigate(route: Route): void
  readonly clock: () => number
  /** This machine's renderer storage (localStorage in the app). */
  readonly kv: KeyValue
}

export interface Services extends WindowBasics {
  readonly backends: Backends
  readonly profiles: Resource<Profiles>
  /** The chat list of one profile. */
  sessions(profile: string): Resource<SessionPage>
  readonly models: Resource<ModelCatalog>
  readonly config: Resource<ConfigSnapshot>
  /** Every conversation this window has open, followed while it lives. */
  readonly conversations: Conversations
  /** The chat panel beside the rail is shown. */
  readonly chatsOpen: Store<boolean>
  readonly statusBarOpen: Store<boolean>
}

const SHELL_KEY = 'hermes.desktop.agentShell.v1'
const THEME_KEY = 'hermes-desktop-mode-v1'

/** The browser window keeps the classic look and wording whichever shell the user chose. */
const lookFrom = (values: Readonly<Record<string, string>>, kind: string): Look => ({
  shell: kind === 'browser' || values[SHELL_KEY] === 'false' ? 'classic' : 'portal',
  theme: values[THEME_KEY] === 'dark' ? 'dark' : 'light',
})

/** The window's look, words and route; no backend is needed, so the first paint waits on nothing slow. */
export const createWindow = async (deps: AppDeps): Promise<WindowBasics> => {
  const { bridge } = deps
  const prefs = await bridge.invoke('prefs.read')
  const kind = bridge.boot.window.kind
  const look = createStore(lookFrom(prefs.values, kind))
  bridge.on('prefs.changed', snapshot => look.set(lookFrom(snapshot.values, kind)))
  const t = await loadTranslator(bridge.boot.locale, look.get().shell)
  const route = createStore(parseRoute(deps.location.read()))
  deps.location.subscribe(() => route.set(parseRoute(deps.location.read())))
  return {
    bridge,
    t,
    look,
    route,
    navigate: next => deps.location.write(formatRoute(next)),
    clock: deps.clock,
    kv: deps.kv,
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

  const conversations = createConversations(backends, {
    clock: deps.clock,
    listChanged: profile => void sessions(profile).load(profile),
  })

  const profiles = createResource(() => home.call('profiles.list'))
  const models = createResource(() => home.call('models.list'))
  const config = createResource(() => home.call('config.get', {}))
  const scope = backends.home()
  await Promise.all([profiles.load(scope), models.load(scope), config.load(scope)])

  return {
    ...window,
    backends,
    profiles,
    sessions,
    models,
    config,
    conversations,
    chatsOpen: createStore(true),
    statusBarOpen: createStore(true),
  }
}

export const ServicesContext = createContext<Services | null>(null)

export const useServices = (): Services => {
  const services = useContext(ServicesContext)
  if (services === null) throw new Error('useServices outside the app root')
  return services
}
