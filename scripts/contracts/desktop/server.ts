// The judge's local server: serves a renderer build and, for the `main` target, the fake backend.
//
// One Bun.serve on 127.0.0.1 with a random port. Static files come from `dist`. For `main`:
// - POST /__judge/api        the preload bridge's REST door (`hermesDesktop.api`), answered by MainBackend;
// - GET|PUT /__judge/prefs   the machine's shared UI preferences, kept here so they survive reloads;
// - GET /api/ws              the gateway WebSocket (JSON-RPC 2.0), answered by MainBackend.
// For `new`, when given:
// - GET /__judge/picks       main's random picks for the next capture (main/draws.ts).
// Nothing else is served; the browser blocks every request to any other origin (runner.ts).

import { join, normalize } from 'node:path'

import type { ServerWebSocket } from 'bun'

import type { Frame, MainBackend } from './main/backend'

interface SocketData {
  id: number
  /** The scenario page that dialed (`judge_page` in the socket URL; `first` without one). */
  page: string
}

export interface JudgeServer {
  origin: string
  /**
   * Send frames to the gateway socket that last spoke for `session` in each page (or the first open
   * socket when none did), as main's gateway sends a session's events to every window following it.
   */
  push(frames: Frame[], session: null | string): void
  /** Number of gateway sockets currently open. */
  openSockets(): number
  /** Requests received and not yet answered (REST door and static files). */
  inFlight(): number
  stop(): void
  /** Every RPC request and REST call in arrival order (`REST <method> <path>` for REST). */
  readonly rpcLog: string[]
}

export function startServer(options: {
  dist: string
  backend: MainBackend | null
  prefs?: Record<string, string>
  picks?: () => Record<string, number>
}): JudgeServer {
  const { backend, dist } = options
  const sockets = new Map<number, ServerWebSocket<SocketData>>()
  /** Per stored session, per page: the socket that last spoke for it. */
  const sessionSockets = new Map<string, Map<string, number>>()
  const follow = (session: string, socket: SocketData) => {
    const pages = sessionSockets.get(session) ?? new Map<string, number>()
    pages.set(socket.page, socket.id)
    sessionSockets.set(session, pages)
  }
  const rpcLog: string[] = []
  let nextSocket = 1
  let inFlight = 0
  let prefs: Record<string, string> = { ...(options.prefs ?? {}) }

  const serveFile = async (pathname: string) => {
    const relative = normalize(decodeURIComponent(pathname === '/' ? '/index.html' : pathname))

    if (relative.includes('..')) {
      return new Response('Forbidden', { status: 403 })
    }

    const file = Bun.file(join(dist, relative))

    return (await file.exists()) ? new Response(file) : new Response('Not Found', { status: 404 })
  }

  const server = Bun.serve<SocketData>({
    hostname: '127.0.0.1',
    port: 0,
    async fetch(request, srv) {
      const url = new URL(request.url)

      if (backend && url.pathname === '/api/ws') {
        // The bridge hands out a plain (non-`native_dial`) URL, so the renderer offers no subprotocol
        // and negotiates the legacy session wire (README: "Wire").
        const upgraded = srv.upgrade(request, {
          data: { id: nextSocket++, page: url.searchParams.get('judge_page') ?? 'first' }
        })

        return upgraded ? undefined : new Response('Upgrade failed', { status: 400 })
      }

      inFlight += 1

      try {
        if (backend && url.pathname === '/__judge/api' && request.method === 'POST') {
          const body = (await request.json()) as { method: string; path: string; body: unknown; profile: null | string }
          rpcLog.push(`REST ${body.method} ${body.path}`)

          return Response.json(backend.rest(body))
        }

        if (options.picks && url.pathname === '/__judge/picks') {
          return Response.json(options.picks())
        }

        if (backend && url.pathname === '/__judge/prefs') {
          if (request.method === 'PUT') {
            prefs = (await request.json()) as Record<string, string>
          }

          return Response.json(prefs)
        }

        return await serveFile(url.pathname)
      } finally {
        inFlight -= 1
      }
    },
    websocket: {
      open(ws) {
        sockets.set(ws.data.id, ws)

        if (backend) {
          ws.send(JSON.stringify(backend.readyFrame()))
        }
      },
      close(ws) {
        sockets.delete(ws.data.id)
      },
      message(ws, raw) {
        if (!backend) {
          return
        }

        const frame = JSON.parse(String(raw)) as Frame

        if (typeof frame.method !== 'string') {
          backend.noteServerReply(frame)

          return
        }

        const params = (frame.params ?? {}) as Record<string, unknown>
        rpcLog.push(`${frame.method} ${JSON.stringify(params)}`)
        const answer = backend.rpc(frame.method, params)
        const session = typeof params.session_id === 'string' ? params.session_id : null

        if (session) {
          follow(backend.storedSessionId(session), ws.data)
        }

        const created = (answer.result as { stored_session_id?: string } | undefined)?.stored_session_id

        if (created) {
          follow(created, ws.data)
        }

        if (frame.id !== undefined) {
          ws.send(JSON.stringify({ id: frame.id, jsonrpc: '2.0', ...answer }))
        }
      }
    }
  })

  return {
    inFlight: () => inFlight,
    openSockets: () => sockets.size,
    origin: `http://127.0.0.1:${server.port}`,
    push(frames, session) {
      const following = session
        ? [...(sessionSockets.get(session)?.values() ?? [])].flatMap(id => sockets.get(id) ?? [])
        : []
      const targets = following.length ? following : [...sockets.values()].slice(0, 1)

      for (const target of targets) {
        for (const frame of frames) {
          target.send(JSON.stringify(frame))
        }
      }
    },
    rpcLog,
    stop() {
      server.stop(true)
    }
  }
}
