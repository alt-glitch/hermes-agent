/** An MCP server behind OAuth signed in from its Connections dialog against real stand-ins (the integration suite's
 *  authorization server and MCP server): the dialog follows the sign-in by id (main's oauth.start/poll/cancel), so a
 *  refusal comes back with its reason, Cancel closes the waiting listener, and an approval reads Authenticated. */
import { afterEach, expect, test } from 'bun:test'
import { spawn, type ChildProcess } from 'node:child_process'
import { appendFileSync, chmodSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { createInterface } from 'node:readline'

import { guard } from './conversation.e2e.test'
import { HERMES, until, World, type AppWindow } from './world'

let world: World | null = null
let standIns: ChildProcess | null = null
afterEach(async () => {
  world?.close()
  world = null
  // Closing stdin stops both stand-ins (the MCP server is the launcher's child): nothing is left running.
  const child = standIns
  standIns = null
  if (child && child.exitCode === null && child.signalCode === null) {
    const exited = new Promise(resolve => child.once('exit', resolve))
    child.stdin?.end()
    await exited
  }
})

const python = join(dirname(HERMES), 'python')

/** The authorization server and the MCP server behind it; their URLs once both listen. */
const startStandIns = async (): Promise<{ mcp: string; auth: string }> => {
  const child = spawn(python, [join(import.meta.dir, 'fixture', 'mcp_oauth_world.py')], {
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  standIns = child
  if (!child.stdout) throw new Error('no stand-in output')
  const lines = createInterface({ input: child.stdout })
  for await (const line of lines) return JSON.parse(line) as { mcp: string; auth: string }
  throw new Error('the OAuth stand-ins did not start')
}

const opener = '[data-app="locked"] .conn-app-trigger'
const waiting = '[role=dialog] [data-mcp-signin=waiting]'
const dialogText = `(document.querySelector('[role=dialog]')?.innerText ?? '')`

const button = async (app: AppWindow, name: string) => {
  const item = `[...document.querySelectorAll('[role=dialog] button:enabled')].find(b=>b.innerText.trim()===${JSON.stringify(name)})`
  await app.waitFor(`!!(${item})`, name)
  await app.eval(`(${item}).click()`)
}

/** Each link the app hands to the system browser, in order (an `xdg-open` stand-in on PATH). */
const opened = (w: World): string[] => {
  const path = join(w.dir, 'opened')
  return existsSync(path) ? readFileSync(path, 'utf8').trim().split('\n') : []
}

const nextLink = async (w: World, seen: number): Promise<string> =>
  until(async () => opened(w)[seen] ?? null, 15_000, `browser link ${seen + 1}`)

const callback = (link: string) => {
  const query = new URL(link).searchParams
  return { redirect: query.get('redirect_uri') ?? '', state: query.get('state') ?? '' }
}

test(`portal: an OAuth MCP server's sign-in follows the browser: refused with its reason, cancelled, then approved`, async () => {
  const { mcp } = await startStandIns()
  const w = await World.create([])
  world = w
  appendFileSync(join(w.home, 'config.yaml'), `mcp_servers:\n  locked:\n    url: ${mcp}\n    auth: oauth\n`)
  const bin = join(w.dir, 'bin')
  mkdirSync(bin, { recursive: true })
  writeFileSync(join(bin, 'xdg-open'), `#!/bin/sh\necho "$1" >> ${JSON.stringify(join(w.dir, 'opened'))}\n`)
  chmodSync(join(bin, 'xdg-open'), 0o755)
  const app = await w.launch({ env: { PATH: `${bin}:${process.env['PATH'] ?? ''}` } })
  await guard(w, app, 'mcp-signin', async () => {
    await app.eval('location.hash="#/connections"')
    await app.waitFor(`!!document.querySelector('${opener}')`, 'server card')
    await app.click(opener)

    // 1. The person refuses in the browser: the dialog stops waiting and says why.
    await button(app, 'Authenticate')
    const refused = callback(await nextLink(w, 0))
    await app.waitFor(`!!document.querySelector('${waiting}')`, 'waiting for the browser')
    const denial = new URLSearchParams({
      error: 'access_denied',
      error_description: 'The user said no',
      state: refused.state,
    })
    expect((await fetch(`${refused.redirect}?${denial}`)).status).toBe(400)
    await app.waitFor(
      `!document.querySelector('${waiting}') && ${dialogText}.includes('The user said no')`,
      'the refusal',
    )

    // 2. Cancel while waiting: no error, and the browser coming back late finds nobody listening.
    await button(app, 'Authenticate')
    const cancelled = callback(await nextLink(w, 1))
    await app.waitFor(`!!document.querySelector('${waiting}')`, 'waiting again')
    await button(app, 'Cancel')
    await app.waitFor(`!document.querySelector('${waiting}')`, 'cancelled')
    await until(
      async () =>
        (await fetch(`${cancelled.redirect}?code=late&state=${cancelled.state}`).then(
          () => null,
          () => true,
        )) ?? null,
      10_000,
      'the listener closed',
    )
    expect(
      await app.eval<string>(
        `[...document.querySelectorAll('[role=dialog] [role=alert]')].map(e=>e.innerText).join('|')`,
      ),
    ).toBe('')

    // 3. Approved in the browser (the authorization server redirects back): Authenticated, tokens on disk.
    await button(app, 'Authenticate')
    await fetch(await nextLink(w, 2))
    await app.waitFor(
      `!document.querySelector('${waiting}') && ${dialogText}.includes('Authenticated')`,
      'signed in',
    )
    expect(existsSync(join(w.home, 'mcp-tokens', 'locked.json'))).toBe(true)
  })
})
