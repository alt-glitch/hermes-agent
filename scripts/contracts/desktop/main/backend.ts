// The `main` adapter: answers main's renderer from a scenario, in main's wire.
//
// Three doors, all served by ../server.ts:
// - REST, as `window.hermesDesktop.api(request)` hands it over (`rest`);
// - JSON-RPC 2.0 over the gateway WebSocket (`rpc`), legacy session wire (see README);
// - backend pushes, the scenario's neutral `Push` translated into main's events and server requests
//   (`framesFor`).
//
// Answers come from the scenario first. What a scenario has no word for (product catalogs: config
// schema and defaults, the toolset catalog, slash commands, languages, provider catalog) comes from
// `backdrop.json`, recorded from main's own backend on an empty home by `record.py`. Anything
// else is unanswered: REST answers 404, RPC answers -32601 (what an older backend answers), and
// both are logged so the gaps are visible.

import { CLOCK_START, type Message, type Part, type Push, type Scenario, type Session } from '../scenario'

export interface Backdrop {
  ready?: unknown
  rest: Record<string, { status: number; body: unknown }>
  rpc: Record<string, { result?: unknown; error?: { code: number; message: string } }>
}

export interface RestRequest {
  method: string
  path: string
  body: unknown
  profile: null | string
}

export type Frame = Record<string, unknown>

type Json = Record<string, unknown>

const epoch = (iso: string) => Date.parse(iso) / 1000

/** JSON with sorted keys: the key a parameter-specific backdrop answer is stored under. */
function stableJson(value: unknown): string {
  if (Array.isArray(value)) {
    return `[${value.map(stableJson).join(', ')}]`
  }

  if (value && typeof value === 'object') {
    return `{${Object.keys(value)
      .sort()
      .map(key => `${JSON.stringify(key)}: ${stableJson((value as Json)[key])}`)
      .join(', ')}}`
  }

  return JSON.stringify(value)
}

/** Dotted keys to a nested object: `{ 'a.b': 1 }` to `{ a: { b: 1 } }`. */
function nest(flat: Record<string, unknown>): Json {
  const out: Json = {}

  for (const [key, value] of Object.entries(flat)) {
    const parts = key.split('.')
    let node = out

    for (const part of parts.slice(0, -1)) {
      node[part] = node[part] && typeof node[part] === 'object' ? node[part] : {}
      node = node[part] as Json
    }

    node[parts[parts.length - 1]] = value
  }

  return out
}

function merge(base: unknown, over: unknown): unknown {
  if (!over || typeof over !== 'object' || Array.isArray(over) || !base || typeof base !== 'object' || Array.isArray(base)) {
    return over === undefined ? base : over
  }

  const out: Json = { ...(base as Json) }

  for (const [key, value] of Object.entries(over as Json)) {
    out[key] = merge(out[key], value)
  }

  return out
}

function readDotted(object: unknown, key: string): unknown {
  let node = object

  for (const part of key.split('.')) {
    if (!node || typeof node !== 'object') {
      return undefined
    }

    node = (node as Json)[part]
  }

  return node
}

export class MainBackend {
  readonly unanswered = new Map<string, number>()
  readonly answered = new Map<string, number>()

  /** The full config (product defaults under the user's values) and the user's values alone. */
  private config: Json
  private userConfig: Json
  private sessions: Session[]
  private readonly runtimeIds = new Map<string, string>()
  private readonly storedIds = new Map<string, string>()
  private readonly newIds: string[]
  private currentSession: null | string = null
  private requestCounter = 0
  private readonly pendingServerRequests = new Map<string, string>()

  constructor(
    private readonly scenario: Scenario,
    private readonly backdrop: Backdrop,
    private readonly home = '/home/user/.hermes'
  ) {
    const defaults = backdrop.rest['/api/config/defaults']?.body ?? {}
    const seeded = nest({
      model: scenario.seed.currentModel.model,
      'model_provider': scenario.seed.currentModel.provider,
      ...(scenario.seed.reasoningEffort ? { 'agent.reasoning_effort': scenario.seed.reasoningEffort } : {}),
      ...(scenario.settings.locale !== 'en' ? { 'display.language': scenario.settings.locale } : {}),
      ...scenario.seed.config
    })
    this.userConfig = seeded
    this.config = merge(defaults, seeded) as Json
    this.sessions = structuredClone(scenario.seed.sessions)
    this.newIds = [...(scenario.seed.newSessionIds ?? [])]
  }

