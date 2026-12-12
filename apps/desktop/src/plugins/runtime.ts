/** One desktop-plugin lifetime per window. A changed module cannot inherit an
 * approval. Reload competes with neither an earlier scan nor a stale review. */
import type { WindowBasics } from '../app/services'
import { createStore, type ReadStore } from '../core/store'
import { discover, readCandidate, reviewKey, storageKey, type Candidate } from './discovery'
import { slotKey, type Notice, type Slot } from './messages'
import { launch, type Sandbox } from './sandbox'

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
}

export const createDesktopPlugins = (
  { bridge, prefs, writePrefs }: Pick<WindowBasics, 'bridge' | 'prefs' | 'writePrefs'>,
  connected: ReadStore<boolean>,
) =>
  createRuntime({
    prefs,
    writePrefs,
    connected,
    scan: () => discover(bridge),
    read: ({ id, path }) => readCandidate(bridge, id, path),
    bundle: async () => (await import('virtual:desktop-plugin-frame')).default,
    launch,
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
  const receive = (id: string, initial: string | null, version: number) => {
    const key = storageKey(id)
    let base = initial
    let pending = Promise.resolve()
    return (message: Notice) => {
      switch (message.kind) {
        case 'ready':
          update(id, { state: 'active', name: message.name, slots: message.slots })
          gateway()
          return
        case 'save':
          pending = pending
            .then(async () => {
              const value = message.values
              await io.save(key, value, base)
              base = value
              return undefined
            })
            .catch((error: unknown) => {
              if (version === generation) fail(id, explain(error))
            })
          return
        case 'failure':
          fail(id, message.message)
      }
    }
  }
  const reload = async () => {
    if (!owner) return
    const version = ++generation
    state.update(current => ({ ...current, pending: true, problem: '' }))
    try {
      const candidates = await io.scan()
      if (version !== generation) return
      const plugins: DesktopPlugin[] = []
      for (const source of candidates) {
        const approved = prefs.get()[reviewKey(source.id)]
        plugins.push({
          ...source,
          approval: approved ?? null,
          name: source.id,
          slots: [],
          state: source.problem
            ? 'failed'
            : !approved
              ? 'disabled'
              : approved === source.digest
                ? 'loading'
                : 'changed',
        })
      }
      const enabled = plugins.filter(item => item.state === 'loading')
      const code = enabled.length ? await io.bundle() : ''
      if (version !== generation) return
      for (const id of live.keys()) dispose(id)
      state.set({ pending: false, plugins, problem: '' })
      for (const row of enabled) {
        try {
          if (prefs.get()[reviewKey(row.id)] !== row.digest) {
            update(row.id, { state: 'disabled' })
            continue
          }
          const values = prefs.get()[storageKey(row.id)] ?? null
          live.set(row.id, io.launch(code, row, values, receive(row.id, values, version)))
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
  const enable = async (candidate: DesktopPlugin) => {
    const started = owner
    const current = generation
    const key = reviewKey(candidate.id)
    const latest = await io.read(candidate)
    if (
      !started ||
      started !== owner ||
      current !== generation ||
      !state.get().plugins.includes(candidate) ||
      (prefs.get()[key] ?? null) !== candidate.approval
    )
      throw new Error('This review is no longer current. Open the plugin again.')
    if (!latest.digest || latest.digest !== candidate.digest) {
      await reload()
      throw new Error('The plugin changed. Review its current code before enabling it.')
    }
    await writePrefs({ [key]: candidate.digest }, { [key]: candidate.approval })
    if (started === owner) await reload()
  }
  const disable = async (id: string) => {
    const started = owner
    if (!started) return
    await writePrefs({ [reviewKey(id)]: null })
    if (started !== owner) return
    dispose(id)
    await reload()
  }
  return {
    state,
    reload,
    enable,
    disable,
    start() {
      const token = Symbol()
      owner = token
      const unwatch = connected.subscribe(gateway)
      const off = prefs.subscribe(() => {
        for (const row of state.get().plugins) {
          if (live.has(row.id) && prefs.get()[reviewKey(row.id)] !== row.digest) {
            dispose(row.id)
            update(row.id, { state: 'disabled', slots: [], approval: prefs.get()[reviewKey(row.id)] ?? null })
          }
        }
      })
      void reload()
      return () => {
        off()
        unwatch()
        if (owner !== token) return
        owner = null
        generation++
        for (const id of live.keys()) dispose(id)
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
  }
}

export type DesktopPlugins = ReturnType<typeof createDesktopPlugins>
