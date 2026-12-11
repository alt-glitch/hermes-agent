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
import { isBundledLocale, loadTranslator, type Shell, type Translator } from '../i18n/load'
import { createBackends, type Backends, type Dial } from './backends'
import { formatRoute, parseRoute, type Route } from './routes'
import { createSettingsStore, type SettingsStore } from '../settings/store'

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

export interface Services {
  readonly bridge: Bridge
  readonly backends: Backends
  readonly t: Translator
  readonly look: ReadStore<Look>
  /** The machine's UI preferences as stored (`prefs.read`), kept current. */
  readonly prefs: ReadStore<Readonly<Record<string, string>>>
  readonly route: ReadStore<Route>
  navigate(route: Route): void
  readonly profiles: Resource<Profiles>
  /** The chat list of one profile. */
  sessions(profile: string): Resource<SessionPage>
  readonly models: Resource<ModelCatalog>
  readonly config: Resource<ConfigSnapshot>
  /** The chat panel beside the rail is shown. */
  readonly chatsOpen: Store<boolean>
  readonly statusBarOpen: Store<boolean>
  readonly clock: () => number
  /** Settings: config per profile, schema defaults, unconfirmed edits. */
  readonly settings: SettingsStore
  /** Write machine UI preferences (null removes a key); the look follows the stored result. */
  writePrefs(changes: Readonly<Record<string, string | null>>): Promise<void>
  /** The translator for the current language and shell; the root re-provides `t` from it. */
  readonly translator: ReadStore<Translator>
  /** Show the app in `locale` and save it as the agent's `display.language`. */
  setLocale(locale: string): Promise<void>
}

const SHELL_KEY = 'hermes.desktop.agentShell.v1'
const THEME_KEY = 'hermes-desktop-mode-v1'

/** The browser window keeps the classic look and wording whichever shell the user chose. */
const lookFrom = (values: Readonly<Record<string, string>>, kind: string): Look => ({
  shell: kind === 'browser' || values[SHELL_KEY] === 'false' ? 'classic' : 'portal',
  theme: values[THEME_KEY] === 'dark' ? 'dark' : 'light',
})

export const createServices = async (deps: AppDeps): Promise<Services> => {
  const { bridge } = deps
  const prefs = await bridge.invoke('prefs.read')
  const kind = bridge.boot.window.kind
  const look = createStore(lookFrom(prefs.values, kind))
  const stored = createStore<Readonly<Record<string, string>>>(prefs.values)
  const [backends, t] = await Promise.all([
    createBackends(deps.dial, bridge.boot.version),
    loadTranslator(bridge.boot.locale, look.get().shell),
  ])
  const translator = createStore(t)
  // The shell decides the wording too: switch the translator before the look, so the new shell
  // never draws a frame in the old shell's words.
  const applyPrefs = async (values: Readonly<Record<string, string>>): Promise<void> => {
    stored.set(values)
    const next = lookFrom(values, kind)
    const current = translator.get()
    if (next.shell !== current.shell) translator.set(await loadTranslator(current.locale, next.shell))
    look.set(next)
  }
  bridge.on('prefs.changed', snapshot => void applyPrefs(snapshot.values))

  const route = createStore(parseRoute(deps.location.read()))
  deps.location.subscribe(() => route.set(parseRoute(deps.location.read())))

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
  if (typeof saved === 'string' && isBundledLocale(saved) && saved !== t.locale)
    translator.set(await loadTranslator(saved, look.get().shell))
  const settings = createSettingsStore({ client: profile => backends.client(profile), home: scope })

  return {
    bridge,
    backends,
    t: translator.get(),
    translator,
    look,
    prefs: stored,
    route,
    navigate: next => deps.location.write(formatRoute(next)),
    profiles,
    sessions,
    models,
    config,
    chatsOpen: createStore(true),
    statusBarOpen: createStore(true),
    clock: deps.clock,
    settings,
    writePrefs: async changes => {
      const written = await bridge.invoke('prefs.write', {
        changes: Object.entries(changes).map(([key, value]) => ({ key, value })),
      })
      await applyPrefs(written.snapshot.values)
    },
    setLocale: async locale => {
      translator.set(await loadTranslator(locale, look.get().shell))
      await settings.write(scope, 'display.language', locale)
    },
  }
}

export const ServicesContext = createContext<Services | null>(null)

export const useServices = (): Services => {
  const services = useContext(ServicesContext)
  if (services === null) throw new Error('useServices outside the app root')
  return services
}
