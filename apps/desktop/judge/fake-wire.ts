/**
 * The backend as the judge's scenarios describe it, speaking the real wire (JSON-RPC over a
 * `Transport`), so the app under judgement runs its real client code against it. One `FakeBackend`
 * holds the user's data; `transportFor(profile)` is one profile's server, as one Hermes server
 * serves one profile. Scenario pushes (`Push`, neutral vocabulary) become the wire's events.
 *
 * Only the judge builds this; the app never imports it.
 */

import type {
  ConversationHit,
  Event,
  Message,
  MessageId,
  ModelCatalog,
  Part,
  Prompt,
  RequestId,
  Session,
  SessionId,
  ToolCallId,
  TurnId,
  Transport,
  Usage,
} from '@hermes/wire'

import type {
  Push,
  Scenario,
  Seed,
  Session as SeedSession,
} from '../../../scripts/contracts/desktop/scenario'

import configSchema from './config-schema.json' with { type: 'json' }
import mainOauth from './main-oauth.json' with { type: 'json' }
import { recorded } from './backdrop'
import slashRegistry from '../../../src/hermes/slash/commands.json' with { type: 'json' }

const EPOCH = 'judge-epoch'
const ignore = (): void => undefined
const SERVER_STREAM = ''

const seconds = (iso: string): number => Date.parse(iso) / 1000

/** The commands a client draws itself (`hermes.rpc.handlers._slash.CLIENT`). */
const CLIENT_COMMANDS = new Set(['quit', 'new', 'clear', 'redraw', 'skin'])

/**
 * `commands.list` as the server answers it (`_slash.listed`): the registry's terminal commands in
 * order, minus the ones the terminal UI hides, each with its own aliases.
 */
const slashListing = (skills: readonly { readonly name: string; readonly description?: string }[]) => {
  const hidden = new Set<string>(slashRegistry.terminal_ui_hidden)
  const listed = slashRegistry.commands.flatMap(row => {
    const surfaces = 'surfaces' in row ? row.surfaces : 'all'
    if (surfaces === 'gateway' || hidden.has(row.name)) return []
    return [
      {
        name: row.name,
        description: row.description,
        aliases: ('aliases' in row ? row.aliases : []).filter(alias => !hidden.has(alias)),
        args: 'args' in row ? row.args : '',
        category: row.category,
        runs: CLIENT_COMMANDS.has(row.name) ? 'client' : 'server',
        shared: surfaces === 'all',
      },
    ]
  })
  const known = new Set(listed.flatMap(command => [command.name, ...command.aliases]))
  const skillRows = skills
    .filter(skill => !known.has(skill.name))
    .map(skill => ({
      name: skill.name,
      description: skill.description ?? '',
      aliases: [],
      args: '',
      category: 'Skills',
      runs: 'server',
      shared: true,
    }))
  return { commands: [...listed, ...skillRows] }
}

/** `files.complete` over the seed's files: entries of the one folder the prefix names. */
const completePath = (files: readonly string[], base: string, prefix: string): string[] => {
  const cut = prefix.lastIndexOf('/')
  const shown = prefix.slice(0, cut + 1)
  const partial = prefix.slice(cut + 1)
  const folder = `${base.replace(/\/$/, '')}/${shown}`
  const entries = new Set<string>()
  for (const file of files) {
    if (!file.startsWith(folder)) continue
    const rest = file.slice(folder.length)
    const slash = rest.indexOf('/')
    entries.add(slash < 0 ? rest : rest.slice(0, slash + 1))
  }
  const fold = partial === partial.toLowerCase()
  return [...entries]
    .filter(
      name =>
        (fold ? name.toLowerCase() : name).startsWith(partial) &&
        (partial.startsWith('.') || !name.startsWith('.')),
    )
    .toSorted((a, b) => a.toLowerCase().localeCompare(b.toLowerCase()))
    .map(name => shown + name)
}

const noUsage: Usage = {
  input_tokens: 0,
  output_tokens: 0,
  cache_read_tokens: 0,
  cache_write_tokens: 0,
  reasoning_tokens: 0,
  api_calls: 0,
  cost_usd: null,
  context_tokens: 0,
  model_seconds: 0,
}

type Json = null | boolean | number | string | readonly Json[] | { readonly [key: string]: Json }

interface RpcRequest {
  readonly id: number
  readonly method: string
  readonly params: Record<string, Json>
}

class RpcFailure extends Error {
  constructor(
    readonly kind: string,
    message: string,
  ) {
    super(message)
  }
}

