/**
 * Saved connections in the running app: the list (`store.ts`), the target it routes windows to
 * (`target.ts`), how each kind of target is dialed, the sign-ins, and the IPC handlers of
 * `ipc/features/connections.ts`. A change from any writer (this app, another window, the Web
 * app, the Python CLI) pushes `connections.changed`; a change of target re-dials.
 */

import { createHash, randomUUID } from 'node:crypto'
import { dirname } from 'node:path'
import { groupEndpoint } from '../group-journal.ts'
import { CloudTransfer } from './transfer.ts'
import { DEFAULT_PROFILE, parseProfileId } from '@hermes/desktop-ipc'
import type {
  BackendFailure,
  ConnectionsResult,
  ConnectionsView,
  ConnectionTest,
  HandlersOf,
  ManagedUpdateResult,
  ManagedUpdateScope,
  ParamsOf,
  ProfileId,
  SavedConnection,
  SignInResult,
  TerminalOwner,
} from '@hermes/desktop-ipc'
import type { connectionsChannels } from '../../ipc/features/connections.ts'
import type { Dialer, Target } from '../backend.ts'
import { isFailure } from '../backend.ts'
import type { Logger } from '../log.ts'
import type { TerminalTarget } from '../workspace/terminal.ts'
import type { MediaSource } from '../media.ts'
import { StoreBusy } from '../shared-file.ts'
import type { Authorize, Flow } from './oauth.ts'
import { AGENT_PROVIDER, PORTAL_PROVIDER, gatewayFlow, portalFlow, signIn, stale } from './oauth.ts'
import type { ConnectionId, Entry, Registry, SshTarget } from './registry.ts'
import { findEntry, LOCAL_ID, parseRegistry, Refusal, saveEntry, setPrimary } from './registry.ts'
import { extraHeaders, GatewayHandshakes, headerNames } from './headers.ts'
import { gatewayAuthentication, remoteEndpoint, testUpgrade } from './remote.ts'
import { sshDefaults, sshHosts } from './ssh-config.ts'
import type { SshTunnels } from './ssh.ts'
import type { ConnectionStore } from './store.ts'
import type { BackendTarget, Override } from './target.ts'
import { resolveTarget, targetOf, usesCloudPortal } from './target.ts'
import { SignInAgain } from './tokens.ts'
import { CloudAccess, CloudStopped } from './cloud.ts'
import { atMachine, disconnect, syncCloud } from './cloud-sync.ts'
import { PeerBackends, type PeerTarget } from './peers.ts'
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
  readonly forgetProfile?: (gateway: string) => Promise<void>
  readonly onChanged: (view: ConnectionsView) => void
  readonly protectEdits?: () => boolean
  /** The target may be another now, or a sign-in may unblock it: dial the primary again. */
  readonly redial: () => void
  /** The main window's id: `connections.dial` hands out credentials for every saved machine, to it alone. */
  readonly mainWindow?: () => number | null
}

const CLOUD_PARTITION = 'persist:hermes-cloud'
const partitionOf = (id: string): string => `persist:hermes-oauth-${id}`

const reauth = (message: string): BackendFailure => ({ kind: 'reauth', message, retryable: false })
const messageOf = (error: unknown): string => (error instanceof Error ? error.message : String(error))

export class Connections {
  readonly #deps: ConnectionsDeps
  #registry: Registry = parseRegistry(null)
  /** A selection for this launch. Null follows the saved primary. */
  #selected: string | null = null
  #generation = 0
  #requests = new AbortController()
  readonly #cloud: CloudAccess
  readonly #transfer = new CloudTransfer()
  readonly handshakes = new GatewayHandshakes()
  /** The managed update running for each SSH connection; a second request joins it (main's gate). */
  readonly #updates = new Map<string, Promise<ManagedUpdateResult>>()
  /** Backends on the other saved connections, for Bot Mode's relay (`connections.dial`). */
  readonly #peers: PeerBackends

  constructor(deps: ConnectionsDeps) {
    this.#deps = deps
    this.#cloud = new CloudAccess(deps.portalUrl, deps.store.tokens)
    this.#peers = new PeerBackends(id => this.#peerTarget(id), deps.log)
  }

