/** Changing the plan from Billing against a local Portal (main's plans-view.tsx, use-subscription-change.ts and
 *  CurrentPlanRow): "Change plan" opens the Plans view; a higher tier is the Portal's manage-subscription page with
 *  the tier picked; a lower one is quoted in its card, refused first for Remote Spending (the card offers to allow
 *  it in the browser), then quoted, confirmed and scheduled; the plan row then names the change and undoes it. */
import { afterEach, expect, test } from 'bun:test'
import { spawn, type ChildProcess } from 'node:child_process'
import { chmodSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { createInterface } from 'node:readline'

import { guard } from './conversation.e2e.test'
import { HERMES, World, type AppWindow } from './world'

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
}

type Row = readonly [method: string, path: string, status: number, body: unknown]

/** The Portal's answers from now on (the stand-in's /__script: each call replaces the last). */
const script = async (portal: string, rows: readonly Row[]): Promise<void> => {
  const body = rows.map(([method, path, status, answer]) => ({
    method,
    path,
    status,
    body: answer,
    headers: {},
  }))
  await fetch(`${portal}/__script`, { method: 'POST', body: JSON.stringify(body) })
}

const ORG = { id: 'org-1', slug: 'acme', name: 'Acme', role: 'OWNER' }
const TIERS = [
  { tierId: 'free', name: 'Free', tierOrder: 0, dollarsPerMonthDisplay: '0', monthlyCredits: '0' },
  {
    tierId: 'plus',
    name: 'Plus',
    tierOrder: 1,
    dollarsPerMonthDisplay: '20',
    monthlyCredits: '22',
    isCurrent: true,
  },
  { tierId: 'super', name: 'Super', tierOrder: 2, dollarsPerMonthDisplay: '100', monthlyCredits: '110' },
]
const subscription = (current: Record<string, unknown>): Row => [
  'GET',
  '/api/billing/subscription',
  200,
  { org: ORG, canChangePlan: true, context: 'personal', current, tiers: TIERS },
]
const PLUS = { tierId: 'plus', tierName: 'Plus', cycleEndsAt: '2027-01-15T00:00:00Z' }

const buttonNamed = (name: string, within = 'document'): string =>
  `[...${within}.querySelectorAll('button')].find(b => b.innerText.trim() === ${JSON.stringify(name)})`
const clickButton = async (app: AppWindow, name: string, within = 'document'): Promise<void> => {
  const ok = await app.eval<boolean>(
    `(() => { const b = ${buttonNamed(name, within)}; if (!b || b.disabled) return false; b.click(); return true })()`,
  )
  if (!ok) throw new Error(`no enabled button ${name}`)
}
const card = (name: string) => `document.querySelector('.s-plan-card[aria-label=${JSON.stringify(name)}]')`
const text = (app: AppWindow) =>
  app.eval<string>("document.querySelector('[data-billing-status]')?.innerText ?? ''")