/** A seed message as stored rows: an assistant reply, then one `tool` row per tool result. */
const storedRows = (session: SeedSession, index: number): Message[] => {
  const source = session.messages[index]
  if (source === undefined) return []
  const id = `${session.id}:m${index}` as MessageId
  const created_at = seconds(source.at)
  if (source.role === 'user') {
    const parts: Part[] = source.parts.flatMap((part): Part[] =>
      part.kind === 'text' ? [{ kind: 'text', text: part.text }] : [],
    )
    return [{ id, role: 'user', parts, created_at, display_kind: null, widget: null }]
  }
  const parts: Part[] = []
  const results: Message[] = []
  for (const part of source.parts) {
    if (part.kind === 'text' || part.kind === 'reasoning') parts.push({ kind: part.kind, text: part.text })
    if (part.kind !== 'tool') continue
    const call = part.id as ToolCallId
    parts.push({ kind: 'tool_call', call, name: part.name, arguments: JSON.stringify(part.args) })
    if (part.result === undefined) continue
    results.push({
      id: `${id}:${part.id}` as MessageId,
      role: 'tool',
      parts: [
        {
          kind: 'tool_result',
          edits: [],
          call,
          name: part.name,
          content: part.result,
          is_error: part.status === 'error',
          end: part.status === 'error' ? 'failed' : 'succeeded',
          ending: null,
        },
      ],
      created_at,
      display_kind: null,
      widget: null,
    })
  }
  return [{ id, role: 'assistant', parts, created_at, display_kind: null, widget: null }, ...results]
}

/** One provider of main's recorded `/api/providers/oauth` in the `providers.accounts` shape. */
const oauthAccount = (provider: (typeof mainOauth.providers)[number]) => {
  const status: { logged_in?: boolean; free_tier?: boolean } = provider.status
  return {
    id: provider.id,
    name: provider.name,
    flow: provider.flow,
    logged_in: status.logged_in === true,
    free_tier: status.free_tier === true,
    disconnectable: provider.disconnectable,
    disconnect_command: provider.disconnect_command,
    disconnect_hint: provider.disconnect_hint,
    cli_command: provider.cli_command,
    docs_url: provider.docs_url,
  }
}

const preview = (session: SeedSession): string => {
  const first = session.messages.find(message => message.role === 'user')
  const text = first?.parts.find(part => part.kind === 'text')
  return text?.kind === 'text' ? text.text.slice(0, 120) : ''
}

/** What the scenario's server stored beyond its seed, as the pages share it. */
interface SharedWire {
  readonly created: readonly SeedSession[]
  readonly added: readonly (readonly [string, Message[]])[]
  readonly pending: readonly (readonly [string, { request: RequestId; text: string; at: number }])[]
  readonly newIds: readonly string[]
  /** The session last sent to: where a push without a session goes. */
  readonly last: string | null
  readonly aliases: readonly (readonly [string, string])[]
}

/** One live turn the scenario drives with pushes. */
interface LiveTurn {
  readonly request: RequestId
  readonly session: SessionId
  readonly id: TurnId
  /** Assistant message ids per reply segment. */
  readonly segments: Map<number, MessageId>
  readonly reasoningOffsets: Map<MessageId, number>
  /** What each assistant message holds so far, committed when the turn completes. */
  readonly bodies: Map<MessageId, { text: string; reasoning: string; calls: Part[] }>
  current: MessageId | null
  /** The newest tool call that has not finished: what an approval is about. */
  running: ToolCallId | null
  /** Questions the turn asked that are still open: the server withdraws them when the turn ends. */
  readonly prompts: Set<Prompt['id']>
}

export class FakeBackend {
  private readonly sessions = new Map<string, SeedSession>()
  private readonly listeners = new Map<string, Set<(text: string) => void>>()
  private readonly seqs = new Map<string, number>()
  private readonly follows = new Map<string, Set<string>>()
  private readonly turns = new Map<string, LiveTurn>()
  private readonly pendingRequests = new Map<string, { request: RequestId; text: string; at: number }>()
  private readonly newIds: string[]
  private lastSession: string | null = null
  /** Messages the server stored after the seed (prompts at turn start, replies at turn end). */
  private readonly added = new Map<string, Message[]>()
  /** main's id for a chat the rewrite's client created (the seed's `newSessionIds`) -> its real id. */
  private readonly aliases = new Map<string, string>()
  /** Where this server's state lives across the scenario's pages and reloads; null: nowhere. */
  private wireKey: string | null = null

  constructor(
    private readonly seed: Seed,
    private readonly clock: () => number,
  ) {
    for (const session of seed.sessions) this.sessions.set(session.id, session)
    this.newIds = [...(seed.newSessionIds ?? [])]
  }

  static fromScenario(scenario: Scenario, clock: () => number): FakeBackend {
    // The language a scenario runs in is the agent's saved `display.language`, as main's judge
    // backend serves it (scripts/contracts/desktop/main/backend.ts).
    const locale = scenario.settings.locale
    const seed =
      locale === 'en'
        ? scenario.seed
        : { ...scenario.seed, config: { 'display.language': locale, ...scenario.seed.config } }
    const backend = new FakeBackend(seed, clock)
    backend.configKey = `hermes-judge-config:${scenario.name}`
    backend.wireKey = `hermes-judge-wire:${scenario.name}`
    backend.restore()
    return backend
  }

