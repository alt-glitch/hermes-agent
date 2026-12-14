/**
 * OS notifications on Linux, over the session bus without blocking the main process.
 *
 * Electron's Linux notifications call libnotify synchronously for capabilities, show and close. A
 * notification service that does not answer (a hung daemon, a sandbox portal that never replies)
 * freezes the whole main process for the bus's 25 s default on every call: no IPC, no window
 * paints, no quit. Reproduced on Electron 44 with a service that never answers `Notify` (show
 * returned after 26 s, the event loop stalled the same 26 s). `main` moved to the bus for the same
 * reason (326ce363a3); this speaks the freedesktop Notifications protocol with `dbus-native`,
 * every call bounded by `timeoutMs`.
 *
 * Rules carried from `main`'s fix history:
 * - a failure from the service that is still current cools deliveries down for `cooldownMs`; one
 *   against a service that was replaced meanwhile does not (c93b157249: a healthy new daemon would
 *   otherwise drop every notification for 10 s);
 * - a timed-out `Notify` is never sent again (it may have been shown);
 * - the live handler is registered in the reply callback, before a signal read in the same batch;
 * - a service that is not running but can be started on demand is available
 *   (`ListActivatableNames`), and asking never starts it (af6bb72497);
 * - a closed notification releases its handler (ab4455d965); quitting fails every live one.
 */

import { EventEmitter } from 'node:events'
import { createClient, Variant } from 'dbus-native'
import type { Message, MessageBus } from 'dbus-native'

const SERVICE = 'org.freedesktop.Notifications'
const PATH = '/org/freedesktop/Notifications'
const DBUS = 'org.freedesktop.DBus'
const SIGNAL = 4

export interface ToastOptions {
  readonly title: string
  readonly body: string
  readonly silent: boolean
  /** Button labels, in order; an action event names the index. */
  readonly actions: readonly string[]
}

interface ToastEvents {
  /** The body was clicked (the protocol's `default` action). */
  click: []
  action: [index: number]
  /** Dismissed by the user, expired, or closed by us. */
  close: []
  /** Never shown, or its service went away while it was up. */
  failed: []
}

export interface Toast extends EventEmitter<ToastEvents> {
  /** Resolves true once the service has shown it, false when it could not (never throws). */
  show(): Promise<boolean>
  close(): void
}

export interface LinuxNotifier {
  create(options: ToastOptions): Toast
  /** A notification service is running, or can be started on demand. Never starts one. */
  available(): Promise<boolean>
  /** Fails every live notification and drops the connection (quit). */
  dispose(): void
}

export interface LinuxNotifierOptions {
  /** A D-Bus address (`unix:path=...`). */
  readonly busAddress: string
  /** Every call's bound; `main` uses 5 s. */
  readonly timeoutMs?: number
  /** After a failure of the current service, deliveries fail at once for this long. */
  readonly cooldownMs?: number
  /** Deliveries in flight beyond this fail at once. */
  readonly maxPending?: number
  /** `ELECTRON_USE_UBUNTU_NOTIFIER`: that notifier draws no buttons, so none are sent. */
  readonly noActions?: boolean
}

interface Live {
  readonly owner: string
  receive(member: string, value: unknown): void
}

interface Connection {
  readonly bus: MessageBus
  ready: Promise<void>
  /** Grows whenever the service changes owner or the connection drops. */
  generation: number
  readonly live: Map<string, Live>
}

const errorName = (error: unknown): string | null =>
  typeof error === 'object' && error !== null && 'dbusName' in error ? String(error.dbusName) : null

