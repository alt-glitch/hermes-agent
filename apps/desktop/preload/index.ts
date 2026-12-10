/**
 * The preload bridge: `window.hermes`, built from the channel table and nothing else.
 *
 * It runs sandboxed, so it only forwards: names outside the table are refused here, and main
 * parses every parameter again because a compromised renderer could skip this file.
 */

import { contextBridge, ipcRenderer, webUtils } from 'electron'
import type { IpcRendererEvent } from 'electron'
import { channels, wireName } from '@hermes/desktop-ipc'
import type { BootFacts, Bridge, ChannelName } from '@hermes/desktop-ipc'
import { BOOT_ARG } from './boot-arg.ts'

const kindOf = (channel: string): string | undefined =>
  Object.hasOwn(channels, channel) ? channels[channel as ChannelName].kind : undefined

const require = (channel: string, kind: string): string => {
  if (kindOf(channel) !== kind) throw new TypeError(`hermes: ${channel} is not a ${kind} channel`)
  return wireName(channel as ChannelName)
}

const readBootFacts = (): BootFacts => {
  const arg = process.argv.find(value => value.startsWith(BOOT_ARG))
  if (arg === undefined) throw new Error('hermes: the window was opened without boot facts')
  return JSON.parse(decodeURIComponent(arg.slice(BOOT_ARG.length))) as BootFacts
}

const bridge: Bridge = {
  boot: readBootFacts(),
  invoke: (channel, ...args) => ipcRenderer.invoke(require(channel, 'invoke'), args[0]),
  send: (channel, ...args) => ipcRenderer.send(require(channel, 'send'), args[0]),
  on: (channel, listener) => {
    const name = require(channel, 'push')
    const forward = (_event: IpcRendererEvent, payload: unknown): void => listener(payload as never)
    ipcRenderer.on(name, forward)
    return () => {
      ipcRenderer.removeListener(name, forward)
    }
  },
  pathForFile: file => webUtils.getPathForFile(file as File),
}

contextBridge.exposeInMainWorld('hermes', bridge)