  // ------------------------------------------------------------------------------------------
  // Domain projections into main's shapes.

  private get defaultProfile() {
    return this.scenario.seed.profiles[0]?.name ?? 'default'
  }

  private profileRows(rpc: boolean) {
    return this.scenario.seed.profiles.map((profile, index) => ({
      ...(profile.displayName ? { display_name: profile.displayName } : {}),
      ...(profile.description ? { description: profile.description } : {}),
      has_env: false,
      is_default: index === 0,
      model: this.scenario.seed.currentModel.model,
      name: profile.name,
      path: index === 0 ? this.home : `${this.home}/profiles/${profile.name}`,
      provider: this.scenario.seed.currentModel.provider,
      skill_count: (this.scenario.seed.skills ?? []).length,
      ...(rpc ? { has_avatar: false } : {})
    }))
  }

  private sessionProfile(session: Session) {
    return session.profile ?? this.defaultProfile
  }

  private sessionRow(session: Session) {
    const messages = session.messages
    const firstUser = messages.find(message => message.role === 'user')
    const preview = firstUser ? this.plainText(firstUser).slice(0, 120) : null
    const toolCalls = messages.flatMap(message => message.parts.filter(part => part.kind === 'tool')).length

    return {
      actual_cost_usd: null,
      archived: Boolean(session.archived),
      cwd: session.cwd ?? this.scenario.seed.cwd,
      ended_at: null,
      estimated_cost_usd: 0,
      git_branch: null,
      git_repo_root: null,
      id: session.id,
      input_tokens: 0,
      is_active: false,
      is_default_profile: this.sessionProfile(session) === this.defaultProfile,
      last_active: epoch(session.updatedAt),
      message_count: messages.length,
      model: session.model ?? this.scenario.seed.currentModel.model,
      output_tokens: 0,
      parent_session_id: null,
      pinned: Boolean(session.pinned),
      preview,
      profile: this.sessionProfile(session),
      project_id: null,
      source: 'desktop',
      started_at: epoch(session.createdAt),
      title: session.title,
      title_source: 'user',
      tool_call_count: toolCalls,
      unread: false
    }
  }

  /**
   * Full-text search over stored messages, as main's backend answers `/api/sessions/search`: the
   * first message of each conversation whose text holds the query (any case), its match wrapped in
   * `>>>`/`<<<`, newest conversation first.
   */
  private searchHits(q: string, profile: null | string) {
    const needle = q.trim().toLowerCase()

    if (!needle) {
      return []
    }

    return this.visibleSessions()
      .filter(session => !profile || profile === 'all' || this.sessionProfile(session) === profile)
      .sort((a, b) => epoch(b.updatedAt) - epoch(a.updatedAt))
      .flatMap(session => {
        const message = session.messages.find(candidate => this.plainText(candidate).toLowerCase().includes(needle))

        if (!message) {
          return []
        }

        const text = this.plainText(message)
        const at = text.toLowerCase().indexOf(needle)

        return [
          {
            archived: Boolean(session.archived),
            last_active: epoch(session.updatedAt),
            model: session.model ?? this.scenario.seed.currentModel.model,
            profile: this.sessionProfile(session),
            role: message.role,
            session_id: session.id,
            session_started: epoch(session.createdAt),
            snippet: `${text.slice(0, at)}>>>${text.slice(at, at + needle.length)}<<<${text.slice(at + needle.length)}`,
            source: 'desktop',
            title: session.title || null
          }
        ]
      })
  }

  private plainText(message: Message) {
    return message.parts
      .filter((part): part is Extract<Part, { kind: 'text' }> => part.kind === 'text')
      .map(part => part.text)
      .join('\n')
  }