  /**
   * One server for the whole scenario: every page of it (the main window, the HUD, a pop-out)
   * runs its own copy of this backend, so what one copy stores (a new chat, its prompts and
   * replies, a prompt waiting to start) is written to the scenario's shared browser storage and
   * read by a copy that starts later, as windows of the app share one Hermes server.
   */
  private restore(): void {
    if (this.wireKey === null || typeof localStorage === 'undefined') return
    const raw = localStorage.getItem(this.wireKey)
    if (raw === null) return
    const saved = JSON.parse(raw) as SharedWire
    for (const session of saved.created) this.sessions.set(session.id, session)
    for (const [id, messages] of saved.added) {
      const known = this.added.get(id) ?? []
      const ids = new Set(known.map(message => message.id))
      this.added.set(id, [...known, ...messages.filter(message => !ids.has(message.id))])
    }
    for (const [id, pending] of saved.pending) this.pendingRequests.set(id, pending)
    this.newIds.splice(0, this.newIds.length, ...saved.newIds)
    this.lastSession = saved.last ?? this.lastSession
    for (const [alias, id] of saved.aliases) this.aliases.set(alias, id)
  }

  /** The chat a session id names: itself, or the chat main's id for a new chat stands for. */
  resolve(session: string): string {
    return this.aliases.get(session) ?? session
  }

  private persist(): void {
    if (this.wireKey === null || typeof localStorage === 'undefined') return
    const seeded = new Set(this.seed.sessions.map(session => session.id))
    const shared: SharedWire = {
      created: [...this.sessions.values()].filter(session => !seeded.has(session.id)),
      added: [...this.added],
      pending: [...this.pendingRequests],
      newIds: this.newIds,
      last: this.lastSession,
      aliases: [...this.aliases],
    }
    localStorage.setItem(this.wireKey, JSON.stringify(shared))
  }

  /** Store a message once (another page may have stored the same one already). */
  private store(session: string, message: Message): void {
    const list = this.added.get(session) ?? []
    if (list.some(stored => stored.id === message.id)) return
    this.added.set(session, [...list, message])
    this.persist()
  }

  private rowsOf(session: SeedSession): Message[] {
    return [
      ...session.messages.flatMap((_, i) => storedRows(session, i)),
      ...(this.added.get(session.id) ?? []),
    ]
  }

  /**
   * Config writes survive a page reload, as config.yaml survives the app restarting: they are
   * kept in the page's session storage under the scenario's name.
   */
  private configKey: string | null = null

  private configWrites(): Record<string, Json> {
    if (this.configKey === null || typeof sessionStorage === 'undefined') return {}
    const raw = sessionStorage.getItem(this.configKey)
    return raw === null ? {} : (JSON.parse(raw) as Record<string, Json>)
  }

  /** Every config key at its value: the schema's default, the seed's, then what was written. */
  private configFlat(): Map<string, Json> {
    const flat = new Map<string, Json>()
    for (const field of configSchema.fields) flat.set(field.key, field.default)
    for (const [key, value] of Object.entries(this.seed.config)) flat.set(key, value as Json)
    for (const [key, value] of Object.entries(this.configWrites())) {
      if (value === null) flat.delete(key)
      else flat.set(key, value)
    }
    return flat
  }

  /** The keys config.yaml would set itself: the seed's and every write not yet removed. */
  private configExplicit(): string[] {
    const keys = new Set(Object.keys(this.seed.config))
    for (const [key, value] of Object.entries(this.configWrites())) {
      if (value === null) keys.delete(key)
      else keys.add(key)
    }
    return [...keys]
  }

  private configGet(keys: Json | undefined): unknown {
    const flat = this.configFlat()
    const revision = `r${Object.keys(this.configWrites()).length}`
    if (Array.isArray(keys) && keys.length > 0) {
      const asked = new Set(keys.flatMap(key => (typeof key === 'string' ? [key] : [])))
      return {
        values: Object.fromEntries([...asked].flatMap(key => (flat.has(key) ? [[key, flat.get(key)]] : []))),
        explicit: this.configExplicit().filter(key => asked.has(key)),
        auxiliary_pins: {},
        revision,
      }
    }
    const nested: Record<string, Json> = {}
    for (const [key, value] of flat) {
      const steps = key.split('.')
      let node = nested
      for (const step of steps.slice(0, -1)) {
        const next = node[step]
        if (next === null || typeof next !== 'object' || Array.isArray(next)) node[step] = {}
        node = node[step] as Record<string, Json>
      }
      node[steps.at(-1) ?? key] = value
    }
    return { values: nested, explicit: this.configExplicit(), revision, auxiliary_pins: {} }
  }

