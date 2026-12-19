/** Private entry point for one opaque iframe. No renderer references cross its
 * boundary. Each plugin has its own module map and its own React instance. */
import * as React from 'react'
import * as JSX from 'react/jsx-runtime'
import { createRoot } from 'react-dom/client'
import { parseJson } from '@hermes/wire'

import { RPC_LIMIT, slotKey, type Instruction, type Load, type Notice, type Slot } from './messages'
import * as sdk from './sdk'
import { createLifetime } from './lifetime'
import { bindHost } from './link'

const moduleUrl = (text: string) => URL.createObjectURL(new Blob([text], { type: 'text/javascript' }))

function importMap() {
  const modules = { react: React, 'react/jsx-runtime': JSX, '@hermes/plugin-sdk': sdk }
  Object.defineProperty(globalThis, '__hermesModules', { value: modules })
  const imports: Record<string, string> = {}
  for (const [name, exports] of Object.entries(modules)) {
    const root = 'globalThis.__hermesModules[' + JSON.stringify(name) + ']'
    const keys = Object.keys(exports).filter(
      key => /^[A-Za-z_$][A-Za-z0-9_$]*$/.test(key) && key !== 'default',
    )
    imports[name] = moduleUrl('export default ' + root + ';export const {' + keys.join(',') + '}=' + root)
  }
  const script = document.createElement('script')
  script.type = 'importmap'
  script.textContent = JSON.stringify({ imports })
  document.head.appendChild(script)
}

function valid(value: unknown): value is sdk.HermesPlugin {
  return (
    typeof value === 'object' &&
    value !== null &&
    'id' in value &&
    typeof value.id === 'string' &&
    'name' in value &&
    typeof value.name === 'string' &&
    'register' in value &&
    typeof value.register === 'function'
  )
}

function storage(values: string | null, write: (values: string) => void): sdk.PluginContext['storage'] {
  const saved = parseJson(values ?? '{}')
  const data = new Map<string, unknown>(
    saved && typeof saved === 'object' && !Array.isArray(saved) ? Object.entries(saved) : [],
  )
  const save = () => write(JSON.stringify(Object.fromEntries(data)))
  return {
    get: (key, fallback) => (data.has(key) ? data.get(key) : fallback),
    set: (key, value) => {
      data.set(key, value)
      save()
    },
    remove: key => {
      data.delete(key)
      save()
    },
  }
}

type Item = Slot & ({ render: React.ComponentType } | { run: () => void | Promise<void> })

