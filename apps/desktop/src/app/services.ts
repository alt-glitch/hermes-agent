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

export interface Services {
  readonly bridge: Bridge
  readonly backends: Backends
  readonly t: Translator
  readonly look: ReadStore<Look>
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
  /** A number in [0, 1) for a named random pick (see PickSite). */
  draw(site: PickSite): number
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

export const createServices = async (deps: AppDeps): Promise<Services> => {
  const { bridge } = deps
  const prefs = await bridge.invoke('prefs.read')
  const kind = bridge.boot.window.kind
  const system = systemAppearance()
  let values = prefs.values
  const look = createStore(lookFrom(values, kind, system.dark()))
  const repaint = (): void => look.set(lookFrom(values, kind, system.dark()))
  bridge.on('prefs.changed', snapshot => {
    values = snapshot.values
    repaint()
  })
  system.subscribe(repaint)
  const [backends, t] = await Promise.all([
    createBackends(deps.dial, bridge.boot.version),
    loadTranslator(bridge.boot.locale, look.get().shell),
  ])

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

  return {
    bridge,
    backends,
    t,
    look,
    route,
    navigate: next => deps.location.write(formatRoute(next)),
    profiles,
    sessions,
    models,
    config,
    chatsOpen: createStore(true),
    statusBarOpen: createStore(true),
    clock: deps.clock,
    draw: site => deps.pick?.(site) ?? Math.random(),
  }
}

export const ServicesContext = createContext<Services | null>(null)

export const useServices = (): Services => {
  const services = useContext(ServicesContext)
  if (services === null) throw new Error('useServices outside the app root')
  return services
}