test('portal: a plan is chosen on the Portal, downgraded in-app after allowing Remote Spending, and undone', async () => {
  const w = await World.create([])
  world = w
  const portal = await startPortal(w.home)
  await script(portal, [
    subscription(PLUS),
    ['POST', '/api/billing/subscription/preview', 403, { error: 'insufficient_scope' }],
    [
      'GET',
      '/api/billing/state',
      200,
      { org: ORG, balanceUsd: '12.50', monthlyCap: { limitUsd: '1000', spentThisMonthUsd: '950' } },
    ],
  ])
  // The system browser: it records what it was asked to open; opening the device page approves the sign-in.
  const bin = join(w.dir, 'bin')
  mkdirSync(bin, { recursive: true })
  writeFileSync(
    join(bin, 'xdg-open'),
    `#!/bin/sh\necho "$1" >> ${JSON.stringify(join(w.dir, 'opened'))}\ncase "$1" in *"/device"*) exec ${JSON.stringify(python)} -c 'import sys, urllib.request; urllib.request.urlopen(sys.argv[1]).read()' "$1";; esac\n`,
  )
  chmodSync(join(bin, 'xdg-open'), 0o755)
  const opened = () => readFileSync(join(w.dir, 'opened'), 'utf8')
  const app = await w.launch({ env: { HOME: w.dir, PATH: `${bin}:${process.env['PATH'] ?? ''}` } })
  await guard(w, app, 'billing-plans', async () => {
    await app.eval("location.hash='#/settings?tab=billing'")
    await app.waitFor(`!!(${buttonNamed('Change plan')})`, 'the plan row offers Change plan')
    expect(await text(app)).toContain('Plus · $20/mo · Renews')
    // main's monthly cap row: spent of the cap, the meter red from nine tenths.
    expect(await text(app)).toContain('Monthly spend cap\nMonthly remote spending\n$950 of $1,000 used')
    expect(await app.eval<number>("document.querySelector('meter.s-billing-meter').value")).toBe(0.95)
    await clickButton(app, 'Change plan')
    await app.waitFor(`document.querySelectorAll('.s-plan-card').length === 3`, 'the Plans view')
    expect(
      await app.eval<string[]>("[...document.querySelectorAll('.s-plan-card')].map(c => c.dataset.state)"),
    ).toEqual(['downgrade', 'current', 'upgrade'])
    expect(await app.eval<string>(`${card('Super')}.innerText`)).toContain('$110 credits/mo')

    // A higher tier: the Portal's page with the organisation and the tier picked.
    await clickButton(app, 'Choose', card('Super'))
    // A lower tier: quoted in the card. The first quote is refused for Remote Spending.
    await clickButton(app, 'Downgrade', card('Free'))
    await app.waitFor(
      `!!(${buttonNamed('Verify to continue', card('Free'))})`,
      'the refusal offers to allow it',
    )
    await clickButton(app, 'Verify to continue', card('Free'))
    await app.waitFor(
      `${card('Free')}.innerText.includes('Verification complete')`,
      'approved in the browser',
      60_000,
    )
    expect(opened()).toContain(`${portal}/manage-subscription?org_id=org-1&plan=super`)
    expect(opened()).toContain(`${portal}/device?code=ABCD-EFGH`)

    // Allowed: the person tries again; the quote is shown, confirmed, and scheduled.
    await script(portal, [
      subscription(PLUS),
      [
        'POST',
        '/api/billing/subscription/preview',
        200,
        {
          effect: 'scheduled',
          targetTierName: 'Free',
          effectiveAt: '2027-01-15T00:00:00Z',
          monthlyCreditsDelta: '-22',
        },
      ],
      ['PUT', '/api/billing/subscription/pending-change', 200, {}],
    ])
    await clickButton(app, 'Try again', card('Free'))
    await app.waitFor(`!!(${buttonNamed('Confirm downgrade', card('Free'))})`, 'the quote')
    expect(await app.eval<string>(`${card('Free')}.innerText`)).toContain('Monthly credits change: −$22/mo.')
    await script(portal, [
      subscription({ ...PLUS, pendingDowngradeTierName: 'Free', pendingDowngradeAt: '2027-01-15T00:00:00Z' }),
      ['PUT', '/api/billing/subscription/pending-change', 200, {}],
      ['DELETE', '/api/billing/subscription/pending-change', 200, {}],
    ])
    await clickButton(app, 'Confirm downgrade', card('Free'))
    await app.waitFor(`!!(${buttonNamed('Undo')})`, 'back on the overview with the pending change')
    expect(await text(app)).toContain('Changes to Free on Jan 15, 2027.')

    await script(portal, [
      subscription(PLUS),
      ['DELETE', '/api/billing/subscription/pending-change', 200, {}],
    ])
    await clickButton(app, 'Undo')
    await app.waitFor(
      `document.querySelector('[data-billing-status]')?.innerText.includes('Plus · $20/mo · Renews')`,
      'the change undone',
    )
    expect(await app.eval<boolean>(`!${buttonNamed('Undo')} && !${buttonNamed('Undoing…')}`)).toBe(true)

    // The Plans view has its own place (main's bview=plans): a link lands on it.
    await app.eval("location.hash='#/settings?tab=billing'")
    await app.waitFor(`!!(${buttonNamed('Change plan')})`, 'the overview again')
    await app.eval("location.hash='#/settings?tab=billing&bview=plans'")
    await app.waitFor(`document.querySelectorAll('.s-plan-card').length === 3`, 'the Plans view from a link')

    const seen = ((await (await fetch(`${portal}/__seen`)).json()) as { seen: Seen[] }).seen
    const plan = seen.filter(r => r.path.startsWith('/api/billing/subscription/'))
    expect(plan.map(r => `${r.method} ${r.path}`)).toEqual([
      'POST /api/billing/subscription/preview',
      'POST /api/billing/subscription/preview',
      'PUT /api/billing/subscription/pending-change',
      'DELETE /api/billing/subscription/pending-change',
    ])
    expect(plan[2]?.body).toEqual({ type: 'tier_change', subscriptionTypeId: 'free' })
    const asked = seen.find(r => r.path === '/api/oauth/device/code')?.body as { scope: string }
    expect(asked.scope.split(' ')).toContain('billing:manage')
  })
})