  async load(): Promise<void> {
    this.#registry = await this.#deps.store.read()
    if (this.#registry.rest['launchMode'] === 'last-used') this.#selected = this.#registry.lastUsed
  }

  /** Follows changes other writers make to the list; returns the function that stops. */
  watch(): () => void {
    return this.#deps.store.watch(registry => this.#changed(registry))
  }

  /** Where windows dial now. */
  target(): Target {
    const target = this.#current()
    return {
      key: String(this.#generation),
      groupEndpoint: groupEndpoint(target),
      gateway: target.kind === 'local' ? 'local' : (target.id ?? 'env'),
      generation: this.#generation,
      kind: target.kind,
      ...(target.kind === 'ssh'
        ? { initialProfile: parseProfileId(target.ssh.remoteProfile ?? '') ?? DEFAULT_PROFILE }
        : {}),
      dial: this.#dialer(target, this.#generation),
    }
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
    return typeof token === 'string'
      ? { kind: 'remote', base: target.url, token, headers: target.headers }
      : null
  }

  view(): ConnectionsView {
    const tokens = this.#deps.store.tokens
    const cloudSignedIn = this.#cloud.signedIn()
    return {
      active: this.target().gateway,
      generation: this.#generation,
      launchMode: this.#registry.rest['launchMode'] === 'last-used' ? 'last-used' : 'primary',
      primary: this.#registry.primary,
      connections: this.#registry.connections.map(entry =>
        savedView(entry, tokens.get.bind(tokens), cloudSignedIn),
      ),
      override: this.#deps.override?.kind ?? null,
      cloud: { signedIn: cloudSignedIn, portal: this.#deps.portalUrl },
      canRecover: this.#deps.store.canRecover(this.#registry, this.#deps.portalUrl),
      notices: this.#deps.store
        .notices()
        .map(
          n => `${n.connectionId === '' ? 'A saved connection' : n.connectionId}: ${n.field} (${n.reason})`,
        ),
    }
  }

  downloadSignal(gateway: string, generation: number, devicePath: boolean): AbortSignal {
    const target = this.target()
    if (
      gateway !== target.gateway ||
      generation !== target.generation ||
      (devicePath && target.kind !== 'local')
    )
      throw new Error('The active gateway has changed.')
    return this.#requests.signal
  }

  /**
   * `url` as this machine can load it (main's `reachablePreviewUrl`): an SSH host's loopback
   * address through a forward over that connection; anything else, or a forward that fails,
   * unchanged (the browser pane explains a remote loopback address it still cannot load).
   */
  async reach(profile: ProfileId, url: string): Promise<string> {
    const target = this.#current()
    if (target.kind !== 'ssh') return url
    try {
      return (await this.#deps.ssh.reach(target.id, profile, url)) ?? url
    } catch (error) {
      this.#deps.log.warn(
        'ssh',
        `browser reach failed for ${url}: ${error instanceof Error ? error.message : String(error)}`,
      )
      return url
    }
  }

  /** A stale window must not direct its next keystrokes or working directory to another host. */
  terminal(owner: TerminalOwner | undefined, cwd: string | undefined): TerminalTarget | null {
    const target = this.#current()
    const signal = this.#requests.signal
    if (!owner) return target.kind === 'local' ? { kind: 'local', signal } : null
    if (
      owner.generation !== this.#generation ||
      owner.gateway !== this.target().gateway ||
      owner.ssh !== (target.kind === 'ssh')
    )
      return null
    if (target.kind === 'local') return { kind: 'local', signal }
    // URL and cloud gateways can explicitly open a device shell, always at home.
    if (target.kind !== 'ssh') return cwd === undefined ? { kind: 'device', signal } : null
    return this.#deps.ssh.terminal(target.id, owner.profile, cwd)
  }

  #managedUpdate(id: string): Promise<ManagedUpdateResult> {
    const running = this.#updates.get(id)
    if (running) return running
    const correlationId = randomUUID()
    const entry = findEntry(this.#registry, id)
    const refused = (message: string): Promise<ManagedUpdateResult> =>
      Promise.resolve({
        connectionId: id,
        correlationId,
        ok: false,
        outcome: 'refused',
        message,
        preVersion: null,
        postVersion: null,
        scopes: [],
      })
    if (!entry) return refused(`No connection with id "${id}".`)
    // main's words: a URL gateway or a cloud machine updates itself.
    if (entry.kind !== 'ssh')
      return refused('Only registered Desktop-managed SSH connections can use this update lifecycle.')
    const run = this.#runManagedUpdate(entry.id, entry.ssh, correlationId).finally(() =>
      this.#updates.delete(id),
    )
    this.#updates.set(id, run)
    return run
  }

  async #runManagedUpdate(
    id: ConnectionId,
    ssh: SshTarget,
    correlationId: string,
  ): Promise<ManagedUpdateResult> {
    const tunnels = this.#deps.ssh
    const log = this.#deps.log
    const profiles = tunnels.attached(id)
    log.info('connections', `managed update ${correlationId} on ${id} (${profiles.length} attached)`)
    const preVersion = await tunnels.version(ssh)
    const failed = await tunnels.update(ssh, correlationId)
    const head = { connectionId: id, correlationId, preVersion }
    if (failed !== null) {
      log.warn('connections', `managed update ${correlationId} failed: ${failed}`)
      return { ...head, ok: false, outcome: 'update-failed', message: failed, postVersion: null, scopes: [] }
    }
    const postVersion = await tunnels.version(ssh)
    // Attach each profile again: `--recover` replaces a gateway still on the old code.
    const scopes: ManagedUpdateScope[] = await Promise.all(
      profiles.map(async profile => {
        const opened = await tunnels.open(id, ssh, profile, true)
        return isFailure(opened)
          ? { profile, restored: false, error: opened.message }
          : { profile, restored: true, error: null }
      }),
    )
    const current = this.#current()
    if (current.kind === 'ssh' && current.id === id && scopes.some(scope => scope.restored))
      this.#deps.redial()
    const unrestored = scopes.filter(scope => !scope.restored)
    log.info('connections', `managed update ${correlationId}: ${preVersion ?? '?'} -> ${postVersion ?? '?'}`)
    return unrestored.length === 0
      ? { ...head, ok: true, outcome: 'updated', message: null, postVersion, scopes }
      : {
          ...head,
          ok: false,
          outcome: 'restore-failed',
          message: unrestored.map(scope => `${scope.profile}: ${scope.error ?? ''}`).join('; '),
          postVersion,
          scopes,
        }
  }

