/**
 * The preload bridge: `window.hermes`, built from the channel table and nothing else.
 *
 * It runs sandboxed, so it only forwards: names outside the table are refused here, and main
 * parses every parameter again because a compromised renderer could skip this file.
 */

import { contextBridge, ipcRenderer, webUtils } from 'electron'
import type { IpcRendererEvent } from 'electron'
import { channels, isChannelName, readBootFacts, wireName } from '@hermes/desktop-ipc'
import type { BootFacts, Bridge } from '@hermes/desktop-ipc'

const require = (channel: string, kind: 'invoke' | 'send' | 'push'): string => {
  if (!isChannelName(channel) || channels[channel].kind !== kind) {
    throw new TypeError(`hermes: ${channel} is not a ${kind} channel`)
  }
  return wireName(channel)
}

const boot = (): BootFacts => {
  const facts = readBootFacts(process.argv)
  if (!facts.ok) throw new Error(`hermes: ${facts.error}`)
  return facts.value
}

const bridge: Bridge = {
  boot: boot(),
  invoke: (channel, ...args) => ipcRenderer.invoke(require(channel, 'invoke'), args[0]),
  send: (channel, ...args) => ipcRenderer.send(require(channel, 'send'), args[0]),
  on: (channel, listener) => {
    const name = require(channel, 'push')
    // oxlint-disable-next-line typescript/consistent-type-assertions -- SAFETY: main sends `channel`'s payload type, checked where it is built (`push` in main/ipc.ts); payloads main builds are not parsed again (plans/types-ts.md, judgement 1).
    const forward = (_event: IpcRendererEvent, payload: unknown): void => listener(payload as never)
    ipcRenderer.on(name, forward)
    return () => {
      ipcRenderer.removeListener(name, forward)
    }
  },
  pathForFile: file => webUtils.getPathForFile(file),
}

contextBridge.exposeInMainWorld('hermes', bridge)