  private configSet(changes: Json | undefined): unknown {
    if (changes === null || typeof changes !== 'object' || Array.isArray(changes))
      throw new RpcFailure('invalid_params', 'changes must be an object')
    const writes = { ...this.configWrites(), ...(changes as Record<string, Json>) }
    if (this.configKey !== null && typeof sessionStorage !== 'undefined')
      sessionStorage.setItem(this.configKey, JSON.stringify(writes))
    return this.configGet(Object.keys(changes))
  }

  /** Message hits before title-only hits, scoped to the profile serving this search. */
  private search(profile: string, query: string): ConversationHit[] {
    const needle = query.trim().toLowerCase()
    if (needle === '') return []
    const messages: ConversationHit[] = []
    const titles: ConversationHit[] = []
    const sessions = [...this.sessions.values()]
      .filter(s => this.profileOf(s) === profile && !s.archived)
      .toSorted((a, b) => seconds(b.updatedAt) - seconds(a.updatedAt))
    for (const session of sessions) {
      const row = { session: this.wireSession(session), live: false }
      const hits = this.rowsOf(session).flatMap(message => {
        if (message.role !== 'user' && message.role !== 'assistant') return []
        const snippet = message.parts.flatMap(part => (part.kind === 'text' ? [part.text] : [])).join('\n')
        const start = snippet.toLowerCase().indexOf(needle)
        if (start < 0) return []
        return [
          {
            message: message.id,
            role: message.role,
            at: message.created_at,
            snippet,
            ranges: [{ start, end: start + needle.length }],
          },
        ]
      })
      const latest = hits.at(-1)
      if (latest) {
        messages.push({ ...row, match: { ...latest, kind: 'message', hits: hits.length } })
        continue
      }
      const start = session.title.toLowerCase().indexOf(needle)
      if (start >= 0)
        titles.push({
          ...row,
          match: { kind: 'title', snippet: session.title, ranges: [{ start, end: start + needle.length }] },
        })
    }
    return [...messages, ...titles]
  }

  private profileOf(session: SeedSession): string {
    return session.profile ?? this.seed.profiles[0]?.name ?? 'default'
  }

  /** One profile's server. */
  transportFor(profile: string): Transport {
    let receive: (text: string) => void = ignore
    const connection = `${profile}#${this.listeners.size}`
    return {
      send: text => {
        const request = JSON.parse(text) as RpcRequest
        queueMicrotask(() => this.answer(profile, connection, request, receive))
      },
      listen: onMessage => {
        receive = onMessage
        const set = this.listeners.get(connection) ?? new Set()
        set.add(onMessage)
        this.listeners.set(connection, set)
      },
      close: () => this.listeners.delete(connection),
    }
  }

  private answer(
    profile: string,
    connection: string,
    request: RpcRequest,
    reply: (text: string) => void,
  ): void {
    try {
      const result = this.call(profile, connection, request.method, request.params)
      reply(JSON.stringify({ jsonrpc: '2.0', id: request.id, result }))
    } catch (error) {
      const kind = error instanceof RpcFailure ? error.kind : 'internal'
      const message = error instanceof Error ? error.message : String(error)
      reply(
        JSON.stringify({ jsonrpc: '2.0', id: request.id, error: { code: -32000, message, data: { kind } } }),
      )
    }
  }

  private session(id: Json | undefined): SeedSession {
    const session = typeof id === 'string' ? this.sessions.get(id) : undefined
    if (session === undefined) throw new RpcFailure('not_found', `no session ${JSON.stringify(id)}`)
    return session
  }

  private wireSession(session: SeedSession): Session {
    return {
      id: session.id as SessionId,
      title: session.title === '' ? null : session.title,
      source: 'desktop',
      model: session.model ?? this.seed.currentModel.model,
      provider: this.seed.currentModel.provider,
      started_at: seconds(session.createdAt),
      last_active_at: seconds(session.updatedAt),
      message_count: session.messages.length,
      preview: preview(session),
      pinned: session.pinned ?? false,
      archived: session.archived ?? false,
      unread: false,
      project: null,
      parent: null,
      cwd: session.cwd ?? this.seed.cwd,
      usage: noUsage,
      ended: false,
      system_prompt_chars: null,
      title_source: null,
      first_branch_message: null,
      reasoning: null,
    }
  }

  private catalog(): ModelCatalog {
    return {
      current: { provider: this.seed.currentModel.provider, model: this.seed.currentModel.model },
      providers: this.seed.providers.map(provider => ({
        id: provider.id,
        name: provider.name,
        configured: true,
        auth_type: '',
        key_env: '',
        aliases: [],
        credential: null,
        models: provider.models.map(model => ({
          id: model,
          name: model,
          context_length: null,
          // main's judge catalog declares no effort levels for its models.
          reasoning_levels: [],
        })),
      })),
    }
  }