  /**
   * A saved connection as a peer: its own dialer, keyed by what dialing it means (a changed address,
   * token or header makes a new key, as the active target's generation does).
   */
  #peerTarget(id: string): PeerTarget {
    const entry = findEntry(this.#registry, id)
    if (!entry) return { refused: 'That connection is no longer saved.' }
    const target = targetOf(entry)
    if (target.kind === 'local')
      return { refused: "This computer's gateway is reached as the active connection only." }
    const digest = createHash('sha256').update(JSON.stringify(target)).digest('hex').slice(0, 32)
    return {
      target: {
        key: `${this.#generation}:${digest}`,
        gateway: id,
        generation: this.#generation,
        kind: target.kind,
        dial: this.#dialer(target, this.#generation),
      },
    }
  }

  #current(registry = this.#registry, selected = this.#selected): BackendTarget {
    const chosen = selected === null ? undefined : findEntry(registry, selected)
    if (chosen && this.#deps.override === null) return targetOf(chosen)
    return resolveTarget(this.#deps.override, registry)
  }

  #leaveWithEdits(registry: Registry, selected = this.#selected) {
    return (
      this.#current().kind === 'local' &&
      this.#current(registry, selected).kind !== 'local' &&
      this.#deps.protectEdits?.()
    )
  }