  /** A stored conversation as main's transcript rows (OpenAI-style message rows). */
  private transcript(session: Session) {
    const rows: Json[] = []
    let rowId = 1

    for (const message of session.messages) {
      const timestamp = epoch(message.at)

      if (message.role === 'user') {
        const lines = message.parts.map(part =>
          part.kind === 'image' ? `@image:${part.path}` : part.kind === 'text' ? part.text : ''
        )
        rows.push({ content: lines.filter(Boolean).join('\n'), role: 'user', row_id: rowId++, timestamp })
        continue
      }

      // Assistant: each run of reasoning/text followed by tool calls becomes one assistant row with
      // its tool_calls, then one tool row per result.
      let reasoning = ''
      let text = ''
      let calls: Extract<Part, { kind: 'tool' }>[] = []
      const flush = () => {
        if (!reasoning && !text && !calls.length) {
          return
        }

        rows.push({
          content: text,
          ...(reasoning ? { reasoning } : {}),
          role: 'assistant',
          row_id: rowId++,
          timestamp,
          ...(calls.length
            ? {
                tool_calls: calls.map(call => ({
                  function: { arguments: JSON.stringify(call.args), name: call.name },
                  id: call.id,
                  type: 'function'
                }))
              }
            : {})
        })

        for (const call of calls) {
          if (call.result !== undefined) {
            rows.push({
              args: call.args,
              content: call.result,
              name: call.name,
              role: 'tool',
              row_id: rowId++,
              timestamp,
              tool_call_id: call.id,
              tool_name: call.name
            })
          }
        }

        reasoning = ''
        text = ''
        calls = []
      }

      for (const part of message.parts) {
        if (part.kind === 'tool') {
          calls.push(part)
          continue
        }

        if (calls.length) {
          flush()
        }

        if (part.kind === 'reasoning') {
          reasoning += part.text
        } else if (part.kind === 'text') {
          text += part.text
        } else if (part.kind === 'image') {
          text += `${text ? '\n\n' : ''}![${part.alt ?? ''}](${part.path})`
        }
      }

      flush()
    }

    return rows
  }

  private liveInfo(session: Session | undefined) {
    const current = this.scenario.seed.currentModel

    return {
      approval_mode: String(readDotted(this.config, 'approvals.mode') ?? 'manual'),
      branch: null,
      cwd: session?.cwd ?? this.scenario.seed.cwd,
      // main's renderer warns about a backend older than its contract (store/updates.ts).
      desktop_contract: 8,
      model: session?.model ?? current.model,
      profile_name: session ? this.sessionProfile(session) : this.defaultProfile,
      provider: current.provider,
      reasoning_effort: this.scenario.seed.reasoningEffort ?? 'medium',
      running: false,
      skills: {},
      terminal_backend: 'local',
      title: session?.title ?? '',
      tools: {},
      yolo: false
    }
  }

  private modelOptions() {
    const current = this.scenario.seed.currentModel

    return {
      model: current.model,
      provider: current.provider,
      providers: this.scenario.seed.providers.map(provider => ({
        authenticated: true,
        is_current: provider.id === current.provider,
        is_user_defined: false,
        models: provider.models,
        name: provider.name,
        slug: provider.id,
        total_models: provider.models.length
      }))
    }
  }

  private visibleSessions() {
    return [...this.sessions]
      .filter(session => !session.archived)
      .sort((a, b) => epoch(b.updatedAt) - epoch(a.updatedAt) || a.id.localeCompare(b.id))
  }

  private findSession(id: unknown): Session | undefined {
    const stored = typeof id === 'string' ? (this.storedIds.get(id) ?? id) : undefined

    return this.sessions.find(session => session.id === stored)
  }

  private runtimeIdFor(storedId: string) {
    let runtime = this.runtimeIds.get(storedId)

    if (!runtime) {
      runtime = `rt-${storedId}`
      this.runtimeIds.set(storedId, runtime)
      this.storedIds.set(runtime, storedId)
    }

    return runtime
  }

  private setConfig(values: Json) {
    this.config = merge(this.config, values) as Json
    this.userConfig = merge(this.userConfig, values) as Json
  }

  // ------------------------------------------------------------------------------------------
  // REST.

