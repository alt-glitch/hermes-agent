/**
 * Saved connections in the running app: the list (`store.ts`), the target it routes windows to
 * (`target.ts`), how each kind of target is dialed, the sign-ins, and the IPC handlers of
 * `ipc/features/connections.ts`. A change from any writer (this app, another window, the Web
 * app, the Python CLI) pushes `connections.changed`; a change of target re-dials.
 */

import type {
  BackendFailure,
  ConnectionsResult,
  ConnectionsView,
  ConnectionTest,
  HandlersOf,
  ProfileId,
  SavedConnection,
  SignInResult,
} from '@hermes/desktop-ipc'
import type { connectionsChannels } from '../../ipc/features/connections.ts'
import type { Dialer, Endpoint, Target } from '../backend.ts'
import { answers, isFailure } from '../backend.ts'
import type { Logger } from '../log.ts'
import type { MediaSource } from '../media.ts'
import { StoreBusy } from '../shared-file.ts'
import type { Authorize, Flow } from './oauth.ts'
import { exchangeForAgent, gatewayFlow, portalFlow, signIn, stale } from './oauth.ts'
import type { ConnectionId, Entry, Registry } from './registry.ts'
import { findEntry, parseRegistry, Refusal, removeEntry, saveEntry, setPrimary } from './registry.ts'
import { sshHosts } from './ssh-config.ts'
import type { SshTunnels } from './ssh.ts'
import type { ConnectionStore } from './store.ts'
import type { BackendTarget, Override } from './target.ts'
import { resolveTarget, targetOf, wsUrlOf } from './target.ts'
import { SignInAgain } from './tokens.ts'
import type { TokenKey } from './tokens.ts'

export interface ConnectionsDeps {
  readonly store: ConnectionStore
  readonly override: Override
  /** This device's dialer (`localDialer`). */
  readonly local: Dialer
  readonly ssh: SshTunnels
  /** The Hermes Cloud portal (`HERMES_PORTAL_BASE_URL`, else Nous Portal). */
  readonly portalUrl: string
  readonly authorize: Authorize
  /** Clears a sign-in window's browser session. */
  readonly forgetSession: (partition: string) => Promise<void>
  readonly home: string
  readonly log: Logger
  /** The profile a test dial uses. */
  readonly profile: () => ProfileId
  readonly onChanged: (view: ConnectionsView) => void
  /** The target may be another now, or a sign-in may unblock it: dial the primary again. */
  readonly redial: () => void
}

const CLOUD_PARTITION = 'persist:hermes-cloud'
const partitionOf = (id: string): string => `persist:hermes-oauth-${id}`

const reauth = (message: string): BackendFailure => ({ kind: 'reauth', message, retryable: false })
const messageOf = (error: unknown): string => (error instanceof Error ? error.message : String(error))

export class Connections {
  readonly #deps: ConnectionsDeps
  #registry: Registry = parseRegistry(null)
  /** A target kept for this launch after "Save for next restart"; null follows the list. */
  #kept: BackendTarget | null = null

  constructor(deps: ConnectionsDeps) {
    this.#deps = deps
  }

  async load(): Promise<void> {
    this.#registry = await this.#deps.store.read()
  }

  /** Follows changes other writers make to the list; returns the function that stops. */
  watch(): () => void {
    return this.#deps.store.watch(registry => this.#changed(registry))
  }