  #changed(registry: Registry, selected = this.#selected, reauthorize = false): void {
    const before = this.#current()
    // Another writer may have changed the saved primary. Accept its list but
    // keep this launch on the local host until the user can safely switch.
    if (this.#leaveWithEdits(registry, selected)) selected = LOCAL_ID
    this.#registry = registry
    this.#selected = selected !== null && findEntry(registry, selected) ? selected : null
    this.#peers.keep(new Set(registry.connections.map(entry => entry.id)))
    const after = this.#current()
    const changed = reauthorize || JSON.stringify(after) !== JSON.stringify(before)
    if (changed) {
      this.#requests.abort()
      this.#requests = new AbortController()
      this.handshakes.clear()
      this.#generation++
    }
    this.#deps.onChanged(this.view())
    if (changed) {
      this.#deps.ssh.closeExcept(null)
      this.#deps.redial()
    }
  }

  #dialer(target: BackendTarget, generation?: number): Dialer {
    const thisTarget = this.#requests.signal
    switch (target.kind) {
      case 'local':
        return this.#deps.local
      case 'ssh':
        return async (profile, step, options) => {
          step('ensure')
          // The saved SSH profile chooses the initial tab. Later dials name the selected profile.
          return this.#deps.ssh.open(
            target.id,
            { ...target.ssh, remoteProfile: null },
            profile,
            options.recover,
          )
        }
      case 'remote':
      case 'cloud':
        return async (profile, step) => {
          step('connect')
          const signal = usesCloudPortal(target)
            ? AbortSignal.any([thisTarget, this.#cloud.signal])
            : thisTarget
          const endpoint = await remoteEndpoint(target, profile, () => this.#tokenFor(target), signal)
          if (!signal.aborted && usesCloudPortal(target) && isFailure(endpoint) && endpoint.kind === 'reauth')
            this.#cloud.clear()
          if (generation === this.#generation && !isFailure(endpoint) && Object.keys(target.headers).length)
            return { ...endpoint, wsUrl: this.handshakes.issue(endpoint.wsUrl, target.headers) }
          return endpoint
        }
    }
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
    try {
      if (usesCloudPortal(target))
        return await this.#cloud.bearer(target.url, target.agentId, target.accountId)
      const tokens = this.#deps.store.tokens
      const key: TokenKey = { id: target.id, url: target.url }
      const provider = tokens.get(key)?.provider
      if (provider === PORTAL_PROVIDER || provider === AGENT_PROVIDER)
        return reauth('Sign in to this gateway again.')
      return (
        await tokens.fresh(key, stale, set => gatewayFlow(target.url, undefined, target.headers).rotate(set))
      ).accessToken
    } catch (error) {
      if (error instanceof SignInAgain || error instanceof Refusal) return reauth(error.message)
      if (!usesCloudPortal(target)) throw error
      if (error instanceof CloudStopped)
        return { kind: 'cloud-down', message: error.message, retryable: false }
      return {
        kind: 'cloud-down',
        message: 'Hermes Cloud is unavailable. Try signing in again or retry shortly.',
        retryable: true,
      }
    }
  }

  /** A repair supplies a replacement secret, never a new address. Compare
   * the active endpoint and credentials with the on-disk row before dialing
   * and again under the writer lock. The registry watcher can lag behind. */
  #draft(registry: Registry, input: ParamsOf<'connections.save'>) {
    if (input.repairGeneration === undefined) return input
    const target = this.#current()
    const saved = input.id && findEntry(registry, input.id)
    if (
      this.#generation !== input.repairGeneration ||
      target.kind !== 'remote' ||
      target.auth !== 'token' ||
      target.id !== input.id ||
      !saved ||
      saved.kind !== 'remote' ||
      saved.label !== input.label ||
      JSON.stringify(target) !== JSON.stringify(this.#current(registry))
    ) {
      throw new Refusal('The active gateway changed. Check the connection and enter the token again.')
    }
    if (!input.token?.trim()) throw new Refusal('Remote gateway session token is required.')
    return { kind: saved.kind, id: saved.id, label: saved.label, token: input.token }
  }

  async #update(
    change: (registry: Registry) => Registry,
    id: () => string,
    selected?: string | null,
    mode?: 'edit' | 'repair',
  ): Promise<ConnectionsResult> {
    try {
      const updated = await this.#deps.store.update(registry => {
        const next = change(registry)
        if (this.#leaveWithEdits(next, selected))
          throw new Refusal('Resolve unsaved file edits before switching gateways.')
        return next
      }, mode)
      this.#changed(updated, selected)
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
    window: { partition: string; title: string; headers?: Readonly<Record<string, string>> },
  ): Promise<SignInResult> {
    const outcome = await signIn(flow, this.#deps.authorize, window)
    if (!outcome.ok) return outcome
    try {
      await this.#deps.store.tokens.put(key, outcome.set)
    } catch (error) {
      return { ok: false, cancelled: false, message: `The sign-in could not be saved: ${messageOf(error)}` }
    }
    if (key.id === null) this.#cloud.clear()
    this.#authorizationChanged(key.id)
    return { ok: true, view: this.view() }
  }

  #authorizationChanged(id: string | null): void {
    const target = this.#current()
    const active = id === null ? usesCloudPortal(target) : target.kind === 'remote' && target.id === id
    this.#changed(this.#registry, this.#selected, active)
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
        ? await this.#deps.ssh.ensure(target.ssh, DEFAULT_PROFILE)
        : await this.#dialer(target)(
            target.kind === 'local' ? this.#deps.profile() : DEFAULT_PROFILE,
            () => undefined,
            { recover: false },
          )
    if (isFailure(outcome)) return { ok: false, failure: outcome }
    if (target.kind === 'remote' || target.kind === 'cloud') {
      const failure = await testUpgrade(outcome)
      if (failure) return { ok: false, failure }
    }
    return { ok: true }
  }

