/**
 * Settings, Providers, Local Models in the real app on the real backend. Hugging Face is a local
 * stand-in (`HF_ENDPOINT`): a search finds a repository, its build downloads with live progress,
 * pauses mid-file and resumes from the bytes it kept, lands in the machine's models directory as a
 * model "Added by you", is still there after a relaunch, and is deleted from disk.
 */
import { expect, test } from 'bun:test'
import { existsSync, statSync } from 'node:fs'
import { createServer, type ServerResponse } from 'node:http'
import type { AddressInfo } from 'node:net'
import { join } from 'node:path'

import { World, type AppWindow } from './world'

const MODEL = new Uint8Array(3 * 1024 * 1024).map((_, i) => i % 251)
const FIRST = 256 * 1024

interface HubStandIn {
  readonly url: string
  readonly ranges: string[]
  /** Resolves when the first response has sent its first bytes and is holding the rest. */
  readonly holding: Promise<void>
  release(): void
  stop(): void
}

const json = (response: ServerResponse, value: unknown): void => {
  const body = JSON.stringify(value)
  response.writeHead(200, { 'content-type': 'application/json', 'content-length': Buffer.byteLength(body) })
  response.end(body)
}

const hub = async (): Promise<HubStandIn> => {
  const ranges: string[] = []
  const gate = Promise.withResolvers<void>()
  const holding = Promise.withResolvers<void>()
  let first = true
  const server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://127.0.0.1')
    if (url.pathname === '/api/models' && url.searchParams.get('filter') === 'gguf') {
      json(response, [
        { id: 'tests/small-gguf', downloads: 4321, likes: 12, lastModified: '2026-11-30', gated: false },
      ])
      return
    }
    if (url.pathname === '/api/models/tests/small-gguf/tree/main') {
      json(response, [
        { path: 'Small-Q4_K_M.gguf', size: MODEL.length },
        { path: 'mmproj-F16.gguf', size: 10 },
      ])
      return
    }
    if (url.pathname !== '/tests/small-gguf/resolve/main/Small-Q4_K_M.gguf') {
      response.writeHead(404, { 'content-length': 0 })
      response.end()
      return
    }
    const range = request.headers.range ?? ''
    ranges.push(range)
    const start = range ? Number(range.replace('bytes=', '').replace('-', '')) : 0
    const body = MODEL.subarray(start)
    response.writeHead(start ? 206 : 200, {
      'content-length': body.length,
      'content-type': 'application/octet-stream',
    })
    if (!first) {
      response.end(body)
      return
    }
    // The first response sends a little, holds until the test lets it go, then sends a little more
    // and stops short: the pause has been asked for by then, so the client keeps what it has.
    first = false
    response.write(body.subarray(0, FIRST))
    holding.resolve()
    void gate.promise.then(() => {
      // End the connection after the bytes are on the wire (a FIN), not with a reset: a reset can
      // drop bytes still in the socket's buffer, and the resume offset would depend on timing.
      response.write(body.subarray(FIRST, FIRST + 64 * 1024), () => response.socket?.end())
      return undefined
    })
  })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  const address = server.address() as AddressInfo
  return {
    url: `http://127.0.0.1:${address.port}`,
    ranges,
    holding: holding.promise,
    release: () => gate.resolve(),
    stop: () => {
      server.closeAllConnections()
      server.close()
    },
  }
}

const visit = async (window: AppWindow, path: string, ready: string, what: string): Promise<void> => {
  await window.eval(`location.hash = ${JSON.stringify('#/' + path)}`)
  await window.waitFor(ready, what)
}

const buttonNamed = (name: string, within = 'document'): string =>
  `[...${within}.querySelectorAll('button')].find(b => b.innerText.trim() === ${JSON.stringify(name)} || b.getAttribute('aria-label') === ${JSON.stringify(name)})`

const clickButton = async (window: AppWindow, name: string, within = 'document'): Promise<void> => {
  const ok = await window.eval<boolean>(
    `(() => { const b = ${buttonNamed(name, within)}; if (!b || b.disabled) return false; b.click(); return true })()`,
  )
  if (!ok) throw new Error(`no enabled button ${name}`)
}

