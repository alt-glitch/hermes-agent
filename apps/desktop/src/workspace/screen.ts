/** A Screen viewer belongs to a single machine and agent. The same connection
 * must receive inputs in order, including hand-back, close and a quick reopen. */
import type { DisplayEvent, DisplayFrame, DisplayStatus, WireClient } from '@hermes/wire'
import type { Backends } from '../app/backends'
import type { Services } from '../app/services'
import { createStore } from '../core/store'
import type { Transcript } from '../transcript/types'

interface View {
  readonly profile: string
  readonly frame: DisplayFrame | null
  readonly busy: boolean
  readonly error: string | null
}

interface Paste {
  readonly text: string
  readonly accepted: () => void
}

type Action = 'display.start' | 'display.stop' | 'display.lease.acquire' | 'display.lease.release'

export const startedScreenTool = (before: Transcript, after: Transcript) => {
  const turn = after.turn
  if (!turn || turn.id !== before.turn?.id || before.generation !== after.generation) return false
  const next = turn.tools.at(-1)
  return (
    !!next &&
    next.status === 'running' &&
    turn.tools.length > before.turn.tools.length &&
    (next.name === 'computer_use' || next.name.startsWith('browser_'))
  )
}

export const screenPanel = (backends: Pick<Backends, 'client' | 'screenAllowed' | 'attached'>) => {
  const view = createStore<View | null>(null)
  const lastClosed = new Map<string, number>()
  let queue: Promise<void> = Promise.resolve()
  let timer: ReturnType<typeof setTimeout> | undefined
  let viewer = 0
  let attached: WireClient | undefined
  let unsubscribe: (() => void) | undefined
  let pending: (DisplayEvent | Paste)[] = []
  let sending = false

  const update = (change: Partial<View>) =>
    view.update(current => (current ? { ...current, ...change } : null))

  const reset = () => {
    viewer++
    clearTimeout(timer)
    pending = []
    sending = false
    unsubscribe?.()
    unsubscribe = undefined
  }

  const close = () => {
    const current = view.get()
    if (!current) return
    reset()
    lastClosed.set(current.profile, Date.now())
    view.set(null)
    const previous = attached
    attached = undefined
    if (!previous) return
    const session = previous.hello
    // Queue behind any pending start, so even closing while starting tears down the seat.
    queue = queue
      .then(async () => {
        if (previous.hello === session && backends.screenAllowed(previous))
          await previous.call('display.detach')
        return undefined
      })
      .catch(() => undefined) // The gateway also detaches disconnected viewers.
  }

  const run = (operation: (client: WireClient) => Promise<() => void>) => {
    const current = view.get()
    if (!current) return
    const mine = viewer
    queue = queue
      .then(async () => {
        if (mine !== viewer) return undefined
        const client = await backends.client(current.profile)
        if (mine !== viewer) return undefined
        const online = backends.attached(current.profile)
        if (!online.get()) throw new Error('Reconnect the gateway to view this Screen.')
        if (!backends.screenAllowed(client))
          throw new Error('Screen requires a secure gateway. Use HTTPS or an SSH tunnel.')
        attached = client
        unsubscribe ??= online.subscribe(() => {
          if (online.get() || mine !== viewer) return
          reset()
          attached = undefined
          update({ frame: null, busy: false, error: 'Screen disconnected. Reconnect to view it again.' })
        })
        const commit = await operation(client)
        if (mine === viewer) commit()
        return undefined
      })
      .catch((error: unknown) => {
        if (mine !== viewer) return undefined
        clearTimeout(timer)
        pending = []
        sending = false
        update({ frame: null, busy: false, error: error instanceof Error ? error.message : String(error) })
      })
  }

  const watch = () => {
    clearTimeout(timer)
    run(async client => {
      const frame = await client.call('display.frame')
      return () => {
        const current = view.get()
        if (current?.busy && current.frame) return
        update({ frame, busy: false, error: null })
        // A tool start may precede the private display by one or more frames.
        // Only the visible viewer checks again, never the full agent roster.
        timer = setTimeout(watch, frame.jpeg ? 200 : 1000)
      }
    })
  }

  const open = (profile: string, automatic = false) => {
    if (view.get()?.profile === profile) return
    if (automatic && (view.get() || Date.now() - (lastClosed.get(profile) ?? 0) < 30000)) return
    close()
    view.set({ profile, frame: null, busy: true, error: null })
    watch()
  }

  const act = (action: Action) => {
    const current = view.get()
    if (current?.busy || !current?.frame) return
    if (action === 'display.start' && current.frame.status.blocker) return
    const { generation } = current.frame.status
    clearTimeout(timer)
    pending = []
    update({ busy: true })
    run(async client => {
      const status =
        action === 'display.start' ? await client.call(action) : await client.call(action, { generation })
      return () => {
        update({ frame: { status, jpeg: null }, busy: false })
        if (status.running) watch()
        else timer = setTimeout(watch, 1000)
      }
    })
  }

  const flush = (generation: string) => {
    const first = pending[0]
    if (sending || !first) return
    sending = true
    pending.shift()
    const events: DisplayEvent[] = []
    if (!('text' in first)) {
      events.push(first)
      while (events.length < 24) {
        const next = pending[0]
        if (!next || 'text' in next) break
        pending.shift()
        events.push(next)
      }
    }
    run(async client => {
      if ('text' in first) await client.call('display.paste', { generation, text: first.text })
      else await client.call('display.input', { generation, events })
      return () => {
        sending = false
        const current = view.get()
        if (current?.busy || current?.frame?.status.generation !== generation) {
          pending = []
          return
        }
        if ('text' in first) first.accepted()
        flush(generation)
      }
    })
  }
  const enqueue = (event: DisplayEvent | Paste) => {
    const current = view.get()
    const status = current?.frame?.status
    if (!status || current?.busy || status.control !== 'self') return
    // Coalesce pointer motion only. Button transitions, keys and explicit pastes retain their order.
    const last = pending.at(-1)
    if (
      last &&
      !('text' in event) &&
      !('text' in last) &&
      !event.key &&
      !last.key &&
      !event.scroll &&
      !last.scroll &&
      last.buttons === event.buttons
    )
      pending.pop()
    pending.push(event)
    if (pending.length > 256) {
      act('display.lease.release')
      pending = []
      return
    }
    flush(status.generation)
  }
  const input = (event: DisplayEvent) => enqueue(event)
  const paste = (text: string, accepted: () => void) => {
    if (!text || text.includes('\0') || new TextEncoder().encode(text).byteLength > 256 * 1024) return false
    enqueue({ text, accepted })
    return true
  }
  return { view, open, close, act, input, paste, watch }
}