export function linuxNotifier({
  busAddress,
  timeoutMs = 5000,
  cooldownMs = 10_000,
  maxPending = 32,
  noActions = false,
}: LinuxNotifierOptions): LinuxNotifier {
  let connection: Connection | null = null
  let retryAfter = 0
  let pending = 0

  const bounded = (signal?: AbortSignal) => ({ timeout: timeoutMs, ...(signal ? { signal } : {}) })

  function connect(): Connection {
    if (connection !== null) return connection
    // `direct`: we send Hello ourselves, so a refused handshake is a failed delivery and not an
    // exception thrown out of the event loop by the library's own Hello callback.
    const bus = createClient({ busAddress, authMethods: ['EXTERNAL'], direct: true, timeout: timeoutMs })
    const state: Connection = { bus, ready: Promise.resolve(), generation: 0, live: new Map() }
    connection = state

    const drop = (): void => {
      if (connection !== state) return
      connection = null
      state.generation++
      for (const live of state.live.values()) live.receive('failed', undefined)
      state.live.clear()
      bus.connection.stream.destroy()
    }
    bus.connection.on('error', drop)
    bus.connection.on('close', drop)
    bus.connection.on('message', (message: Message) => {
      if (message.type !== SIGNAL) return
      if (message.sender === DBUS && message.member === 'NameOwnerChanged' && message.body?.[0] === SERVICE) {
        state.generation++
        for (const live of state.live.values())
          if (live.owner === message.body[1]) live.receive('failed', undefined)
        return
      }
      if (message.path !== PATH || message.interface !== SERVICE || message.member === undefined) return
      const [id, value] = message.body ?? []
      state.live.get(`${message.sender}:${String(id)}`)?.receive(message.member, value)
    })

    const hello = async (): Promise<void> => {
      try {
        bus.name = await bus.invokeDbus<string>({ member: 'Hello' }, bounded())
        await bus.invokeDbus(
          {
            member: 'AddMatch',
            signature: 's',
            body: [`type='signal',interface='${SERVICE}',path='${PATH}'`],
          },
          bounded(),
        )
        await bus.invokeDbus(
          {
            member: 'AddMatch',
            signature: 's',
            body: [
              `type='signal',sender='${DBUS}',interface='${DBUS}',member='NameOwnerChanged',arg0='${SERVICE}'`,
            ],
          },
          bounded(),
        )
      } catch (error) {
        drop()
        throw error
      }
    }
    state.ready = hello()
    // A failed handshake is reported to whoever awaits `ready`; nobody may be waiting yet.
    state.ready.catch(() => undefined)
    return state
  }

  /** The service's current owner and the generation it was read at, starting it if activatable. */
  async function owner(
    state: Connection,
    signal: AbortSignal,
  ): Promise<{ owner: string; generation: number }> {
    const ask = () =>
      new Promise<{ owner: string; generation: number }>((resolve, reject) => {
        state.bus.invokeDbus(
          { member: 'GetNameOwner', signature: 's', body: [SERVICE] },
          bounded(signal),
          (error, name: string) => {
            // Read the generation in the callback: after an await, a later message of the same read
            // batch may already have replaced the owner.
            if (error) reject(error)
            else resolve({ owner: name, generation: state.generation })
          },
        )
      })
    try {
      return await ask()
    } catch (error) {
      if (errorName(error) !== 'org.freedesktop.DBus.Error.NameHasNoOwner') throw error
      await state.bus.invokeDbus(
        { member: 'StartServiceByName', signature: 'su', body: [SERVICE, 0] },
        bounded(signal),
      )
      return ask()
    }
  }

  function create(options: ToastOptions): Toast {
    const toast = new EventEmitter<ToastEvents>()
    const abort = new AbortController()
    let delivered: { state: Connection; owner: string; id: number } | null = null
    let finished = false

    const release = (): void => {
      finished = true
      if (delivered !== null) delivered.state.live.delete(`${delivered.owner}:${delivered.id}`)
      delivered = null
    }

    const close = (): void => {
      const target = delivered
      abort.abort()
      release()
      if (target === null) return
      // Closing one already dismissed is an error in the protocol: best effort, never retried.
      target.state.bus
        .invoke(
          {
            destination: target.owner,
            path: PATH,
            interface: SERVICE,
            member: 'CloseNotification',
            signature: 'u',
            body: [target.id],
          },
          bounded(),
        )
        .then(
          () => undefined,
          () => undefined,
        )
    }

    const show = async (): Promise<boolean> => {
      if (finished || Date.now() < retryAfter || pending >= maxPending) {
        release()
        toast.emit('failed')
        return false
      }
      pending++
      const timer = setTimeout(() => abort.abort(), timeoutMs)
      let addressed: { state: Connection; generation: number } | null = null
      try {
        const state = connect()
        await state.ready
        const target = await owner(state, abort.signal)
        addressed = { state, generation: target.generation }
        if (state.generation !== target.generation) throw new Error('the notification service changed')
        const capabilities = await state.bus.invoke<string[]>(
          { destination: target.owner, path: PATH, interface: SERVICE, member: 'GetCapabilities' },
          bounded(abort.signal),
        )
        if (state.generation !== target.generation) throw new Error('the notification service changed')
        const actions =
          capabilities.includes('actions') && !noActions
            ? ['default', 'View', ...options.actions.flatMap((text, index) => [String(index), text])]
            : []
        return await new Promise<boolean>((resolve, reject) => {
          state.bus.invoke(
            {
              destination: target.owner,
              path: PATH,
              interface: SERVICE,
              member: 'Notify',
              signature: 'susssasa{sv}i',
              body: [
                'Hermes',
                0,
                '',
                options.title,
                options.body,
                actions,
                {
                  urgency: new Variant('y', 1),
                  'desktop-entry': new Variant('s', 'hermes'),
                  'suppress-sound': new Variant('b', options.silent),
                },
                -1,
              ],
            },
            bounded(abort.signal),
            (error, id: number) => {
              if (error) return reject(error)
              if (state.generation !== target.generation)
                return reject(new Error('the notification service changed'))
              if (!Number.isInteger(id) || id <= 0)
                return reject(new Error(`Notify answered id ${String(id)}`))
              delivered = { state, owner: target.owner, id }
              state.live.set(`${target.owner}:${id}`, {
                owner: target.owner,
                receive: (member, value) => {
                  if (member === 'ActionInvoked' && typeof value === 'string') {
                    if (value === 'default') toast.emit('click')
                    else if (/^\d+$/.test(value) && Number(value) < options.actions.length)
                      toast.emit('action', Number(value))
                    else return
                    close()
                  } else if (member === 'NotificationClosed' || member === 'failed') {
                    release()
                    if (member === 'failed') toast.emit('failed')
                    else toast.emit('close')
                  }
                },
              })
              resolve(true)
            },
          )
        })
      } catch {
        // A failure of the service that is still current cools down; one against a service that has
        // since been replaced says nothing about the new one.
        if (addressed === null || addressed.state.generation === addressed.generation)
          retryAfter = Date.now() + cooldownMs
        release()
        toast.emit('failed')
        return false
      } finally {
        clearTimeout(timer)
        pending--
      }
    }

    return Object.assign(toast, { show, close })
  }

  async function available(): Promise<boolean> {
    const abort = new AbortController()
    const timer = setTimeout(() => abort.abort(), timeoutMs)
    try {
      const state = connect()
      await state.ready
      const owned = await state.bus.invokeDbus<boolean>(
        { member: 'NameHasOwner', signature: 's', body: [SERVICE] },
        bounded(abort.signal),
      )
      if (owned) return true
      const names = await state.bus.invokeDbus<string[]>(
        { member: 'ListActivatableNames' },
        bounded(abort.signal),
      )
      return Array.isArray(names) && names.includes(SERVICE)
    } catch {
      return false
    } finally {
      clearTimeout(timer)
    }
  }

  return {
    create,
    available,
    dispose: () => connection?.bus.connection.stream.destroy(),
  }
}
