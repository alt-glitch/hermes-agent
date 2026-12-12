/** Only the signed-in portal's own directory may associate an agent audience with a URL.
 * A listing reads the portal alone. Opening a machine is what contacts its gateway. */
import { s, type CloudDiscovery, type CloudMachine } from '@hermes/desktop-ipc'
import type { TokenSet } from './legacy.ts'
import { exchangeForAgent, PORTAL_PROVIDER, portalFlow, stale } from './oauth.ts'
import { normalizeUrl, Refusal } from './registry.ts'
import { SignInAgain, type TokenKey, type TokenStore } from './tokens.ts'

export type Listing = Extract<CloudDiscovery, { ok: true }>

const text = (value: unknown) => (typeof value === 'string' ? value.trim() : '')
const loopback = new Set(['127.0.0.1', '[::1]', 'localhost'])

function dashboard(raw: unknown): string | null {
  try {
    const url = new URL(text(raw))
    if (url.protocol !== 'https:' && !(url.protocol === 'http:' && loopback.has(url.hostname))) return null
    return normalizeUrl(url.href)
  } catch {
    return null
  }
}

/** The portal has already authenticated this session. JWT claims supply display identifiers
 * when the response omits them. Never infer a dashboard URL or a permission from a claim. */
export function parseListing(body: unknown, bearer: string): Listing {
  if (!s.isRecord(body) || !Array.isArray(body['agents']))
    throw new Refusal('Hermes Cloud did not return a machine list.')
  const decoded = s.parseJsonText(
    s.record(s.unknown),
    Buffer.from(bearer.split('.')[1] ?? '', 'base64url').toString('utf8'),
  )
  const org = s.isRecord(body['org']) ? body['org'] : {}
  const orgId = text(org['id']) || (decoded.ok && text(decoded.value['org_id'])) || ''
  const user = (decoded.ok && text(decoded.value['sub'])) || text(body['userId'])
  const machines: CloudMachine[] = []
  const ids = new Set<string>()
  const urls = new Set<string>()
  for (const row of body['agents']) {
    const id = s.isRecord(row) && text(row['id'])
    if (!id) throw new Refusal('Hermes Cloud returned an incomplete machine list.')
    const url = dashboard(row['dashboardUrl'])
    if (ids.has(id) || (url && urls.has(url))) throw new Refusal('Hermes Cloud returned duplicate machines.')
    ids.add(id)
    if (url) urls.add(url)
    machines.push({
      id,
      name: text(row['name']) || id,
      url,
      status: text(row['status']).toUpperCase() || 'UNKNOWN',
      sleeping: row['isSleeping'] === true,
    })
  }
  return { ok: true, accountId: (user || 'portal') + ':' + orgId, team: text(org['name']) || orgId, machines }
}

export function confirmMachine(
  list: Listing,
  rawUrl: string,
  agentId: string | null,
  accountId?: string | null,
): CloudMachine {
  const url = normalizeUrl(rawUrl)
  const machine = list.machines.find(m => m.url === url && (!agentId || m.id === agentId))
  if (!machine || (accountId && accountId !== list.accountId))
    throw new Refusal(
      'This machine is not listed at that address for the signed-in team. Refresh Hermes Cloud in Settings.',
    )
  return machine
}

export class CloudStopped extends Error {}

export function requireRunning(machine: CloudMachine): void {
  // Sleeping machines are still RUNNING. A warm-up request cannot start a stopped instance.
  if (['STOPPING', 'STOPPED', 'ERROR', 'FAILED'].includes(machine.status))
    throw new CloudStopped(
      machine.name +
        ' is ' +
        machine.status.toLowerCase() +
        '. Check its status in Hermes Cloud before connecting.',
    )
}

interface Directory {
  readonly token: string
  readonly fetched: number
  readonly listing: Listing
}

