/** "Keep going on credits" changed from Billing against a local Portal that enforces Remote Spending (main's
 *  KeepGoingOnCreditsRow): the first change is refused for billing:manage, the row asks for approval in the
 *  browser itself, and once the browser approves, the same change is applied with the new login. */
import { afterEach, expect, test } from 'bun:test'
import { spawn, type ChildProcess } from 'node:child_process'
import { chmodSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { createInterface } from 'node:readline'

import { guard } from './conversation.e2e.test'
import { HERMES, World } from './world'

let world: World | null = null
let standIn: ChildProcess | null = null
afterEach(async () => {
  world?.close()
  world = null
  const child = standIn
  standIn = null
  if (child && child.exitCode === null && child.signalCode === null) {
    const exited = new Promise(resolve => child.once('exit', resolve))
    child.stdin?.end()
    await exited
  }
})

const python = join(dirname(HERMES), 'python')
const SWITCH = '[role=switch][aria-label="Keep going on credits"]'

/** The Portal stand-in, signed in on `home`; its URL once it listens. */
const startPortal = async (home: string): Promise<string> => {
  const child = spawn(python, [join(import.meta.dir, 'fixture', 'billing_portal_world.py'), home], {
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  standIn = child
  if (!child.stdout) throw new Error('no stand-in output')
  for await (const line of createInterface({ input: child.stdout }))
    return (JSON.parse(line) as { portal: string }).portal
  throw new Error('the Portal stand-in did not start')
}

interface Seen {
  readonly method: string
  readonly path: string
  readonly body: unknown
  readonly bearer: string
}

test(`portal: keep going on credits asks for Remote Spending in the browser, then applies the same change`, async () => {
  const w = await World.create([])
  world = w
  const portal = await startPortal(w.home)
  // The system browser: opening the device page approves it (the stand-in grants what the sign-in asked for).
  const bin = join(w.dir, 'bin')
  mkdirSync(bin, { recursive: true })
  writeFileSync(
    join(bin, 'xdg-open'),
    `#!/bin/sh\necho "$1" >> ${JSON.stringify(join(w.dir, 'opened'))}\nexec ${JSON.stringify(python)} -c 'import sys, urllib.request; urllib.request.urlopen(sys.argv[1]).read()' "$1"\n`,
  )
  chmodSync(join(bin, 'xdg-open'), 0o755)
  const app = await w.launch({ env: { HOME: w.dir, PATH: `${bin}:${process.env['PATH'] ?? ''}` } })
  await guard(w, app, 'billing-keep-going', async () => {
    await app.eval("location.hash='#/settings?tab=billing'")
    await app.waitFor(
      `document.querySelector('${SWITCH}')?.getAttribute('aria-checked') === 'true'`,
      'the switch, on',
    )
    await app.click(SWITCH)
    await app.waitFor(
      `document.querySelector('${SWITCH}')?.getAttribute('aria-checked') === 'false' && !document.querySelector('[data-step-up]') && !document.querySelector('${SWITCH}').disabled`,
      'applied after approval',
      60_000,
    )
    const seen = ((await (await fetch(`${portal}/__seen`)).json()) as { seen: Seen[] }).seen
    const changes = seen.filter(r => r.path === '/api/billing/keep-going-on-credits')
    // Refused with the old login, then the same change with the stepped-up one.
    expect(changes.map(r => r.body)).toEqual([{ enabled: false }, { enabled: false }])
    expect(changes[0]?.bearer).toBe('fictional-portal-token')
    const asked = seen.find(r => r.path === '/api/oauth/device/code')?.body as { scope: string }
    expect(asked.scope.split(' ')).toContain('billing:manage')
    expect(readFileSync(join(w.dir, 'opened'), 'utf8')).toContain(`${portal}/device?code=ABCD-EFGH`)
    const stored = JSON.parse(readFileSync(join(w.home, 'auth.json'), 'utf8')) as {
      providers: { nous: { scope: string; access_token: string } }
    }
    expect(stored.providers.nous.scope.split(' ')).toContain('billing:manage')
    expect(changes[1]?.bearer).toBe(stored.providers.nous.access_token)
    expect(await app.eval<string>("document.querySelector('[data-billing-status]').innerText")).not.toContain(
      'Remote Spending needs approval',
    )
  })
})