async function load({ id, source, values }: Load, port: MessagePort) {
  const send = (message: Notice) => port.postMessage(message)
  bindHost(send)
  const fail = (error: unknown) =>
    send({
      kind: 'failure',
      message: (error instanceof Error ? error.message : String(error)).slice(0, 1000),
    })
  const lifetime = createLifetime(fail)
  const root = createRoot(document.body, { onUncaughtError: fail })
  const items = new Map<string, Item>()
  let name = ''
  let pendingStorage: string | null = null
  const publish = () => {
    if (name)
      send({
        kind: 'ready',
        name,
        slots: [...items.values()].map(({ id: key, title, kind }) => ({ id: key, title, kind })),
      })
  }
  const add = (item: Item) => {
    const key = slotKey(item.kind, item.id)
    if (items.has(key)) throw new Error('Duplicate contribution ' + item.id)
    items.set(key, item)
    publish()
    return () => {
      items.delete(key)
      publish()
    }
  }
  const events = new Map<string, Set<(event: sdk.HostEvent) => void>>()
  const calls = new Map<number, { resolve(value: unknown): void; reject(error: Error): void }>()
  let nextCall = 0
  const rpc = (method: string, params: unknown, timeoutMs = 30_000): Promise<unknown> => {
    const text = JSON.stringify(params ?? {})
    if (text.length > RPC_LIMIT)
      return Promise.reject(new Error('The call is larger than this Desktop sends.'))
    const call = nextCall++
    return new Promise((resolve, reject) => {
      const stop = context.setTimeout(() => {
        calls.delete(call)
        reject(new Error(method + ' did not answer in time.'))
      }, timeoutMs)
      calls.set(call, {
        resolve: value => {
          stop()
          resolve(value)
        },
        reject: error => {
          stop()
          reject(error)
        },
      })
      send({ kind: 'rpc', call, method: method.slice(0, 128), params: text })
    })
  }
  const directives = new Set<string>()
  const register = (item: sdk.Contribution) => {
    switch (item.area) {
      case 'routes':
        return add({
          kind: 'route',
          id: item.id,
          title: item.data.label || item.data.path,
          render: item.render,
        })
      case 'statusBar.left':
      case 'statusBar.right':
        return add({ kind: 'status', id: item.id, title: item.id, render: item.render })
      case 'palette':
        return add({ kind: 'command', id: item.id, title: item.data.label, run: item.data.run })
      case 'transcript.directive':
        // Kept, not drawn yet: older transcripts show the directive line as text, as before.
        directives.add(item.id)
        return () => {
          directives.delete(item.id)
        }
      default:
        throw new Error('Unsupported contribution area. Use routes, statusBar or palette.')
    }
  }

  const context: sdk.PluginContext = {
    id,
    source: 'plugin:' + id,
    ...lifetime.resources,
    register,
    registerMany: additions => {
      const off = additions.map(register)
      return () => off.forEach(fn => fn())
    },
    onEvent: (type, listener) => {
      const listeners = events.get(type) ?? new Set()
      events.set(type, listeners.add(listener))
      const release = () => listeners.delete(listener)
      context.onDispose(release)
      return release
    },
    rpc: (method, params, options) => rpc(method, params, options?.timeoutMs),
    rest: path =>
      Promise.reject(
        new Error(
          'This version of Hermes Desktop does not serve plugin REST routes (' + path.slice(0, 120) + ').',
        ),
      ),
    os: {
      revealPath: () => Promise.resolve(false),
      writeClipboard: () => Promise.resolve(false),
    },
    registerSettingsPage: page => {
      const off = [page, ...(page.children ?? [])].map(item =>
        add({ kind: 'settings', id: item.id, title: item.title, render: item.render }),
      )
      return () => off.forEach(fn => fn())
    },
    // Failed setup must leave the previous working settings intact. Reads
    // still see all staged writes during an async registration.
    storage: storage(values, next => {
      if (name) send({ kind: 'save', values: next })
      else pendingStorage = next
    }),
  }
  window.addEventListener('error', event => fail(event.message))
  window.addEventListener('unhandledrejection', event => fail(event.reason))
  port.addEventListener('message', ({ data }: MessageEvent<Instruction>) => {
    if (data.kind === 'rpc') {
      const waiting = calls.get(data.call)
      calls.delete(data.call)
      if (data.ok) waiting?.resolve(parseJson(data.result))
      else waiting?.reject(new Error(data.error))
      return
    }
    if (data.kind === 'event') {
      const event: sdk.HostEvent = {
        type: data.type,
        payload: parseJson(data.payload),
        session_id: data.session,
      }
      // One listener's failure is the plugin's (the frame's error handler), never the next listener's.
      for (const listener of events.get(data.type) ?? []) queueMicrotask(() => listener(event))
      return
    }
    if (data.kind === 'dispose') {
      for (const waiting of calls.values()) waiting.reject(new Error('The plugin was unloaded.'))
      calls.clear()
      context.onDispose(() => root.unmount())
      lifetime.dispose()
      port.postMessage('disposed')
      port.close()
      return
    }
    if (data.kind === 'gateway') {
      sdk.gateway.set(data.state)
      return
    }
    if (data.kind === 'show' && !data.id) {
      root.render(null)
      return
    }
    const item = items.get(data.id)
    if (!item) return
    if (data.kind === 'run' && 'run' in item) void Promise.resolve(item.run()).catch(fail)
    if (data.kind === 'show' && 'render' in item) {
      document.body.className = item.kind
      root.render(React.createElement(item.render, { key: data.id }))
    }
  })
  port.start()
  try {
    importMap()
    const url = moduleUrl(source)
    const module: unknown = await import(/* @vite-ignore */ url)
    URL.revokeObjectURL(url)
    if (!module || typeof module !== 'object' || !('default' in module) || !valid(module.default))
      throw new Error('Export a default plugin with id, name and register(ctx).')
    const plugin = module.default
    if (plugin.id !== id) throw new Error('Plugin ID does not match its folder name.')
    await plugin.register(context)
    if (!plugin.name.trim() || (!items.size && !directives.size))
      throw new Error('A plugin needs a name and at least one supported contribution.')
    name = plugin.name
    publish()
    if (pendingStorage !== null) send({ kind: 'save', values: pendingStorage })
  } catch (error) {
    fail(error)
  }
}

window.addEventListener(
  'message',
  (event: MessageEvent<Load>) => {
    const port = event.ports[0]
    if (event.source === parent && port) void load(event.data, port)
  },
  { once: true },
)