  /** Where windows dial now. */
  target(): Target {
    const target = this.#current()
    return { key: JSON.stringify(target), kind: target.kind, dial: this.#dialer(target) }
  }

  /**
   * Where `hermes-media://remote` reads a transcript's media: this disk for a local backend,
   * the gateway's `/api/files/stream` with a bearer for a remote or cloud one. An SSH host's
   * credential is a single-use ticket, which this route does not take: null.
   */
  async mediaSource(): Promise<MediaSource | null> {
    const target = this.#current()
    if (target.kind === 'local') return { kind: 'local' }
    if (target.kind === 'ssh') return null
    const token = await this.#tokenFor(target)
    return typeof token === 'string' ? { kind: 'remote', base: target.url, token } : null
  }

  view(): ConnectionsView {
    const tokens = this.#deps.store.tokens
    const cloudSignedIn = tokens.get({ id: null, url: this.#deps.portalUrl }) !== null
    return {
      primary: this.#registry.primary,
      connections: this.#registry.connections.map(entry =>
        savedView(entry, tokens.get.bind(tokens), cloudSignedIn),
      ),
      override: this.#deps.override?.kind ?? null,
      cloud: { signedIn: cloudSignedIn, portal: this.#deps.portalUrl },
      notices: this.#deps.store
        .notices()
        .map(
          n => `${n.connectionId === '' ? 'A saved connection' : n.connectionId}: ${n.field} (${n.reason})`,
        ),
    }
  }

  #current(): BackendTarget {
    return this.#kept ?? resolveTarget(this.#deps.override, this.#registry)
  }

  #changed(registry: Registry): void {
    const before = this.target().key
    this.#registry = registry
    this.#deps.onChanged(this.view())
    const after = this.#current()
    if (JSON.stringify(after) !== before) {
      this.#deps.ssh.closeExcept(after.kind === 'ssh' ? after.id : null)
      this.#deps.redial()
    }
  }

  #dialer(target: BackendTarget): Dialer {
    switch (target.kind) {
      case 'local':
        return this.#deps.local
      case 'ssh':
        return async (profile, step, options) => {
          step('ensure')
          return this.#deps.ssh.open(target.id, target.ssh, profile, options.recover)
        }
      case 'remote':
      case 'cloud':
        return async (_profile, step) => {
          step('connect')
          return this.#dialUrl(target)
        }
    }
  }