  private call(profile: string, connection: string, method: string, params: Record<string, Json>): unknown {
    switch (method) {
      case 'hello':
        return {
          protocol: params['protocol'],
          epoch: EPOCH,
          // main's recorded backend reported no version (`/api/status` version "unknown").
          server_version: 'unknown',
          profile,
          home: `/home/user/.hermes/profiles/${profile}`,
          pid: 4242,
        }
      case 'ping':
        return { ok: true }
      case 'groups.list':
        return { groups: [] }
      case 'profiles.list':
        return {
          // The default profile lives at the home's root, the others under `profiles/`; every
          // profile runs the seed's model, as main's judge backend serves them.
          profiles: this.seed.profiles.map((p, i) => ({
            name: p.name,
            path: i === 0 ? '/home/user/.hermes' : `/home/user/.hermes/profiles/${p.name}`,
            active: i === 0,
            model: this.seed.currentModel.model,
            display_name: p.displayName ?? null,
            color: null,
            shape: null,
            avatar_revision: null,
            screen_auto_open: false,
            section: null,
            pinned: false,
            groups: [],
            revision: 0,
            description: p.description ?? null,
          })),
          serving: profile,
        }
      case 'skills.list':
        return {
          skills: (this.seed.skills ?? []).map(skill =>
            Object.assign(
              {
                category: '',
                description: '',
                enabled: true,
                source: 'user',
                available: true,
                usage: 0,
                locked: false,
                essential: false,
                command: null,
              },
              skill,
            ),
          ),
        }
      case 'inbox.list':
        return { items: [], unread_count: 0 }
      case 'inbox.read':
        return { session: params['session'], unread: params['read'] === false }
      case 'cron.blueprints':
        return { blueprints: [] }
      // main's golden: the receiver off, no subscriptions.
      case 'webhooks.list':
        return { enabled: false, base_url: 'http://localhost:8644', subscriptions: [] }
      case 'cron.targets':
        return { targets: [] }
      case 'cron.history':
        return { runs: [] }
      case 'cron.list':
        return {
          live: [],
          options: [],
          jobs: (this.seed.cronJobs ?? []).map(job => ({
            id: job.id,
            name: job.name,
            schedule: job.schedule,
            prompt: job.prompt,
            enabled: job.enabled,
            next_run_at: job.nextRunAt === undefined ? null : seconds(job.nextRunAt),
            last_run_at: job.lastRunAt === undefined ? null : seconds(job.lastRunAt),
            last_status: null,
            deliver: 'local',
          })),
        }
      case 'kanban.boards':
        return {
          current: 'default',
          boards: [{ slug: 'default', name: 'Default', directory: null, project: null }],
        }
      case 'kanban.board':
        return {
          board: 'default',
          columns: ['triage', 'todo', 'scheduled', 'ready', 'running', 'blocked', 'review', 'done'],
          tasks: [],
        }
      case 'sessions.list': {
        // main's stand-in ignores `archived` and answers the archive with the visible chats,
        // newest first (scripts/contracts/desktop/main/backend.ts `visibleSessions`).
        const archive = params['archived'] === true
        // One server lists any profile's chats when the call names it (ListSessions.profile).
        const owner = typeof params['profile'] === 'string' ? params['profile'] : profile
        const rows = [...this.sessions.values()]
          .filter(s => this.profileOf(s) === owner && !(s.archived ?? false))
          .toSorted(
            (a, b) =>
              (archive ? 0 : Number(b.pinned ?? false) - Number(a.pinned ?? false)) ||
              seconds(b.updatedAt) - seconds(a.updatedAt) ||
              a.id.localeCompare(b.id),
          )
        return { sessions: rows.map(s => this.wireSession(s)), next: null }
      }
      case 'sessions.query': {
        const hits = this.search(profile, typeof params['text'] === 'string' ? params['text'] : '')
        const start = Number(params['after'] ?? 0)
        const end = start + Number(params['limit'] ?? 50)
        return {
          rows: hits.slice(start, end),
          next: hits.length > end ? String(end) : null,
          used: 'substring',
          took_ms: 0,
        }
      }
      case 'sessions.get':
        return this.wireSession(this.session(params['session']))
      case 'sessions.messages': {
        // Pages as the real backend does: the newest `limit` messages strictly older than `before`.
        const rows = this.rowsOf(this.session(params['session']))
        const before =
          typeof params['before'] === 'string' ? rows.findIndex(row => row.id === params['before']) : -1
        const end = before >= 0 ? before : rows.length
        const limit = typeof params['limit'] === 'number' && params['limit'] > 0 ? params['limit'] : 200
        const start = Math.max(0, end - limit)
        return { messages: rows.slice(start, end), more: start > 0 }
      }
      case 'session.info': {
        const id = typeof params['session'] === 'string' ? params['session'] : ''
        const session = this.sessions.get(id)
        return {
          session: id,
          model: session?.model ?? this.seed.currentModel.model,
          provider: this.seed.currentModel.provider,
          tools: [],
          context_window: 200000,
          reasoning: null,
          reasoning_levels: [],
          cwd: session?.cwd ?? this.seed.cwd,
        }
      }
      case 'setup.runtime_check': {
        const { current, providers } = this.catalog()
        const ready = providers.some(row => row.configured && row.id === current?.provider)
        return { choice: ready ? current : null }
      }
      case 'models.list':
        return this.catalog()
      case 'config.get':
        return this.configGet(params['keys'])
      case 'config.set':
        return this.configSet(params['changes'])
      case 'gateway.status':
        return { running: false, pid: null, platforms: [] }
      case 'commands.list':
        return slashListing(this.seed.skills ?? [])
      case 'files.complete': {
        const prefix = typeof params['prefix'] === 'string' ? params['prefix'] : ''
        const cwd = typeof params['cwd'] === 'string' ? params['cwd'] : this.seed.cwd
        return { items: completePath(Object.keys(this.seed.files ?? {}), cwd, prefix) }
      }
      case 'vault.list':
        return { items: [] }
      // The scenarios' chats run no background process (main's stand-in lists none either).
      case 'processes.list':
        return { processes: [] }
      case 'curator.status':
        return { enabled: true, paused: false, last_run_at: null, summary: null }
      case 'memory.get':
        return { memory: '', user: '' }
      case 'secrets.list':
        return { secrets: [] }
      case 'secrets.set':
        return { name: params['name'], present: params['value'] !== null, hint: '' }
      case 'config.schema':
        return {
          fields: configSchema.fields.map(field => Object.assign({ secret: false, description: '' }, field)),
        }
      case 'session.follow':
        return this.follow(connection, params['session'])
      case 'session.unfollow': {
        const key = typeof params['session'] === 'string' ? params['session'] : SERVER_STREAM
        this.follows.get(connection)?.delete(key)
        return { ok: true }
      }
      case 'turn.send':
        return this.send(params)
      case 'turn.respond': {
        const session = typeof params['session'] === 'string' ? params['session'] : null
        const prompt = params['prompt'] as Prompt['id']
        this.settled(prompt)
        if (session !== null)
          this.emit(session, { kind: 'prompt.closed', prompt, outcome: 'answered', reason: null })
        return { accepted: true }
      }
      case 'turn.interrupt':
        return { turn: null }
      case 'providers.accounts':
        return { accounts: mainOauth.providers.map(oauthAccount) }
      case 'endpoints.list':
        return { revision: 'fixture', endpoints: [] }
      case 'usage.summary':
        // main's stand-in answers `/api/analytics/usage` with every chat whatever the profile.
        return {
          sessions: this.sessions.size,
          api_calls: 0,
          input_tokens: 0,
          output_tokens: 0,
          daily: [],
          models: [],
          skills: [],
          tools: [],
        }
      case 'logs.read':
        // main's recorded `/api/logs`: the agent log, empty.
        return { lines: [] }
      case 'gateway.restart':
        return { ok: true }
      case 'cron.profile':
        return this.call(profile, connection, 'cron.list', {})
      default: {
        const answer = recorded(method, params)
        if (answer === undefined)
          throw new RpcFailure('unsupported', `the judge's backend does not answer ${method}`)
        return answer
      }
    }
  }