  rest(request: RestRequest): { status: number; body: unknown } {
    const url = new URL(request.path, 'http://judge.local')
    const path = url.pathname
    const key = `${request.method} ${path}`
    const answer = this.restAnswer(request.method, path, url.searchParams, request.body)

    if (answer) {
      this.answered.set(`REST ${key}`, (this.answered.get(`REST ${key}`) ?? 0) + 1)

      return answer
    }

    const recorded = request.method === 'GET' ? (this.backdrop.rest[request.path] ?? this.backdrop.rest[path]) : undefined

    if (recorded) {
      this.answered.set(`REST ${key} (backdrop)`, (this.answered.get(`REST ${key} (backdrop)`) ?? 0) + 1)

      return recorded
    }

    this.unanswered.set(`REST ${key}`, (this.unanswered.get(`REST ${key}`) ?? 0) + 1)

    return { body: { detail: 'Not Found' }, status: 404 }
  }

  private restAnswer(method: string, path: string, query: URLSearchParams, body: unknown) {
    const ok = (value: unknown) => ({ body: value, status: 200 })

    if (method === 'GET') {
      switch (path) {
        case '/api/profiles':
          return ok({ profiles: this.profileRows(false) })
        case '/api/profiles/active':
          return ok({ current: this.defaultProfile })
        case '/api/config':
          return ok(query.get('include_defaults') === 'false' ? this.userConfig : this.config)
        case '/api/config/issues':
          return ok({ issues: [] })
        case '/api/analytics/usage':
          return ok({
            by_model: [],
            daily: [],
            period_days: Number(query.get('days') ?? 30),
            skills: {
              summary: { distinct_skills_used: 0, total_skill_actions: 0, total_skill_edits: 0, total_skill_loads: 0 },
              top_skills: []
            },
            tools: [],
            totals: {
              total_actual_cost: 0,
              total_api_calls: 0,
              total_cache_read: 0,
              total_estimated_cost: 0,
              total_input: 0,
              total_output: 0,
              total_reasoning: 0,
              total_sessions: this.sessions.length
            }
          })
        case '/api/model/info':
          return ok({
            auto_context_length: 200000,
            capabilities: {},
            config_context_length: 0,
            effective_context_length: 200000,
            model: this.scenario.seed.currentModel.model,
            provider: this.scenario.seed.currentModel.provider
          })
        case '/api/model/options':
          return ok(this.modelOptions())
        case '/api/skills':
          return ok(
            (this.scenario.seed.skills ?? []).map(skill => ({
              category: skill.category ?? 'general',
              description: skill.description,
              enabled: skill.enabled !== false,
              name: skill.name,
              provenance: 'agent'
            }))
          )
        case '/api/profiles/sessions/sidebar': {
          const rows = this.visibleSessions().map(session => this.sessionRow(session))

          return ok({
            cron: { sessions: [] },
            messaging: { sessions: [] },
            recents: { profiles_truncated: {}, sessions: rows }
          })
        }
        case '/api/profiles/sessions':
        case '/api/sessions': {
          const source = query.get('source')
          const profile = query.get('profile')
          const limit = Number(query.get('limit') ?? 50)
          const offset = Number(query.get('offset') ?? 0)
          const all = (source && source !== 'desktop' ? [] : this.visibleSessions()).filter(
            session => !profile || profile === 'all' || this.sessionProfile(session) === profile
          )
          const rows = all.slice(offset, offset + limit).map(session => this.sessionRow(session))
          const totals: Record<string, number> = {}

          for (const session of all) {
            totals[this.sessionProfile(session)] = (totals[this.sessionProfile(session)] ?? 0) + 1
          }

          return ok({ limit, offset, profile_totals: totals, sessions: rows, total: all.length })
        }
        case '/api/sessions/search':
          return ok({ results: this.searchHits(query.get('q') ?? '', query.get('profile')) })
      }

      const messages = /^\/api\/sessions\/([^/]+)\/messages$/.exec(path)

      if (messages) {
        const session = this.findSession(decodeURIComponent(messages[1]))

        if (!session) {
          return { body: { detail: 'Session not found' }, status: 404 }
        }

        const all = this.transcript(session)
        const limit = Number(query.get('limit') ?? all.length)
        const offset = Number(query.get('offset') ?? 0)
        const order = query.get('order') === 'latest' ? 'latest' : 'oldest'
        const rows = order === 'latest' ? all.slice(Math.max(0, all.length - offset - limit), all.length - offset) : all.slice(offset, offset + limit)

        return ok({
          messages: rows,
          pagination: {
            has_more: offset + rows.length < all.length,
            limit,
            next_cursor: null,
            offset,
            order,
            returned: rows.length
          },
          profile: this.sessionProfile(session),
          session_id: session.id
        })
      }

      const timeline = /^\/api\/sessions\/([^/]+)\/timeline$/.exec(path)

      if (timeline) {
        const session = this.findSession(decodeURIComponent(timeline[1]))

        if (!session) {
          return { body: { detail: 'Session not found' }, status: 404 }
        }

        const entries = this.transcript(session)
          .filter(row => row.role === 'user')
          .map(row => ({ preview: String(row.content).split('\n')[0].slice(0, 120), row_id: row.row_id, timestamp: row.timestamp }))

        return ok({
          entries,
          pagination: {
            after_row_id: 0,
            has_more: false,
            limit: 500,
            next_cursor: null,
            returned: entries.length,
            total: entries.length
          },
          profile: this.sessionProfile(session),
          session_id: session.id
        })
      }

      const snapshot = /^\/api\/sessions\/([^/]+)\/mutation-snapshot$/.exec(path)

      if (snapshot) {
        const session = this.findSession(decodeURIComponent(snapshot[1]))

        return ok({
          exists: Boolean(session),
          project_id: null,
          runtime_generation: null,
          runtime_revision: 0,
          session_id: decodeURIComponent(snapshot[1])
        })
      }

      const one = /^\/api\/sessions\/([^/]+)$/.exec(path)

      if (one) {
        const session = this.findSession(decodeURIComponent(one[1]))

        return session ? ok(this.sessionRow(session)) : { body: { detail: 'Session not found' }, status: 404 }
      }
    }

    const patched = /^\/api\/sessions\/([^/]+)$/.exec(path)

    if (method === 'PATCH' && patched) {
      const session = this.findSession(decodeURIComponent(patched[1]))
      const edit = (body ?? {}) as { archived?: boolean; pinned?: boolean; title?: string }

      if (!session) {
        return { body: { detail: 'Session not found' }, status: 404 }
      }

      if (typeof edit.archived === 'boolean') {
        session.archived = edit.archived
      }

      if (typeof edit.pinned === 'boolean') {
        session.pinned = edit.pinned
      }

      if (typeof edit.title === 'string') {
        session.title = edit.title
      }

      return ok({ ok: true, session_id: session.id })
    }

    if (method === 'PUT' && path === '/api/config') {
      const next = (body as { config?: Json })?.config ?? (body as Json)
      this.setConfig(next)

      return ok({ ok: true })
    }

    return null
  }

