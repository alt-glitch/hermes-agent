/**
 * The channel table is the only place a channel is declared: every invoke and send channel gets
 * a main handler and a validator, every channel is reachable through the preload bridge, and the
 * validators accept exactly what they describe.
 *
 * Bug class D-IPC (desktop-electron survey §2, §7.2): `main` had 261 hand-wired channels with no
 * contract, and `getSyncStatus` was handled in main and typed in the renderer but never bridged in
 * the preload, so its card always read `undefined`. Here a channel missing from any side fails.
 */

import { describe, expect, mock, test } from 'bun:test'
import fc from 'fast-check'
import { bootArgument, channels, readBootFacts, wireName } from '@hermes/desktop-ipc'
import type { BootFacts, Caller, ChannelName, Handlers } from '@hermes/desktop-ipc'
import { registerHandlers } from '../../main/ipc.ts'
import type { Logger } from '../../main/log.ts'
import { invalid, valid } from './arbitrary.ts'

const silent: Logger = { debug() {}, info() {}, warn() {}, error() {}, flush() {} }
const names = Object.keys(channels) as ChannelName[]
const inbound = names.filter(name => channels[name].kind !== 'push')

/** Electron's ipcMain, recorded: we test our registration, not Electron. */
function recordingIpcMain() {
  const handles = new Map<string, (event: unknown, raw: unknown) => unknown>()
  const ons = new Map<string, (event: unknown, raw: unknown) => void>()
  const ipcMain = {
    handle: (name: string, fn: (event: unknown, raw: unknown) => unknown) => void handles.set(name, fn),
    on: (name: string, fn: (event: unknown, raw: unknown) => void) => void ons.set(name, fn),
    removeHandler: (name: string) => void handles.delete(name),
    removeAllListeners: (name: string) => void ons.delete(name),
  }
  return { ipcMain: ipcMain as never, handles, ons }
}

function echoHandlers(calls: { channel: string; params: unknown; caller: Caller }[]): Handlers {
  return Object.fromEntries(
    inbound.map(channel => [
      channel,
      (params: unknown, caller: Caller) => void calls.push({ channel, params, caller }),
    ]),
  ) as unknown as Handlers
}

describe('channel table', () => {
  test('main registers exactly the invoke and send channels, and removes them again', () => {
    const { ipcMain, handles, ons } = recordingIpcMain()
    const dispose = registerHandlers(ipcMain, echoHandlers([]), () => ({ windowId: 1 }), silent)
    const invokes = names.filter(name => channels[name].kind === 'invoke').map(wireName)
    const sends = names.filter(name => channels[name].kind === 'send').map(wireName)
    expect([...handles.keys()].toSorted()).toEqual(invokes.toSorted())
    expect([...ons.keys()].toSorted()).toEqual(sends.toSorted())
    dispose()
    expect(handles.size + ons.size).toBe(0)
  })

  test('a handler map missing a channel is refused at registration', () => {
    const { ipcMain } = recordingIpcMain()
    for (const missing of inbound) {
      const { [missing]: _dropped, ...rest } = echoHandlers([]) as unknown as Record<string, unknown>
      expect(() => registerHandlers(ipcMain, rest as unknown as Handlers, () => null, silent)).toThrow(
        missing,
      )
    }
  })

  test('every inbound channel accepts what its schema describes, unchanged, and refuses near misses', () => {
    for (const channel of inbound) {
      const definition = channels[channel]
      if (definition.kind === 'push') continue
      fc.assert(
        fc.property(valid(definition.params.node), value => {
          const parsed: unknown = definition.params.parse(value)
          expect(parsed).toEqual({ ok: true, value })
        }),
        { numRuns: 60 },
      )
      fc.assert(
        fc.property(invalid(definition.params.node), value => {
          expect(definition.params.parse(value).ok).toBe(false)
        }),
        { numRuns: 60 },
      )
    }
  })

  test('main only hands a handler parsed parameters from a trusted sender', async () => {
    for (const channel of inbound) {
      const definition = channels[channel]
      if (definition.kind === 'push') continue
      await fc.assert(
        fc.asyncProperty(
          fc.oneof(valid(definition.params.node), invalid(definition.params.node)),
          fc.boolean(),
          async (raw, trusted) => {
            const { ipcMain, handles, ons } = recordingIpcMain()
            const calls: { channel: string; params: unknown; caller: Caller }[] = []
            registerHandlers(ipcMain, echoHandlers(calls), () => (trusted ? { windowId: 7 } : null), silent)
            const name = wireName(channel)
            const accepted = trusted && definition.params.parse(raw).ok
            if (definition.kind === 'invoke') {
              const outcome = Promise.resolve().then(() => handles.get(name)?.({}, raw))
              if (accepted) await outcome
              else await expect(outcome).rejects.toThrow()
            } else {
              ons.get(name)?.({}, raw)
            }
            expect(calls.length).toBe(accepted ? 1 : 0)
            if (accepted) expect(calls[0]).toEqual({ channel, params: raw, caller: { windowId: 7 } })
          },
        ),
        { numRuns: 30 },
      )
    }
  })
})