  private follow(connection: string, session: Json | undefined): unknown {
    const key = typeof session === 'string' ? session : SERVER_STREAM
    const set = this.follows.get(connection) ?? new Set()
    set.add(key)
    this.follows.set(connection, set)
    const seq = this.seqs.get(key) ?? 0
    const stored = this.sessions.get(key)
    const rows = stored === undefined ? [] : this.rowsOf(stored)
    const last = rows.at(-1)?.id ?? null
    const state =
      key === SERVER_STREAM
        ? null
        : { session: key, turn: null, queue: [], held: false, prompts: [], last_message: last }
    const frame = {
      session: key === SERVER_STREAM ? null : key,
      epoch: EPOCH,
      seq,
      event: { kind: 'reset', state },
    }
    queueMicrotask(() => {
      for (const listener of this.listeners.get(connection) ?? [])
        listener(JSON.stringify({ jsonrpc: '2.0', method: 'event', params: frame }))
    })
    return { epoch: EPOCH, head: seq }
  }

  private send(params: Record<string, Json>): unknown {
    const request = params['request'] as RequestId
    const text = typeof params['text'] === 'string' ? params['text'] : ''
    let id = typeof params['session'] === 'string' ? params['session'] : ''
    if (!this.sessions.has(id)) {
      // The rewrite's client mints a new chat's id; main's backend minted it (the seed's ids).
      // The seed's id stays an alias of the chat, for a page the judge opens on main's id.
      const seedId = this.newIds.shift() ?? null
      const minted = id !== '' ? id : (seedId ?? id)
      if (seedId !== null && seedId !== minted) this.aliases.set(seedId, minted)
      const now = new Date(this.clock()).toISOString()
      this.sessions.set(minted, { id: minted, title: '', createdAt: now, updatedAt: now, messages: [] })
      id = minted
      this.emit(null, { kind: 'sessions.changed', session: id as SessionId, change: 'created' })
    }
    this.lastSession = id
    this.pendingRequests.set(id, { request, text, at: this.clock() / 1000 })
    this.persist()
    return { request, status: 'started', turn: null, duplicate: false }
  }

