/** One desktop-plugin lifetime per window. A changed module cannot inherit an
 * approval. Reload competes with neither an earlier scan nor a stale review. */
import type { WindowBasics } from '../app/services'
import { createStore, type ReadStore } from '../core/store'
import {
  connectedPlugins,
  discover,
  isAgentPage,
  merged,
  readCandidate,
  readPage,
  reviewKey,
  storageKey,
  type Candidate,
} from './discovery'
import { parseJson, type WireClient } from '@hermes/wire'
import { RPC_LIMIT, slotKey, type Instruction, type Notice, type Slot } from './messages'
import { launch, type Sandbox } from './sandbox'
import { watchPlugins } from './watch'
import type { Toasts } from '../notify/toasts'
import { parseRoute, type Route } from '../app/routes'
import type { Observed } from '../session/live'

/** Where a plugin's `host.navigate(path)` may go: one of its own pages (`/plugins/<id>/<page>`) or Settings
 * (main's plugins open `/settings?tab=plugins&agent=<id>` for their settings). Anything else stays put. */
export const pluginTarget = (id: string, path: string, slots: readonly Slot[]): Route | null => {
  const own = new Set(slots.filter(slot => slot.kind === 'route').map(slot => `/plugins/${id}/${slot.id}`))
  const route = parseRoute('#' + (path.startsWith('/') ? path : '/' + path), own)
  if (route.kind === 'extension') return own.has(route.path) ? route : null
  return route.kind === 'page' && route.page === 'settings' ? route : null
}

export interface DesktopPlugin extends Candidate {
  readonly approval: string | null
  readonly name: string
  readonly state: 'disabled' | 'changed' | 'loading' | 'active' | 'failed'
  readonly slots: readonly Slot[]
}

interface Inventory {
  readonly plugins: readonly DesktopPlugin[]
  readonly pending: boolean
  readonly problem: string
}

const explain = (error: unknown) => (error instanceof Error ? error.message : String(error))

interface Runtime extends Pick<WindowBasics, 'prefs' | 'writePrefs'> {
  readonly connected: ReadStore<boolean>
  scan(): Promise<readonly Candidate[]>
  read(candidate: Candidate): Promise<Candidate>
  bundle(): Promise<string>
  launch: typeof launch
  save(key: string, value: string, base: string | null): Promise<void>
  observe?(inventory: ReadStore<Inventory>, refresh: () => void): () => void
  /** A plugin's `host.notify`: a toast in the window. */
  notify?(level: 'error' | 'warning' | 'info' | 'success', message: string): void
  /** A plugin's `host.navigate`: only to one of its own pages or to Settings. */
  navigate?(id: string, path: string, slots: readonly Slot[]): void
  /** A plugin's `ctx.rpc`: `plugin.call` on the connected Hermes, always for plugin *id* (its own `[[rpc]]`
   * methods only: Hermes refuses another's); params and result are JSON text. */
  call?(id: string, method: string, params: string): Promise<string>
}

/** The connected Hermes' desktop pages and plugin tools, or none while it is away (a disk plugin still loads). */
const pagesOf = async (connected: ReadStore<boolean>, client: () => Promise<WireClient>) => {
  const none = { pages: [], tools: new Map<string, readonly string[]>() }
  if (!connected.get()) return none
  try {
    return await connectedPlugins(await client())
  } catch {
    return none
  }
}

/** The `ctx.onEvent` event a frame of plugin *id* hears for *seen*, or null: `tool.complete` for one of its own
 * tools (main's payload: `tool_id`, `name`, `args`, `duration_s`; plus `ok`), and the events it sent itself
 * (`plugin.<id>.<event>`). Nothing of another plugin's or of a tool it does not own. */
export const eventFor = (
  id: string,
  tools: readonly string[] | undefined,
  seen: Observed,
): { readonly type: string; readonly payload: unknown } | null => {
  if (seen.kind === 'plugin')
    return seen.plugin === id ? { type: `plugin.${id}.${seen.event}`, payload: seen.payload } : null
  if (!tools?.includes(seen.name)) return null
  const args = seen.arguments.length <= RPC_LIMIT ? parseJson(seen.arguments) : undefined
  return {
    type: 'tool.complete',
    payload: {
      tool_id: seen.call,
      name: seen.name,
      args: args !== null && typeof args === 'object' && !Array.isArray(args) ? args : {},
      duration_s: seen.duration,
      ok: seen.ok,
    },
  }
}