export const openScreen = (services: Services, profile: string) => {
  const { workspace, route } = services
  if (route.get().kind === 'page') workspace.tabs.select(workspace.tabs.active.get())
  workspace.screen.open(profile)
}

export const screenPoint = (status: DisplayStatus, rectangle: DOMRect, x: number, y: number) => ({
  x: Math.max(
    0,
    Math.min(status.width - 1, Math.floor(((x - rectangle.left) * status.width) / rectangle.width)),
  ),
  y: Math.max(
    0,
    Math.min(status.height - 1, Math.floor(((y - rectangle.top) * status.height) / rectangle.height)),
  ),
})

const named: Readonly<Record<string, string>> = {
  ArrowLeft: 'Left',
  ArrowRight: 'Right',
  ArrowUp: 'Up',
  ArrowDown: 'Down',
  Enter: 'Return',
  Backspace: 'BackSpace',
  Shift: 'Shift_L',
  Control: 'Control_L',
  Meta: 'Super_L',
  Alt: 'Alt_L',
  PageUp: 'Page_Up',
  PageDown: 'Page_Down',
}

export const screenKey = (key: string) =>
  Object.hasOwn(named, key)
    ? named[key]
    : /^[ -~]$|^(?:Tab|Escape|Delete|Home|End|Insert|F(?:[1-9]|1[0-2]))$/.test(key)
      ? key
      : undefined