  // ------------------------------------------------------------------------------------------
  // JSON-RPC.

  rpc(method: string, params: Json): { result?: unknown; error?: { code: number; message: string } } {
    const result = this.rpcAnswer(method, params ?? {})

    if (result !== undefined) {
      this.answered.set(`RPC ${method}`, (this.answered.get(`RPC ${method}`) ?? 0) + 1)

      return { result }
    }

    const recorded = this.backdrop.rpc[`${method} ${stableJson(params)}`] ?? this.backdrop.rpc[method]

    if (recorded) {
      this.answered.set(`RPC ${method} (backdrop)`, (this.answered.get(`RPC ${method} (backdrop)`) ?? 0) + 1)

      return recorded
    }

    this.unanswered.set(`RPC ${method}`, (this.unanswered.get(`RPC ${method}`) ?? 0) + 1)

    return { error: { code: -32601, message: `Method not found: ${method}` } }
  }

  private rpcAnswer(method: string, params: Json): unknown {
    const seed = this.scenario.seed

    switch (method) {
      case 'client.capabilities':
        return {
          declines_not_shown: true,
          server_requests: ['approval', 'clarify', 'secret', 'sudo']
        }
      case 'profiles.list':
        return { profiles: this.profileRows(true) }
      case 'model.options':
        return this.modelOptions()
      case 'config.get': {
        const key = String(params.key ?? '')

        if (!key) {
          return { config: this.config }
        }

        const value = readDotted(this.config, key)

        return { value: value === undefined ? null : (value as string) }
      }
      case 'config.set': {
        const key = String(params.key ?? '')
        this.setConfig(nest({ [key]: params.value }))

        return { key, value: params.value as string }
      }
      case 'setup.status':
        if (!seed.providers.length) {
          return {
            free_tier_account: false,
            free_tier_route: false,
            inference_provider: null,
            ok: true,
            other_providers: false,
            profile: this.defaultProfile,
            provider_configured: false,
            ready: false
          }
        }

        return {
          free_tier_account: false,
          free_tier_route: false,
          inference_provider: seed.currentModel.provider,
          ok: true,
          other_providers: true,
          profile: this.defaultProfile,
          provider_configured: true,
          ready: true
        }
      case 'setup.runtime_check':
        if (!seed.providers.length) {
          return { error: 'No inference provider is configured.', error_code: 'no_provider', ok: false, profile: this.defaultProfile }
        }

        return { ok: true, model: seed.currentModel.model, profile: this.defaultProfile, provider: seed.currentModel.provider }
      case 'onboarding.state':
        return { eligible: Boolean(this.scenario.settings.firstRun), run: false }
      case 'session.active_list':
        return { sessions: [] }
      case 'session.foreign.list':
        return { host: 'hermes-host', next_offset: null, sessions: [] }
      case 'shared_metrics.status':
        // A returning user has answered the usage-stats question (declined); a first run has not.
        return this.scenario.settings.firstRun
          ? { decided: false, enabled: false, reask: false, send: false }
          : { decided: true, enabled: false, reask: false, send: false }
      case 'approval.pending':
        return { approvals: [] }
      case 'subagent.list':
        return { delegations: [], subagents: [] }
      case 'process.list':
        return { processes: [] }
      case 'complete.path':
        return { items: [] }
      case 'session.control.read':
        return {
          control: { goal: null, heartbeat: null, loop: null, revision: '0', updated_at: epoch(CLOCK_START) }
        }
      case 'slash.exec':
        return { output: '', type: 'exec' }
      case 'inbox.list':
        return { items: [], unread_count: 0 }
      case 'groups.list':
        return { rooms: [] }
      case 'projects.list':
        return { projects: [] }
      case 'projects.tree':
        return { projects: [], unassigned: [] }
      case 'session.create': {
        const id = this.newIds.shift() ?? `session-${this.sessions.length + 1}`
        const now = CLOCK_START
        const session: Session = {
          createdAt: now,
          id,
          messages: [],
          profile: typeof params.profile === 'string' ? params.profile : undefined,
          title: '',
          updatedAt: now
        }
        this.sessions.push(session)
        this.currentSession = id

        return {
          info: this.liveInfo(session),
          message_count: 0,
          messages: [],
          session_id: this.runtimeIdFor(id),
          stored_session_id: id
        }
      }
      case 'session.resume':
      case 'session.activate': {
        const session = this.findSession(params.session_id)

        if (!session) {
          return undefined
        }

        this.currentSession = session.id
        const messages = params.omit_messages ? [] : this.transcript(session)

        return {
          info: this.liveInfo(session),
          message_count: messages.length,
          messages,
          resumed: session.id,
          running: false,
          session_id: this.runtimeIdFor(session.id),
          started_at: epoch(session.createdAt),
          status: 'idle',
          stored_session_id: session.id
        }
      }
      case 'session.interrupt':
        // tui_gateway/methods_session_interrupt.py: a running turn was told to stop.
        return { status: 'interrupted' }
      case 'prompt.submit': {
        const session = this.findSession(params.session_id)

        if (session) {
          this.currentSession = session.id
          session.messages.push({
            at: CLOCK_START,
            parts: [{ kind: 'text', text: String(params.text ?? '') }],
            role: 'user'
          })
        }

        // The admission receipt echoes the client's submission id; main's renderer drops its
        // optimistic bubble for any other receipt (use-prompt-actions/submit.ts).
        return {
          status: 'started',
          ...(typeof params.submission_id === 'string' ? { submission_id: params.submission_id } : {}),
          user_row_id: session ? session.messages.length : 1
        }
      }
    }

    return undefined
  }