export const createDesktopPlugins = (
  { bridge, prefs, writePrefs, navigate }: Pick<WindowBasics, 'bridge' | 'prefs' | 'writePrefs' | 'navigate'>,
  connected: ReadStore<boolean>,
  toasts: Pick<Toasts, 'show'>,
  client: () => Promise<WireClient>,
) =>
  createRuntime({
    prefs,
    writePrefs,
    connected,
    notify: (kind, message) => toasts.show({ kind, message }),
    navigate: (id, path, slots) => {
      const target = pluginTarget(id, path, slots)
      if (target) navigate(target)
    },
    call: async (id, method, params) => {
      const parsed = parseJson(params)
      if (parsed === undefined) throw new Error('The call was not JSON.')
      const { result } = await (await client()).call('plugin.call', { plugin: id, method, params: parsed })
      const text = JSON.stringify(result)
      if (text.length > RPC_LIMIT) throw new Error('The answer is larger than a plugin frame takes.')
      return text
    },
    scan: async () => {
      const [disk, served] = await Promise.all([discover(bridge), pagesOf(connected, client)])
      return merged(disk, served.pages, served.tools)
    },
    read: async candidate =>
      isAgentPage(candidate)
        ? readPage(await client(), candidate.id)
        : readCandidate(bridge, candidate.id, candidate.path),
    bundle: async () => (await import('virtual:desktop-plugin-frame')).default,
    launch,
    observe: (inventory, refresh) => watchPlugins(bridge, inventory, refresh),
    save: async (key, value, base) => {
      await bridge.invoke('prefs.write', { changes: [{ key, value, base }] })
    },
  })