const openLocalModels = async (window: AppWindow): Promise<void> => {
  await visit(
    window,
    'settings?tab=providers&pview=local',
    `!!document.querySelector('[data-local-quickstart]') || [...document.querySelectorAll('h3')].some(h => h.innerText === 'Find more models')`,
    'the Local Models page',
  )
  // A machine with an automatic recommendation leads with the setup hero; "Let me choose" opens the page.
  if (await window.eval<boolean>(`!!document.querySelector('[data-local-quickstart]')`)) {
    expect(await window.eval<boolean>(`!!(${buttonNamed('Set up for me')})`)).toBe(true)
    await clickButton(window, 'Let me choose')
    await window.waitFor(
      `[...document.querySelectorAll('h3')].some(h => h.innerText === 'Find more models')`,
      'the full Local Models page',
    )
  }
}

const sideloadedRow = `[...document.querySelectorAll('[data-slot=settings-row]')].find(r => r.innerText.includes('Small-Q4_K_M') && r.innerText.includes('Added by you'))`

test('local models: browse, download with pause and resume, keep across a relaunch, delete', async () => {
  const stand = await hub()
  const world = await World.create([])
  try {
    const env = { HOME: world.dir, HF_ENDPOINT: stand.url }
    const window = await world.launch({ env })
    await openLocalModels(window)
    const page = await window.eval<string>('document.body.innerText')
    for (const text of [
      'Local runtime',
      'Install the local runtime',
      'This machine',
      'Models',
      'Qwen3.8 27B',
    ]) {
      expect(page).toContain(text)
    }
    await window.eval(`document.querySelector('#local-model-browse input').focus()`)
    await window.type('small')
    await window.waitFor(`!!document.querySelector('[data-repo="tests/small-gguf"]')`, 'the search hit')
    expect(await window.text('[data-repo="tests/small-gguf"]')).toContain('4,321 downloads')
    await clickButton(window, 'Show files', `document.querySelector('[data-repo="tests/small-gguf"]')`)
    await window.waitFor(`!!document.querySelector('[data-file-group="Q4_K_M"]')`, 'the file group')
    expect(await window.eval<number>(`document.querySelectorAll('[data-file-group]').length`)).toBe(1)
    await clickButton(window, 'Download Q4_K_M')
    await stand.holding
    const tile = `document.querySelector('[data-file-group="Q4_K_M"]')`
    await window.waitFor(
      `${tile}?.querySelector('[role=progressbar]')?.getAttribute('aria-valuenow') === '8'`,
      'live progress',
    )
    expect(await window.text('[data-file-group="Q4_K_M"]')).toContain('Downloading')
    await clickButton(window, 'Pause', tile)
    stand.release()
    await window.waitFor(
      `${tile}?.innerText.includes('Paused') && !!(${buttonNamed('Resume', tile)})`,
      'the paused download',
    )
    await clickButton(window, 'Resume', tile)
    await window.waitFor(`!!(${sideloadedRow})`, 'the downloaded model in the list')
    expect(stand.ranges).toEqual(['', `bytes=${FIRST + 64 * 1024}-`])
    const file = join(world.home, 'models', 'Small-Q4_K_M.gguf')
    expect(statSync(file).size).toBe(MODEL.length)
    window.close()
    window.process?.kill('SIGKILL')

    const next = await world.launch({ env })
    await openLocalModels(next)
    await next.waitFor(`!!(${sideloadedRow})`, 'the model after a relaunch')
    await clickButton(next, 'Delete model', sideloadedRow)
    await next.waitFor(
      `!!document.querySelector('.app-dialog-button[data-variant="danger"]')`,
      'the delete confirmation',
    )
    expect(await next.eval<string>('document.body.innerText')).toContain('Delete Small-Q4_K_M from disk?')
    await next.click('.app-dialog-button[data-variant="danger"]')
    await next.waitFor(`!(${sideloadedRow})`, 'the deleted model gone from the list')
    expect(existsSync(file)).toBe(false)
    next.close()
  } finally {
    world.close()
    stand.stop()
  }
}, 180_000)