export class CloudAccess {
  readonly #key: TokenKey
  readonly #tokens: TokenStore
  #session = new AbortController()
  #directory: Directory | null = null
  #listing: Promise<Directory> | null = null
  // A machine pass cannot be refreshed. Keep it in the signed-in session only.
  readonly #passes = new Map<string, Promise<TokenSet>>()

  constructor(url: string, tokens: TokenStore) {
    this.#key = { id: null, url: url.replace(/\/+$/, '') }
    this.#tokens = tokens
  }

  get signal(): AbortSignal {
    return this.#session.signal
  }

  clear(): void {
    this.#session.abort()
    this.#session = new AbortController()
    this.#listing = null
    this.#directory = null
    this.#passes.clear()
  }

  signedIn(): boolean {
    return this.#tokens.get(this.#key)?.provider === PORTAL_PROVIDER
  }

  #check(token: string): void {
    if (this.#tokens.get(this.#key)?.accessToken !== token)
      throw new SignInAgain('The Hermes Cloud account changed. Sign in again.')
  }

  async #portal(rejected?: string): Promise<string> {
    if (!this.signedIn()) throw new SignInAgain('Sign in to Hermes Cloud to use this machine.')
    const set = await this.#tokens.fresh(
      this.#key,
      value => stale(value) || value.accessToken === rejected,
      value => portalFlow(this.#key.url).rotate(value),
    )
    return set.accessToken
  }

  async #directoryFor(force: boolean): Promise<Directory> {
    const token = await this.#portal()
    if (this.#listing) return this.#listing
    const cached = this.#directory
    if (!force && cached?.token === token && Date.now() - cached.fetched < 60_000) return cached
    const request = this.#fetch(token)
    this.#listing = request
    try {
      return await request
    } finally {
      if (request === this.#listing) this.#listing = null
    }
  }

  async #fetch(initial: string): Promise<Directory> {
    let token = initial
    const session = this.signal
    const get = async () =>
      fetch(this.#key.url + '/api/agents', {
        headers: { Authorization: 'Bearer ' + token, accept: 'application/json' },
        redirect: 'error',
        signal: AbortSignal.any([session, AbortSignal.timeout(15_000)]),
      })
    let response = await get()
    if (response.status === 401) {
      await response.body?.cancel()
      token = await this.#portal(token)
      response = await get()
    }
    if (!response.ok) {
      await response.body?.cancel()
      if (response.status === 401) throw new SignInAgain('Sign in to Hermes Cloud again.')
      throw new Refusal('Hermes Cloud could not list machines (HTTP ' + response.status + ').')
    }
    const listing = parseListing(await response.json(), token)
    this.#check(token)
    if (this.#directory?.token !== token) this.#passes.clear()
    this.#directory = { token, listing, fetched: Date.now() }
    return this.#directory
  }

  /** The account can change while the caller waits for the registry lock. */
  async discover(): Promise<() => Listing> {
    const current = await this.#directoryFor(true)
    return () => {
      this.#check(current.token)
      if (this.#directory !== current) throw new Refusal('The machine list changed. Refresh and try again.')
      return current.listing
    }
  }

  async bearer(url: string, id: string | null, accountId?: string | null): Promise<string> {
    const { token, listing } = await this.#directoryFor(false)
    const machine = confirmMachine(listing, url, id, accountId)
    requireRunning(machine)
    const key = JSON.stringify([machine.id, machine.url])
    let pending = this.#passes.get(key)
    if (pending) {
      const before = await pending
      this.#check(token)
      if (!stale(before)) return before.accessToken
      if (this.#passes.get(key) === pending) this.#passes.delete(key)
      pending = this.#passes.get(key)
    }
    if (!pending) {
      this.#check(token)
      pending = exchangeForAgent(this.#key.url, token, machine.id)
      this.#passes.set(key, pending)
    }
    try {
      const set = await pending
      this.#check(token)
      return set.accessToken
    } catch (error) {
      if (this.#passes.get(key) === pending) this.#passes.delete(key)
      throw error
    }
  }
}
