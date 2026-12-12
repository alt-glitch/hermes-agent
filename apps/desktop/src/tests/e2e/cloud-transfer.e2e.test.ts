/** Real Electron sign-in and full local backup, received by a loopback fixture. */
import { expect, test } from 'bun:test'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { s } from '@hermes/desktop-ipc'
import { startOAuthStandin } from '../../../tests/e2e/fixture/oauth-standin'
import { World } from './world'

for (const shell of ['classic', 'portal'] as const) {
  test(`${shell}: cloud transfer requires consent, sends a private archive and offers undo`, async () => {
    const world = await World.create([{ text: 'unused' }])
    const parts: Buffer[] = []
    const audiences: string[] = []
    let undo = false
    let restored = false
    const target = Bun.serve({
      hostname: '127.0.0.1',
      port: 0,
      async fetch(request) {
        if (request.headers.get('Authorization') !== 'Bearer synthetic-machine')
          return new Response(null, { status: 403 })
        const payload: unknown = request.method === 'POST' ? await request.json() : {}
        if (!s.isRecord(payload)) return new Response(null, { status: 400 })
        switch (new URL(request.url).pathname) {
          case '/api/status':
            return Response.json({ import_keep_host: 1 })
          case '/api/ops/transfer/chunk': {
            const content = payload['data']
            if (typeof content !== 'string') return new Response(null, { status: 400 })
            parts.push(Buffer.from(content, 'base64'))
            return Response.json({ upload_id: 'ticket', received: Buffer.concat(parts).length })
          }
          case '/api/ops/transfer/restore': {
            if (payload['upload_id'] !== 'ticket' || payload['size'] !== Buffer.concat(parts).length)
              return new Response(null, { status: 400 })
            restored = true
            return Response.json({ name: 'import' })
          }
          case '/api/ops/import':
            if (payload['archive'] !== 'synthetic-undo-point' || payload['keep_host'] !== true)
              return new Response(null, { status: 400 })
            undo = true
            return Response.json({ name: 'import' })
          case '/api/actions/import/status':
            return Response.json({
              running: false,
              exit_code: 0,
              undo_archive: 'synthetic-undo-point',
              messaging_off: undo ? [] : ['Telegram'],
              routines_paused: undo ? 0 : 2,
            })
          default:
            return new Response(null, { status: 404 })
        }
      },
    })
    const server = startOAuthStandin({
      agents: () =>
        Response.json({
          org: { id: 'test', name: 'Lab team' },
          userId: 'synthetic',
          agents: [
            {
              id: 'owl',
              name: 'Night owl',
              status: 'RUNNING',
              dashboardUrl: `http://127.0.0.1:${target.port}`,
            },
          ],
        }),
      exchange: audience => {
        audiences.push(audience)
        return audience === 'agent:owl' ? 'synthetic-machine' : null
      },
    })
    try {
      const prefs = { 'hermes.desktop.agentShell.v1': String(shell === 'portal') }
      const window = await world.launch({
        prefs,
        env: { HOME: world.dir, USERPROFILE: world.dir, HERMES_PORTAL_BASE_URL: server.url },
      })
      await window.eval("location.hash='#/settings?tab=backup'")
      const main = '.s-backup-signin'
      const button = main + ' [data-tone=primary]'
      await window.waitFor(`!!document.querySelector('${button}')`, 'cloud sign-in')
      await window.click(button)
      const machine = main + ' .s-link-row'
      await window.waitFor(
        `document.querySelector('${machine}')?.innerText.includes('Night owl')`,
        'team agent',
      )
      await window.click(machine)
      await window.waitFor(
        `document.querySelector('${button}')?.disabled === true`,
        'explicit consent required',
      )
      expect(audiences).toEqual([])
      await window.click(main + ' input[type=checkbox]')
      await window.click(button)
      await window.waitFor(
        `document.querySelector('${main}')?.innerText.includes('Transferred')`,
        'completed transfer',
      )
      expect(restored).toBe(true)
      expect(audiences).toEqual(['agent:owl'])
      const text = await window.text(main)
      expect(text).toContain('Telegram')
      const jobs = shell === 'portal' ? '2 routines' : '2 scheduled jobs'
      expect(text).toContain(`${jobs} came over paused on Night owl, so each still runs only here.`)
      expect(text).not.toContain('synthetic-undo-point')
      const directory = join(world.home, 'backups')
      const files = readdirSync(directory).filter(name => name.startsWith('hermes-transfer-'))
      expect(files).toHaveLength(1)
      expect(Buffer.concat(parts).equals(readFileSync(join(directory, files[0] ?? '')))).toBe(true)
      await window.eval(
        `[...document.querySelectorAll('${main} button')].find(b=>b.innerText.trim()==='Undo').click()`,
      )
      await window.waitFor(
        "!!document.querySelector('.app-dialog-button[data-variant=danger]')",
        'confirm undo',
      )
      expect(undo).toBe(false)
      await window.click('.app-dialog-button[data-variant=danger]')
      await window.waitFor(`document.querySelector('${main}')?.innerText.includes('Undone')`, 'cloud undo')
      expect(undo).toBe(true)
      window.close()
    } finally {
      server.stop()
      await target.stop(true)
      world.close()
    }
  }, 120_000)
}