export const createRuntime = (io: Runtime) => {
  const { prefs, writePrefs, connected } = io
  const state = createStore<Inventory>({ plugins: [], pending: false, problem: '' })
  const live = new Map<string, Sandbox>()
  const gateway = () => {
    for (const frame of live.values())
      frame.send({ kind: 'gateway', state: connected.get() ? 'open' : 'closed' })
  }
  const places = new Map<HTMLElement, { id: string; slot: Slot }>()
  let owner: symbol | null = null
  let generation = 0
  const update = (id: string, changes: Partial<DesktopPlugin>) =>
    state.update(current => ({
      ...current,
      plugins: current.plugins.map(row => (row.id === id ? { ...row, ...changes } : row)),
    }))
  const dispose = (id: string) => {
    live.get(id)?.close()
    live.delete(id)
  }
  const place = (id: string) => {
    const visible = [...places].filter(([node, view]) => node.isConnected && view.id === id)
    const target = visible.find(([, view]) => view.slot.kind !== 'status') ?? visible[0]
    const slot = target?.[1].slot
    live.get(id)?.show(target?.[0] ?? null, slot ? slotKey(slot.kind, slot.id) : '')
  }
  const fail = (id: string, message: string) => {
    dispose(id)
    update(id, { state: 'failed', problem: message, slots: [] })
  }
  const receive = (id: string, initial: string | null) => {
    const key = storageKey(id)
    let base = initial
    let pending = Promise.resolve()
    return (message: Notice) => {
      switch (message.kind) {
        case 'ready':
          update(id, { state: 'active', name: message.name, slots: message.slots })
          gateway()
          return
        case 'save': {
          const frame = live.get(id)
          pending = pending
            .then(async () => {
              const value = message.values
              await io.save(key, value, base)
              base = value
              return undefined
            })
            .catch((error: unknown) => {
              if (frame && live.get(id) === frame) fail(id, explain(error))
            })
          return
        }
        case 'failure':
          fail(id, message.message)
          return
        case 'notify':
          io.notify?.(message.level, message.message)
          return
        case 'navigate':
          io.navigate?.(id, message.path, state.get().plugins.find(row => row.id === id)?.slots ?? [])
          return
        case 'rpc': {
          const frame = live.get(id)
          const answer = (reply: Instruction) => {
            if (frame && live.get(id) === frame) frame.send(reply)
          }
          if (!io.call) {
            answer({
              kind: 'rpc',
              call: message.call,
              ok: false,
              error: 'This Desktop has no Hermes connection.',
            })
            return
          }
          io.call(id, message.method, message.params).then(
            result => answer({ kind: 'rpc', call: message.call, ok: true, result }),
            (error: unknown) => answer({ kind: 'rpc', call: message.call, ok: false, error: explain(error) }),
          )
        }
      }
    }
  }
  // Only an explicit reload restarts an unchanged plugin. A directory edit
  // or another plugin's approval must leave its in-memory state alone.
  const reconcile = async (force = false, retry?: string) => {
    if (!owner) return
    const version = ++generation
    if (force) state.update(current => ({ ...current, pending: true, problem: '' }))
    try {
      const candidates = await io.scan()
      if (version !== generation) return
      const approved = (source: Candidate) => prefs.get()[reviewKey(source.id)] ?? null
      const code = candidates.some(source => source.digest && approved(source) === source.digest)
        ? await io.bundle()
        : ''
      if (version !== generation) return
      const previous = new Map(state.get().plugins.map(row => [row.id, row]))
      const keep = new Set<string>()
      const plugins: DesktopPlugin[] = []
      for (const source of candidates) {
        const approval = approved(source)
        const row = previous.get(source.id)
        if (
          !state.get().pending &&
          source.id !== retry &&
          row &&
          row.approval === approval &&
          row.path === source.path &&
          row.digest === source.digest &&
          (source.digest || row.problem === source.problem)
        ) {
          keep.add(row.id)
          plugins.push(row)
          continue
        }
        plugins.push({
          ...source,
          approval,
          name: source.id,
          slots: [],
          state: source.problem
            ? 'failed'
            : !approval
              ? 'disabled'
              : approval === source.digest
                ? 'loading'
                : 'changed',
        })
      }
      for (const id of live.keys()) if (!keep.has(id)) dispose(id)
      state.set({ pending: false, plugins, problem: '' })
      for (const row of plugins) {
        if (row.state !== 'loading' || keep.has(row.id)) continue
        try {
          if (prefs.get()[reviewKey(row.id)] !== row.digest) {
            update(row.id, { state: 'disabled' })
            continue
          }
          const values = prefs.get()[storageKey(row.id)] ?? null
          live.set(row.id, io.launch(code, row, values, receive(row.id, values)))
        } catch (error) {
          fail(row.id, explain(error))
        }
      }
    } catch (error) {
      if (version !== generation) return
      for (const id of live.keys()) dispose(id)
      state.set({ pending: false, plugins: [], problem: explain(error) })
    }
  }
  const reload = () => reconcile(true)
  const enable = async (candidate: DesktopPlugin) => {
    const started = owner
    const key = reviewKey(candidate.id)
    const latest = await io.read(candidate)
    if (started && started === owner && (!latest.digest || latest.digest !== candidate.digest)) {
      await reconcile()
      throw new Error('The plugin changed. Review its current code before enabling it.')
    }
    if (
      !started ||
      started !== owner ||
      !state.get().plugins.includes(candidate) ||
      (prefs.get()[key] ?? null) !== candidate.approval
    )
      throw new Error('This review is no longer current. Open the plugin again.')
    await writePrefs({ [key]: candidate.digest }, { [key]: candidate.approval })
    if (started === owner) await reconcile(false, candidate.state === 'failed' ? candidate.id : undefined)
  }
  const disable = async (id: string) => {
    const started = owner
    if (!started) return
    await writePrefs({ [reviewKey(id)]: null })
    if (started !== owner) return
    await reconcile()
  }
  return {
    state,
    reload,
    refresh: () => reconcile(),
    enable,
    disable,
    start() {
      const token = Symbol()
      owner = token
      // The connected Hermes' desktop pages come and go with it.
      const unwatch = connected.subscribe(() => {
        gateway()
        void reconcile()
      })
      const stopWatching = io.observe?.(state, () => void reconcile())
      const off = prefs.subscribe(() => {
        let changed = false
        for (const row of state.get().plugins) {
          const approval = prefs.get()[reviewKey(row.id)] ?? null
          if (approval === row.approval) continue
          changed = true
          if (live.has(row.id)) {
            dispose(row.id)
            update(row.id, { state: approval ? 'changed' : 'disabled', slots: [], approval: null })
          }
        }
        if (changed) void reconcile()
      })
      void reload()
      return () => {
        off()
        unwatch()
        stopWatching?.()
        if (owner !== token) return
        owner = null
        generation++
        for (const id of live.keys()) dispose(id)
        state.set({ plugins: [], pending: false, problem: '' })
      }
    },
    mount(id: string, slot: Slot, node: HTMLElement) {
      places.set(node, { id, slot })
      place(id)
      return () => {
        places.delete(node)
        place(id)
      }
    },
    run(id: string, command: string) {
      live.get(id)?.send({ kind: 'run', id: slotKey('command', command) })
    },
    /** A followed conversation's tool call ended or a plugin event arrived: each running plugin hears what is
     * its own (`eventFor`). */
    observed(session: string, seen: Observed) {
      for (const row of state.get().plugins) {
        const frame = live.get(row.id)
        const event = frame && row.state === 'active' ? eventFor(row.id, row.tools, seen) : null
        if (!frame || !event) continue
        const payload = JSON.stringify(event.payload ?? null)
        if (payload.length <= RPC_LIMIT) frame.send({ kind: 'event', type: event.type, session, payload })
      }
    },
  }
}

export type DesktopPlugins = ReturnType<typeof createDesktopPlugins>