  // ------------------------------------------------------------------------------------------
  // Pushes.

  /** The session a push without an explicit one is about. */
  private pushSession(push: { session?: string }) {
    const stored = push.session ?? this.currentSession ?? this.sessions[0]?.id ?? 'unknown'

    return { runtime: this.runtimeIdFor(stored), stored }
  }

  framesFor(push: Push): Frame[] {
    const event = (type: string, sessionId: null | string, payload: Json): Frame => ({
      jsonrpc: '2.0',
      method: 'event',
      params: { payload, ...(sessionId ? { session_id: sessionId } : {}), type }
    })

    if (push.type === 'sessions.changed') {
      return [event('sessions.changed', null, { full_refresh: true, profiles: [this.defaultProfile] })]
    }

    const { runtime, stored } = this.pushSession(push)
    const session = this.findSession(stored)

    switch (push.type) {
      case 'turn.started':
        return [event('message.start', runtime, { turn_id: push.turn })]
      case 'text.delta':
        return [
          event('message.delta', runtime, {
            offset: push.offset,
            segment: push.segment,
            text: push.text,
            turn_id: push.turn
          })
        ]
      case 'reasoning.delta':
        return [event('reasoning.delta', runtime, { text: push.text })]
      case 'tool.started':
        return [event('tool.start', runtime, { args: push.args, name: push.name, tool_id: push.id })]
      case 'tool.progress':
        return [event('tool.progress', runtime, { message: push.message, name: push.name, progress: 0, tool_id: push.id })]
      case 'tool.completed':
        return [
          event('tool.complete', runtime, {
            duration_s: (push.durationMs ?? 0) / 1000,
            name: push.name,
            result: push.result,
            result_text: push.result,
            summary: push.status === 'error' ? 'error' : null,
            tool_id: push.id,
            ...(push.diff !== undefined ? { inline_diff: push.diff } : {})
          })
        ]
      case 'approval.requested': {
        const id = `srv-${++this.requestCounter}`
        this.pendingServerRequests.set(id, push.id)

        return [
          {
            id,
            jsonrpc: '2.0',
            method: 'approval',
            params: {
              allow_permanent: true,
              command: push.command,
              description: push.description,
              request_id: push.id,
              session_id: runtime
            }
          }
        ]
      }
      case 'approval.resolved':
        return [
          event('approval.cancelled', runtime, {
            cancelled_count: 1,
            reason: push.decision,
            request_ids: [push.id],
            session_id: runtime,
            stored_session_id: stored
          })
        ]
      case 'clarify.requested': {
        const id = `srv-${++this.requestCounter}`

        return [
          {
            id,
            jsonrpc: '2.0',
            method: 'clarify',
            params: {
              questions: [{ choices: push.choices, multi_select: false, qid: push.id, question: push.question }],
              session_id: runtime
            }
          }
        ]
      }
      case 'turn.completed': {
        if (session) {
          session.messages.push({ at: session.updatedAt, parts: [{ kind: 'text', text: push.text }], role: 'assistant' })
        }

        return [event('message.complete', runtime, { status: 'complete', text: push.text })]
      }
      case 'turn.interrupted': {
        if (session && push.text !== '') {
          session.messages.push({ at: session.updatedAt, parts: [{ kind: 'text', text: push.text }], role: 'assistant' })
        }

        return [event('message.complete', runtime, { status: 'interrupted', text: push.text })]
      }
      case 'session.title': {
        if (session) {
          session.title = push.title
        }

        return [event('session.title', runtime, { session_id: stored, title: push.title })]
      }
    }

    return []
  }

  /** The first frame on every gateway socket: main's `gateway.ready`, legacy session wire. */
  readyFrame(): Frame {
    const recorded = (this.backdrop.ready ?? {}) as Json

    return {
      jsonrpc: '2.0',
      method: 'event',
      params: {
        payload: {
          ...recorded,
          change_events: true,
          // No heartbeat: its pings run on the page clock, which the judge moves in fixed steps.
          heartbeat: false,
          replay_epoch: 'judge',
          resumed_handshake: false,
          session_authority: false
        },
        type: 'gateway.ready'
      }
    }
  }

  /** The stored id of the session the user last acted in. */
  currentStoredSession(): null | string {
    return this.currentSession
  }

  /** The stored id behind a runtime id (or the id itself). */
  storedSessionId(id: string): string {
    return this.storedIds.get(id) ?? id
  }

  /** A server-request answer from the renderer (approval decisions, clarify answers). */
  noteServerReply(frame: Json) {
    this.answered.set(`SERVER-REQUEST reply ${String(frame.id)}`, 1)
  }
}
