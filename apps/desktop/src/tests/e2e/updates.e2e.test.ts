/** Serve a real updater manifest and an inert, checksummed payload from the
 * test's loopback server. Stop at "Restart to update" without installing. */
import { afterEach, expect, test } from 'bun:test'
import { createHash } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { guard } from './conversation.e2e.test'
import { World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: update panel retries the local feed and stages a checksummed download`, async () => {
    const w = await World.create([])
    world = w
    const payload = 'Hermes desktop test fixture. This file is not executable.'
    const sha512 = createHash('sha512').update(payload).digest('base64')
    const file = 'Hermes-9.9.9-linux-x86_64.AppImage'
    const manifest = [
      'version: 9.9.9',
      'files:',
      '  - url: ' + file,
      '    sha512: ' + sha512,
      '    size: ' + payload.length,
      'path: ' + file,
      'sha512: ' + sha512,
      "releaseDate: '2026-12-01T00:00:00.000Z'",
      "releaseNotes: 'Local update notes.'",
    ].join('\n')
    let offline = true
    const requests: string[] = []
    const feed = Bun.serve({
      hostname: '127.0.0.1',
      port: 0,
      fetch(request) {
        const path = new URL(request.url).pathname
        requests.push(path)
        if (offline) return new Response('Unavailable', { status: 503 })
        if (path.endsWith('stable-linux.yml')) return new Response(manifest)
        if (path.endsWith(file))
          return new Response(payload, { headers: { 'Content-Length': String(payload.length) } })
        return new Response('Not found', { status: 404 })
      },
    })
    const cache = join(w.dir, 'cache')
    try {
      const main = pathToFileURL(join(import.meta.dir, '../../../dist/main.js')).href
      writeFileSync(
        join(w.dir, 'package.json'),
        JSON.stringify({ version: '0.0.0', name: 'desktop-update-test', main: 'app.mjs' }),
      )
      writeFileSync(join(w.dir, 'app.mjs'), 'await import(' + JSON.stringify(main) + ')')
      writeFileSync(join(w.dir, 'dev-app-update.yml'), 'updaterCacheDirName: local-update\n')
      const app = await w.launch({
        entry: w.dir,
        prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
        env: {
          APPIMAGE: join(w.dir, 'local.AppImage'),
          HERMES_DESKTOP_UPDATE_FEED: 'http://127.0.0.1:' + feed.port + '/releases/linux/stable/',
          XDG_CACHE_HOME: cache,
        },
      })
      await guard(w, app, 'updates-' + shell, async () => {
        const version = 'button[aria-label="Updates"]'
        await app.waitFor(
          "document.querySelector('" + version + "')?.dataset.updateState==='idle'",
          'desktop updater attached',
        )
        await app.click(version)
        const prepare = '.update-prestage input'
        const checked = 'document.querySelector(".update-prestage input:enabled")?.checked'
        await app.waitFor(checked + '===true', 'background staging enabled')
        await app.click(prepare)
        await app.waitFor(checked + '===false', 'disabled background staging')
        const action = '.update-panel button[data-variant="primary"]'
        await app.click(action)
        await app.waitFor("!!document.querySelector('.update-panel [role=alert]')", 'server failure')
        expect(
          await app.eval("document.querySelector('.update-panel [role=alert]').textContent.length"),
        ).toBeGreaterThan(0)
        offline = false
        await app.click(prepare)
        await app.waitFor(checked + '===true', 'enabled background staging')
        await app.click(action)
        await app.waitFor(
          "document.querySelector('.update-panel')?.dataset.state==='ready'",
          'download verified and ready',
        )
        expect(await app.eval("document.querySelector('.update-panel').textContent")).toContain('9.9.9')
        expect(await app.eval(`document.querySelector('${action}').textContent`)).toBe('Restart to update')
        expect(requests).toContain('/releases/linux/stable/' + file)
        expect(readFileSync(join(cache, 'local-update', 'pending', file), 'utf8')).toBe(payload)
        await app.press('Escape')
        await app.waitFor("!document.querySelector('.update-panel')", 'closed updates')
        await app.click(version)
        await app.waitFor(
          "document.querySelector('.update-panel')?.dataset.state==='ready'",
          'staged state retained',
        )
      })
    } finally {
      void feed.stop(true)
    }
  }, 120_000)
}