  /** The session a push without one goes to: the one last sent to, else the newest. */
  currentSession(): string | null {
    return (
      this.lastSession ??
      [...this.sessions.values()].toSorted((a, b) => seconds(b.updatedAt) - seconds(a.updatedAt))[0]?.id ??
      null
    )
  }

  private emit(session: string | null, event: Event): void {
    const key = session ?? SERVER_STREAM
    const seq = (this.seqs.get(key) ?? 0) + 1
    this.seqs.set(key, seq)
    const frame = JSON.stringify({
      jsonrpc: '2.0',
      method: 'event',
      params: { session, epoch: EPOCH, seq, event },
    })
    for (const [connection, keys] of this.follows) {
      if (!keys.has(key)) continue
      for (const listener of this.listeners.get(connection) ?? []) listener(frame)
    }
  }

  private turnFor(session: string, turn: string): LiveTurn {
    const key = `${session}/${turn}`
    let live = this.turns.get(key)
    if (live === undefined) {
      live = {
        session: session as SessionId,
        id: turn as TurnId,
        request: this.pendingRequests.get(session)?.request ?? (`${turn}:request` as RequestId),
        segments: new Map(),
        reasoningOffsets: new Map(),
        bodies: new Map(),
        current: null,
        running: null,
        prompts: new Set(),
      }
      this.turns.set(key, live)
    }
    return live
  }

  private body(live: LiveTurn, message: MessageId): { text: string; reasoning: string; calls: Part[] } {
    let body = live.bodies.get(message)
    if (body === undefined) {
      body = { text: '', reasoning: '', calls: [] }
      live.bodies.set(message, body)
    }
    return body
  }

  /** A question was answered: no turn withdraws it when it ends. */
  private settled(prompt: Prompt['id']): void {
    for (const live of this.turns.values()) live.prompts.delete(prompt)
  }

  private segment(live: LiveTurn, index: number): MessageId {
    let id = live.segments.get(index)
    if (id === undefined) {
      id = `${live.id}:a${index}` as MessageId
      live.segments.set(index, id)
      this.emit(live.session, { kind: 'message.started', turn: live.id, message: id })
    }
    live.current = id
    return id
  }