  async #dialUrl(
    target: Extract<BackendTarget, { kind: 'remote' | 'cloud' }>,
  ): Promise<Endpoint | BackendFailure> {
    if (!(await answers({ httpOrigin: target.url }, 5000))) {
      return target.kind === 'cloud'
        ? { kind: 'cloud-down', message: `Hermes Cloud does not answer at ${target.url}.`, retryable: true }
        : { kind: 'unreachable', message: `No Hermes backend answers at ${target.url}.`, retryable: true }
    }
    const token = await this.#tokenFor(target)
    return typeof token === 'string' ? { wsUrl: wsUrlOf(target.url), httpOrigin: target.url, token } : token
  }

  async #tokenFor(
    target: Extract<BackendTarget, { kind: 'remote' | 'cloud' }>,
  ): Promise<string | BackendFailure> {
    if (target.auth === 'token') {
      return target.token !== ''
        ? target.token
        : {
            kind: 'unauthorized',
            message: `The token for ${target.url} could not be read here; enter it again.`,
            retryable: false,
          }
    }
    const tokens = this.#deps.store.tokens
    const key: TokenKey = { id: target.id, url: target.url }
    try {
      return (await tokens.fresh(key, stale, set => gatewayFlow(target.url).rotate(set))).accessToken
    } catch (error) {
      if (!(error instanceof SignInAgain)) throw error
      if (target.kind !== 'cloud') return reauth(`Sign in to ${target.url} again.`)
    }
    if (target.agentId === null || target.id === null)
      return reauth('Sign in to Hermes Cloud to use this machine.')
    try {
      const portal = await tokens.fresh({ id: null, url: this.#deps.portalUrl }, stale, set =>
        portalFlow(this.#deps.portalUrl).rotate(set),
      )
      const bearer = await exchangeForAgent(this.#deps.portalUrl, portal.accessToken, target.agentId)
      await tokens.put(key, bearer)
      return bearer.accessToken
    } catch (error) {
      return reauth(`Sign in to Hermes Cloud again (${messageOf(error)}).`)
    }
  }

  async #update(change: (registry: Registry) => Registry, id: () => string): Promise<ConnectionsResult> {
    try {
      this.#changed(await this.#deps.store.update(change))
      return { ok: true, id: id(), view: this.view() }
    } catch (error) {
      if (error instanceof Refusal || error instanceof StoreBusy) return { ok: false, message: error.message }
      this.#deps.log.warn('connections', 'could not change the list', { error: messageOf(error) })
      return { ok: false, message: `The connection list could not be saved: ${messageOf(error)}` }
    }
  }

  async #signIn(
    flow: Flow,
    key: TokenKey,
    window: { partition: string; title: string },
  ): Promise<SignInResult> {
    const outcome = await signIn(flow, this.#deps.authorize, window)
    if (!outcome.ok) return outcome
    try {
      await this.#deps.store.tokens.put(key, outcome.set)
    } catch (error) {
      return { ok: false, cancelled: false, message: `The sign-in could not be saved: ${messageOf(error)}` }
    }
    this.#deps.onChanged(this.view())
    this.#deps.redial()
    return { ok: true, view: this.view() }
  }

  #cloudSignIn(): Promise<SignInResult> {
    return this.#signIn(
      portalFlow(this.#deps.portalUrl),
      { id: null, url: this.#deps.portalUrl },
      {
        partition: CLOUD_PARTITION,
        title: 'Sign in to Hermes Cloud',
      },
    )
  }

  async #test(entry: Entry): Promise<ConnectionTest> {
    const target = targetOf(entry)
    const outcome =
      target.kind === 'ssh'
        ? await this.#deps.ssh.ensure(target.ssh, this.#deps.profile())
        : await this.#dialer(target)(this.#deps.profile(), () => undefined, { recover: false })
    return isFailure(outcome) ? { ok: false, failure: outcome } : { ok: true }
  }

  handlers(): HandlersOf<typeof connectionsChannels> {
    let saved: ConnectionId | null = null
    const entryOf = (id: string): Entry | undefined => findEntry(this.#registry, id)
    return {
      'connections.list': () => this.view(),
      'connections.save': input =>
        this.#update(
          registry => {
            const result = saveEntry(registry, input)
            saved = result.id
            return result.registry
          },
          () => saved ?? '',
        ),
      'connections.remove': ({ id }) =>
        this.#update(
          registry => removeEntry(registry, id),
          () => id,
        ),
      'connections.setPrimary': ({ id, now }) => {
        // Later: this launch keeps the target it has; an applied change lets go of it.
        this.#kept = now === false ? this.#current() : null
        return this.#update(
          registry => setPrimary(registry, id),
          () => id,
        )
      },
      'connections.test': async ({ id }) => {
        const entry = entryOf(id)
        if (entry === undefined)
          return {
            ok: false,
            failure: {
              kind: 'unreachable',
              message: 'That connection is no longer saved.',
              retryable: false,
            },
          }
        return this.#test(entry)
      },
      'connections.signIn': async ({ id }) => {
        const entry = entryOf(id)
        if (entry?.kind === 'cloud') return this.#cloudSignIn()
        if (entry?.kind !== 'remote' || entry.authMode !== 'oauth')
          return { ok: false, cancelled: false, message: 'This connection does not use a sign-in.' }
        return this.#signIn(
          gatewayFlow(entry.url),
          { id: entry.id, url: entry.url },
          {
            partition: partitionOf(entry.id),
            title: `Sign in to ${entry.label}`,
          },
        )
      },
      'connections.signOut': async ({ id }) => {
        const entry = entryOf(id)
        if (entry?.kind === 'remote' || entry?.kind === 'cloud') {
          await this.#deps.store.tokens.drop({ id: entry.id, url: entry.url })
          await this.#deps.forgetSession(partitionOf(entry.id))
        }
        const view = this.view()
        this.#deps.onChanged(view)
        return view
      },
      'connections.sshHosts': () => sshHosts(this.#deps.home),
      'cloud.signIn': () => this.#cloudSignIn(),
      'cloud.signOut': async () => {
        const tokens = this.#deps.store.tokens
        await tokens.drop({ id: null, url: this.#deps.portalUrl })
        // The machine bearers came from that session: they go with it.
        await tokens.dropIds(this.#registry.connections.filter(c => c.kind === 'cloud').map(c => c.id))
        await this.#deps.forgetSession(CLOUD_PARTITION)
        const view = this.view()
        this.#deps.onChanged(view)
        return view
      },
    }
  }
}

function savedView(
  entry: Entry,
  signedIn: (key: TokenKey) => unknown,
  cloudSignedIn: boolean,
): SavedConnection {
  const blank = { url: null, authMode: null, tokenSet: false, signedIn: false }
  const noSsh = {
    host: null,
    user: null,
    port: null,
    keyPath: null,
    remoteHermesPath: null,
    remoteProfile: null,
  }
  const head = { id: entry.id, kind: entry.kind, label: entry.label }
  if (entry.kind === 'local') return { ...head, ...blank, ...noSsh }
  if (entry.kind === 'ssh') return { ...head, ...blank, ...entry.ssh }
  return {
    ...head,
    ...noSsh,
    url: entry.url,
    authMode: entry.authMode,
    tokenSet: entry.token !== null,
    signedIn:
      signedIn({ id: entry.id, url: entry.url }) !== null || (entry.kind === 'cloud' && cloudSignedIn),
  }
}