const FACTS: BootFacts = {
  window: {
    kind: 'hud',
    sessionId: null,
    profile: null,
    windowing: { clickThrough: true, drag: 'main', cursorFeed: false },
  },
  platform: 'linux',
  arch: 'x64',
  version: '0.0.0',
  packaged: false,
  locale: 'en-US',
  dark: false,
  titleBar: 'custom',
  flags: { local: false, freshInstall: false },
  translucency: {
    supported: false,
    glass: false,
    state: { intensity: 0, fade: 0, mode: 'clear', material: 'under-window', scope: 'sidebar' },
  },
}

describe('boot facts', () => {
  test('what main writes, the preload reads back whole; a damaged argument is refused, not half-read', () => {
    const read = readBootFacts(['electron', bootArgument(FACTS)])
    expect(read).toEqual({ ok: true, value: FACTS })
    const { translucency: _dropped, ...withoutOptional } = FACTS
    expect(readBootFacts([bootArgument(withoutOptional)])).toEqual({ ok: true, value: withoutOptional })
    expect(readBootFacts(['--hermes-boot=%7B']).ok).toBe(false)
    expect(readBootFacts([bootArgument({ ...FACTS, platform: 'beos' as 'linux' })]).ok).toBe(false)
    expect(readBootFacts([]).ok).toBe(false)
  })
})

describe('preload bridge', () => {
  test('binds every channel of the table under its own direction, and nothing else', async () => {
    const sent: { via: string; name: string; payload: unknown }[] = []
    const listeners = new Map<string, (event: unknown, payload: unknown) => void>()
    let exposed: Record<string, unknown> = {}
    void mock.module('electron', () => ({
      contextBridge: { exposeInMainWorld: (_key: string, api: Record<string, unknown>) => (exposed = api) },
      ipcRenderer: {
        invoke: async (name: string, payload: unknown) => void sent.push({ via: 'invoke', name, payload }),
        send: (name: string, payload: unknown) => void sent.push({ via: 'send', name, payload }),
        on: (name: string, fn: (event: unknown, payload: unknown) => void) => void listeners.set(name, fn),
        removeListener: (name: string) => void listeners.delete(name),
      },
      webUtils: { getPathForFile: () => '' },
    }))
    process.argv.push(bootArgument(FACTS))
    await import('../../preload/index.ts')
    const bridge = exposed as {
      invoke: (c: string, p?: unknown) => Promise<unknown>
      send: (c: string, p?: unknown) => void
      on: (c: string, l: (p: unknown) => void) => () => void
    }

    for (const channel of names) {
      const { kind } = channels[channel]
      const others = (['invoke', 'send', 'push'] as const).filter(other => other !== kind)
      if (kind === 'invoke') await bridge.invoke(channel, { x: 1 })
      if (kind === 'send') bridge.send(channel, { x: 1 })
      if (kind === 'push') {
        const got: unknown[] = []
        const off = bridge.on(channel, payload => got.push(payload))
        listeners.get(wireName(channel))?.({}, 'payload')
        expect(got).toEqual(['payload'])
        off()
        expect(listeners.has(wireName(channel))).toBe(false)
      } else {
        expect(sent.at(-1)).toEqual({ via: kind, name: wireName(channel), payload: { x: 1 } })
      }
      for (const other of others) {
        const misuse = () =>
          other === 'invoke'
            ? bridge.invoke(channel)
            : other === 'send'
              ? bridge.send(channel)
              : bridge.on(channel, () => {})
        expect(misuse).toThrow(TypeError)
      }
    }
    expect(() => bridge.send('not.a.channel')).toThrow(TypeError)
  })
})