  /** Deliver one scenario push as the wire's events. */
  push(push: Push): void {
    // Another page may have stored or sent since: read the scenario's server state first.
    this.restore()
    if (push.type === 'sessions.changed') {
      for (const id of this.sessions.keys())
        this.emit(null, { kind: 'sessions.changed', session: id as SessionId, change: 'updated' })
      return
    }
    const session = push.session ?? this.currentSession()
    if (session === null) return
    const live = 'turn' in push ? this.turnFor(session, push.turn) : null
    switch (push.type) {
      case 'turn.started': {
        const pending = this.pendingRequests.get(session)
        const request = this.turnFor(session, push.turn).request
        const message: Message = {
          id: request as string as MessageId,
          role: 'user',
          parts: [{ kind: 'text', text: pending?.text ?? '' }],
          // A server stores the prompt when it admits the send.
          created_at: pending?.at ?? this.clock() / 1000,
          display_kind: null,
          widget: null,
        }
        this.store(session, message)
        this.emit(session, { kind: 'turn.started', turn: push.turn as TurnId, request, message })
        return
      }
      case 'text.delta': {
        if (live === null) return
        let message = this.segment(live, push.segment)
        if (push.offset === 0 && (live.bodies.get(message)?.calls.length ?? 0) > 0) {
          // Text after a tool call comes from the next model call: a new assistant message.
          message = `${live.id}:a${push.segment}:after` as MessageId
          live.segments.set(push.segment, message)
          live.current = message
          this.emit(live.session, { kind: 'message.started', turn: live.id, message })
        }
        const body = this.body(live, message)
        body.text = body.text.slice(0, push.offset) + push.text
        this.emit(session, { kind: 'text.delta', message, offset: push.offset, text: push.text })
        return
      }
      case 'reasoning.delta': {
        if (live === null) return
        const message = live.current ?? this.segment(live, 0)
        const offset = live.reasoningOffsets.get(message) ?? 0
        live.reasoningOffsets.set(message, offset + push.text.length)
        this.body(live, message).reasoning += push.text
        this.emit(session, { kind: 'reasoning.delta', message, offset, text: push.text })
        return
      }
      case 'tool.started': {
        if (live === null) return
        const message = live.current ?? this.segment(live, 0)
        this.body(live, message).calls.push({
          kind: 'tool_call',
          call: push.id as ToolCallId,
          name: push.name,
          arguments: JSON.stringify(push.args),
        })
        live.running = push.id as ToolCallId
        this.emit(session, {
          kind: 'tool.started',
          turn: live.id,
          message,
          call: push.id as ToolCallId,
          name: push.name,
          arguments: JSON.stringify(push.args),
          preview: null,
          labels: [],
          started_at: this.clock() / 1000,
        })
        return
      }
      case 'tool.progress':
        this.emit(session, { kind: 'tool.progress', call: push.id as ToolCallId, text: push.message })
        return
      case 'tool.completed': {
        // `push.diff` has no field on the wire's tool result yet: main's `inline_diff` is not carried.
        if (live !== null && live.running === push.id) live.running = null
        const result = `${push.turn}:${push.id}:result` as MessageId
        const message: Message = {
          id: result,
          role: 'tool',
          parts: [
            {
              kind: 'tool_result',
              edits: [],
              call: push.id as ToolCallId,
              name: push.name,
              content: push.result,
              is_error: push.status === 'error',
              end: push.status === 'error' ? 'failed' : 'succeeded',
              ending: null,
            },
          ],
          created_at: this.clock() / 1000,
          display_kind: null,
          widget: null,
        }
        this.store(session, message)
        this.emit(session, { kind: 'message.committed', message, turn: push.turn as TurnId })
        this.emit(session, {
          kind: 'tool.finished',
          call: push.id as ToolCallId,
          is_error: push.status === 'error',
          result,
          end: push.status === 'error' ? 'failed' : 'succeeded',
          duration_s: null,
          refused_by: null,
        })
        return
      }
      case 'approval.requested': {
        const prompt: Prompt = {
          kind: 'approval',
          id: push.id as Prompt['id'],
          turn: push.turn as TurnId,
          call: live?.running ?? null,
          title: push.description,
          detail: push.command,
          choices: ['once', 'session', 'always', 'deny'],
          expires_at: null,
        }
        live?.prompts.add(prompt.id)
        this.emit(session, { kind: 'prompt.opened', prompt })
        return
      }
      case 'approval.resolved':
        this.settled(push.id as Prompt['id'])
        this.emit(session, {
          kind: 'prompt.closed',
          prompt: push.id as Prompt['id'],
          outcome: 'answered',
          reason: null,
        })
        return
      case 'clarify.requested': {
        const prompt: Prompt = {
          kind: 'clarify',
          id: push.id as Prompt['id'],
          turn: push.turn as TurnId,
          call: null,
          questions: [{ id: 'q0', question: push.question, choices: push.choices, multi_select: false }],
          expires_at: null,
        }
        live?.prompts.add(prompt.id)
        this.emit(session, { kind: 'prompt.opened', prompt })
        return
      }
      case 'turn.completed':
      case 'turn.interrupted': {
        // The completed text is the reply's final words (main's `message.complete` carries it):
        // they replace what the deltas streamed of the last model call.
        const finished = this.turnFor(session, push.turn)
        if (push.text !== '') {
          const last = [...finished.bodies.values()].at(-1)
          if (last === undefined || last.calls.length > 0)
            this.body(finished, this.segment(finished, 0)).text = push.text
          else last.text = push.text
        }
        for (const [message, body] of finished.bodies) {
          const parts: Part[] = [
            ...(body.reasoning === '' ? [] : [{ kind: 'reasoning' as const, text: body.reasoning }]),
            ...(body.text === '' ? [] : [{ kind: 'text' as const, text: body.text }]),
            ...body.calls,
          ]
          const stored: Message = {
            id: message,
            role: 'assistant',
            parts,
            created_at: this.clock() / 1000,
            display_kind: null,
            widget: null,
          }
          this.store(session, stored)
          this.emit(session, { kind: 'message.committed', message: stored, turn: push.turn as TurnId })
        }
        for (const prompt of finished.prompts)
          this.emit(session, { kind: 'prompt.closed', prompt, outcome: 'withdrawn', reason: null })
        finished.prompts.clear()
        this.emit(session, {
          kind: 'turn.finished',
          request: finished.request,
          turn: push.turn as TurnId,
          outcome: push.type === 'turn.completed' ? 'answered' : 'interrupted',
          error: null,
          usage: noUsage,
          failure: null,
          stopped_by: push.type === 'turn.completed' ? 'nobody' : 'user',
        })
        return
      }
      case 'session.title': {
        const stored = this.sessions.get(session)
        if (stored === undefined) return
        const next = { ...stored, title: push.title }
        this.sessions.set(session, next)
        this.persist()
        this.emit(session, { kind: 'session.updated', session: this.wireSession(next) })
        this.emit(null, { kind: 'sessions.changed', session: session as SessionId, change: 'updated' })
        return
      }
    }
  }
}
