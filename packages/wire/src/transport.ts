// Two transports: a WebSocket (desktop, dashboard) and newline-delimited JSON over any pair of
// streams (a child process's stdio, for the terminal UI).

import type { Transport } from './client'

/** The subprotocol the server requires; the token travels as a second subprotocol. */
export const SUBPROTOCOL = 'hermes.wire.v1'

export function tokenProtocol(token: string): string {
  return `hermes.token.${token}`
}

/** Wrap an open standard `WebSocket` (browser, Electron renderer, Node 22+). */
export function webSocketTransport(socket: WebSocket): Transport {
  return {
    send: (text) => socket.send(text),
    listen(onMessage, onClose) {
      socket.addEventListener('message', (event) => onMessage(String(event.data)))
      socket.addEventListener('close', (event) => onClose(event.reason || `closed (${event.code})`))
    },
    close: () => socket.close(),
  }
}

/** Open a WebSocket to `url` with the token and resolve once it is open. */
export function dialWebSocket(url: string, token: string): Promise<Transport> {
  return new Promise((resolve, reject) => {
    const socket = new WebSocket(url, [SUBPROTOCOL, tokenProtocol(token)])
    socket.addEventListener('open', () => resolve(webSocketTransport(socket)), { once: true })
    socket.addEventListener('error', () => reject(new Error(`cannot connect to ${url}`)), { once: true })
  })
}

/**
 * Newline-delimited JSON over a byte stream pair. `write` sends one chunk; feed received
 * chunks to the returned `push`, and call `end` when the stream closes.
 */
const ignore = (): void => {}

export function lineTransport(write: (chunk: string) => void, close: () => void = ignore) {
  let buffer = ''
  let onMessage: (text: string) => void = ignore
  let onClose: (reason: string) => void = ignore
  const transport: Transport = {
    send: (text) => write(`${text}\n`),
    listen(message, closed) {
      onMessage = message
      onClose = closed
    },
    close,
  }
  return {
    transport,
    push: (chunk: string): void => {
      buffer += chunk
      let newline = buffer.indexOf('\n')
      while (newline >= 0) {
        const line = buffer.slice(0, newline).trim()
        buffer = buffer.slice(newline + 1)
        if (line) onMessage(line)
        newline = buffer.indexOf('\n')
      }
    },
    end: (reason = 'stream ended'): void => {
      onClose(reason)
    },
  }
}