  handlers(): HandlersOf<typeof connectionsChannels> {
    const entryOf = (id: string): Entry | undefined => findEntry(this.#registry, id)
    return {
      'connections.list': () => this.view(),
      'connections.dial': ({ id, profile }, caller) =>
        this.#deps.mainWindow?.() === caller.windowId
          ? this.#peers.connect(id, profile)
          : Promise.resolve({
              ok: false,
              failure: {
                kind: 'start-failed',
                message: 'Only the main window relays between machines.',
                retryable: false,
              },
            }),
      'connections.authentication': gatewayAuthentication,
      'connections.recover': async () => {
        try {
          const { registry, recovered } = await this.#deps.store.recover(this.#deps.portalUrl)
          const active = this.#current()
          if (recovered.has(null)) this.#cloud.clear()
          const reauthorize = usesCloudPortal(active)
            ? recovered.has(null)
            : active.kind === 'remote' && active.id !== null && recovered.has(active.id)
          this.#changed(registry, this.#selected, reauthorize)
          return { ok: true, id: registry.primary, view: this.view() }
        } catch {
          return {
            ok: false,
            message: 'Could not recover the saved credentials. Refresh the list and try again.',
          }
        }
      },
      'connections.save': input => {
        let saved = ''
        return this.#update(
          registry => {
            const result = saveEntry(registry, this.#draft(registry, input))
            saved = result.id
            return result.registry
          },
          () => saved,
          undefined,
          input.repairGeneration === undefined ? 'edit' : 'repair',
        )
      },
      'connections.select': ({ id }) =>
        this.#update(
          registry => ({
            ...registry,
            lastUsed: setPrimary(registry, id).primary,
          }),
          () => id,
          id,
        ),
      'connections.launchMode': launchMode =>
        this.#update(
          registry => ({
            ...registry,
            rest: { ...registry.rest, launchMode },
          }),
          () => this.#registry.primary,
        ),
      'connections.remove': async ({ id }) => {
        const result = await this.#update(
          registry => disconnect(registry, id),
          () => id,
        )
        if (result.ok)
          await this.#deps.forgetProfile?.(id).catch(() => {
            this.#deps.log.warn('connections', 'Could not clear the removed gateway’s remembered profile.')
          })
        return result
      },
      'connections.setPrimary': ({ id, now }) =>
        this.#update(
          registry => {
            const next = setPrimary(registry, id)
            return { ...next, lastUsed: next.primary }
          },
          () => id,
          now === false ? this.target().gateway : null,
        ),
      'connections.test': async input => {
        try {
          const registry =
            'draft' in input && input.draft.repairGeneration !== undefined
              ? await this.#deps.store.update(current => current, 'repair')
              : this.#registry
          const draft = 'draft' in input ? saveEntry(registry, this.#draft(registry, input.draft)) : null
          const entry = 'id' in input ? entryOf(input.id) : draft && findEntry(draft.registry, draft.id)
          if (!entry) throw new Refusal('That connection is no longer saved.')
          return await this.#test(entry)
        } catch (error) {
          return { ok: false, failure: { kind: 'unreachable', message: messageOf(error), retryable: false } }
        }
      },
      'connections.signIn': async ({ id }) => {
        const entry = entryOf(id)
        if (entry?.kind === 'cloud') return this.#cloudSignIn()
        if (entry?.kind !== 'remote' || entry.authMode !== 'oauth')
          return { ok: false, cancelled: false, message: 'This connection does not use a sign-in.' }
        const headers = extraHeaders(entry.rest['headers'])
        return this.#signIn(
          gatewayFlow(entry.url, undefined, headers),
          { id: entry.id, url: entry.url },
          {
            partition: partitionOf(entry.id),
            headers,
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
        this.#authorizationChanged(id)
        return this.view()
      },
      'connections.sshHosts': () => sshHosts(this.#deps.home),
      'connections.sshResolve': host => sshDefaults(this.#deps.home, host),
      'connections.updateManaged': ({ id }) => this.#managedUpdate(id),
      'cloud.transfer': action =>
        this.#transfer.action(
          this.#cloud,
          dirname(this.#deps.store.file),
          action,
          this.target().kind === 'local',
        ),
      'cloud.signIn': () => this.#cloudSignIn(),
      'cloud.discover': async () => {
        try {
          const current = await this.#cloud.discover()
          const next = await this.#deps.store.update(registry => syncCloud(registry, current()))
          this.#changed(next)
          return current()
        } catch (error) {
          return { ok: false, message: messageOf(error) }
        }
      },
      'cloud.reconnect': async ({ accountId, machineId }) => {
        try {
          const current = await this.#cloud.discover()
          let id = ''
          return await this.#update(
            registry => {
              const verified = current()
              if (verified.accountId !== accountId)
                throw new Refusal('This account changed. Refresh the machine list.')
              const next = syncCloud(registry, verified, machineId)
              const row = next.connections.find(entry => atMachine(entry, accountId, machineId))
              if (!row) throw new Refusal('This machine is unavailable.')
              id = row.id
              return next
            },
            () => id,
          )
        } catch (error) {
          return { ok: false, message: messageOf(error) }
        }
      },
      'cloud.signOut': async () => {
        this.#cloud.clear()
        const tokens = this.#deps.store.tokens
        await tokens.drop({ id: null, url: this.#deps.portalUrl })
        // The machine bearers came from that session: they go with it.
        await tokens.dropIds(this.#registry.connections.filter(c => c.kind === 'cloud').map(c => c.id))
        await this.#deps.forgetSession(CLOUD_PARTITION)
        this.#authorizationChanged(null)
        return this.view()
      },
    }
  }
}

function savedView(
  entry: Entry,
  signedIn: (key: TokenKey) => unknown,
  cloudSignedIn: boolean,
): SavedConnection {
  const blank = { headerNames: [], url: null, authMode: null, tokenSet: false, signedIn: false }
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
  const accountId = entry.rest['cloudAccountId']
  const machineId = entry.rest['cloudMachineId']
  const linked = typeof accountId === 'string' && typeof machineId === 'string'
  return {
    ...head,
    ...noSsh,
    ...(linked ? { cloudLink: { accountId, machineId } } : {}),
    url: entry.url,
    authMode: entry.authMode,
    tokenSet: entry.token !== null,
    headerNames: headerNames(entry.rest['headers']),
    signedIn:
      entry.kind === 'cloud' || linked ? cloudSignedIn : signedIn({ id: entry.id, url: entry.url }) !== null,
  }
}
