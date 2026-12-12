import { setTimeout as pause } from 'node:timers/promises'
import { WireClient } from '@hermes/wire'
import { connect } from '@stencil-hq/tern'
import { attach } from './connect'
import { launch } from './launch'
import { Pane } from './pane'
import { view } from './presentation'

const NO_TSP = 75

async function main() {
  const terminal = await connect({ app: 'hermes', features: ['edit', 'undo', 'send'] })
  if (!terminal) return NO_TSP
  const abort = new AbortController()
  const { signal } = abort
  const surface = terminal.open({ id: 'hermes', mode: 'inline', role: 'omp.session', title: 'hermes' })
  const spec = launch(process.env)
  let retrying = false
  const client = new WireClient({
    client: 'hermes-tern',
    onError: error => app.report(error),
    onDisconnect: () => {
      if (retrying || app.closed || signal.aborted) return
      app.online = false
      app.draw()
      void reconnect()
    },
  })
  let scheduled = false
  const app: Pane = new Pane(
    client,
    spec,
    () => {
      if (scheduled || signal.aborted || app.closed) return
      scheduled = true
      setImmediate(() => {
        scheduled = false
        if (!signal.aborted && !app.closed) surface.render(view(app))
      })
    },
    () => {
      void terminal.close()
    },
    css => surface.stylesheet('hermes-theme', css),
  )

  async function reconnect(delay = 250): Promise<void> {
    retrying = true
    await pause(delay, undefined, { signal }).catch(() => undefined)
    if (signal.aborted || app.closed) return
    try {
      await attach(client, spec, signal)
      if (signal.aborted) return
      await app.reconnected()
      retrying = false
    } catch (error) {
      app.report(error)
      return reconnect(Math.min(10_000, delay * 2))
    }
  }

  const refresh = setInterval(() => {
    void app.chat.activity.tick(app).catch((error: unknown) => app.report(error))
  }, 2500)
  try {
    app.draw()
    await attach(client, spec, signal)
    await app.start()
    for await (const input of terminal) {
      if (input.type === 'key') await app.key(input.key)
      else if (input.event.ev === 'error') app.report(input.event.msg)
    }
    return 0
  } finally {
    clearInterval(refresh)
    abort.abort()
    client.detach()
    await terminal.close()
  }
}

try {
  process.exitCode = await main()
} catch (error) {
  process.stderr.write(
    'hermes tern: ' + (error instanceof Error ? error.message : 'connection failed') + '\n',
  )
  process.exitCode = 1
}
