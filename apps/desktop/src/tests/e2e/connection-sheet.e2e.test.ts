/** A hosted app's drawer on Connections (main connectors/redesign/connection-sheet.tsx) against a local connector
 *  gateway and Portal connector API (fixture/connectors_world.py): the connected app opens in the drawer with its
 *  account, Available to agents and its tools by facet; a facet switch saves that facet's tools against the
 *  policy's revision, Available to agents turns the app off, and Disconnect asks, removes the account and closes
 *  the drawer. */
import { afterEach, expect, test } from 'bun:test'
import { spawn, type ChildProcess } from 'node:child_process'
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

/** The connector stand-in, signed in on `home`; its URL once it listens. */
const startWorld = async (home: string, ...args: string[]): Promise<string> => {
  const child = spawn(python, [join(import.meta.dir, 'fixture', 'connectors_world.py'), home, ...args], {
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  standIn = child
  if (!child.stdout) throw new Error('no stand-in output')
  for await (const line of createInterface({ input: child.stdout }))
    return (JSON.parse(line) as { portal: string }).portal
  throw new Error('the connector stand-in did not start')
}

interface Seen {
  readonly method: string
  readonly path: string
  readonly body: unknown
}

const SHEET = '[data-slot="connection-sheet"]'
const facet = (name: string) => `${SHEET} [data-facet="${name}"] [role=switch]`

test(`portal: a connected app's drawer switches a facet, turns the app off and disconnects it`, async () => {
  const w = await World.create([])
  world = w
  const portal = await startWorld(w.home)
  const seen = async (): Promise<Seen[]> => (await (await fetch(`${portal}/__seen`)).json()) as Seen[]
  // The World points every Portal read at a closed port; this test brings its own.
  const app = await w.launch({ env: { HERMES_PORTAL_BASE_URL: portal } })
  await guard(w, app, 'connection-sheet-portal', async () => {
    await app.eval(`location.hash='#/connections'`)
    await app.waitFor(`!!document.querySelector('[data-app="docs"] .conn-app-trigger')`, 'connected app card')
    await app.click('[data-app="docs"] .conn-app-trigger')
    await app.waitFor(`!!document.querySelector('${SHEET}')`, 'drawer')
    expect(await app.eval<boolean>(`document.documentElement.hasAttribute('data-connection-sheet')`)).toBe(
      true,
    )
    const text = await app.text(SHEET)
    expect(text).toContain('Documents')
    expect(text).toContain('CONNECTED')
    expect(text).toContain('project')
    // main's facet rows: Read (2), Write (2), Destructive (1), each on.
    await app.waitFor(`!!document.querySelector('${facet('write')}[aria-checked=true]')`, 'facet rows')
    expect(await app.text(`${SHEET} [data-facet="read"]`)).toContain('2 tools')
    expect(await app.text(`${SHEET} [data-facet="destructive"]`)).toContain('1 tool')
    // Turning Write off saves exactly the write tools as disabled, against the policy's revision.
    await app.click(facet('write'))
    await app.waitFor(`!!document.querySelector('${facet('write')}[aria-checked=false]')`, 'write off')
    expect(await app.eval<boolean>(`!!document.querySelector('${facet('read')}[aria-checked=true]')`)).toBe(
      true,
    )
    const put = (await seen()).findLast(row => row.method === 'PUT')
    expect(put?.body).toEqual({
      scope: 'member',
      disabledConnectors: [],
      tools: { docs: ['DOCS_CREATE', 'DOCS_EDIT'] },
    })
    // Review all lists every tool with its own switch.
    const review = `[...document.querySelectorAll('${SHEET} button')].find(b=>b.innerText.trim().startsWith('Review all'))`
    await app.eval(`(${review}).click()`)
    await app.waitFor(
      `!!document.querySelector('${SHEET} [role=switch][aria-label="Delete a document"]')`,
      'all tools',
    )
    // Available to agents off: the connector is disabled for the member.
    await app.click(`${SHEET} [role=switch][aria-label="Available to agents"]`)
    await app.waitFor(
      `!!document.querySelector('${SHEET} [role=switch][aria-label="Available to agents"][aria-checked=false]')`,
      'app off',
    )
    expect((await seen()).findLast(row => row.method === 'PUT')?.body).toEqual({
      scope: 'member',
      disabledConnectors: ['docs'],
    })
    // Disconnect asks first, then removes the account and closes the drawer.
    await app.eval(`document.querySelector('${SHEET} button[aria-label="More options"]').focus()`)
    await app.press('Enter')
    const item = `[...document.querySelectorAll('[role=menuitem]')].find(i=>i.innerText.trim()==='Disconnect')`
    await app.waitFor(`!!(${item})`, 'menu')
    await app.eval(`(${item}).click()`)
    await app.waitFor(
      `document.querySelector('[role=alertdialog]')?.innerText.includes('Disconnect Documents?')`,
      'ask',
    )
    const confirm = `[...document.querySelectorAll('[role=alertdialog] button')].find(b=>b.innerText.trim()==='Disconnect')`
    await app.eval(`(${confirm}).click()`)
    await app.waitFor(`!document.querySelector('${SHEET}')`, 'drawer closed')
    expect(await app.eval<boolean>(`document.documentElement.hasAttribute('data-connection-sheet')`)).toBe(
      false,
    )
    expect((await seen()).some(row => row.method === 'DELETE' && row.path.endsWith('/accounts/doc-1'))).toBe(
      true,
    )
  })
}, 120_000)

test(`portal: a connected app whose accounts cannot be read stays connected in its drawer and says why`, async () => {
  const w = await World.create([])
  world = w
  const portal = await startWorld(w.home, 'no-accounts')
  const app = await w.launch({ env: { HERMES_PORTAL_BASE_URL: portal } })
  await guard(w, app, 'connection-sheet-accounts-portal', async () => {
    await app.eval(`location.hash='#/connections'`)
    await app.waitFor(`!!document.querySelector('[data-app="docs"] .conn-app-trigger')`, 'connected app card')
    await app.click('[data-app="docs"] .conn-app-trigger')
    await app.waitFor(`!!document.querySelector('${SHEET}')`, 'drawer')
    await app.waitFor(
      `document.querySelector('${SHEET}').innerText.includes('Account details are unavailable')`,
      'why',
    )
    const text = await app.text(SHEET)
    expect(text).toContain('CONNECTED')
    expect(text).not.toContain('Sign in with')
  })
}, 120_000)

test(`portal: an app not connected yet previews its tools by facet and offers its sign-in`, async () => {
  const w = await World.create([])
  world = w
  const portal = await startWorld(w.home, 'not-connected')
  const app = await w.launch({ env: { HERMES_PORTAL_BASE_URL: portal } })
  await guard(w, app, 'connection-sheet-preview-portal', async () => {
    await app.eval(`location.hash='#/connections'`)
    await app.waitFor(`!!document.querySelector('[data-app="docs"] .conn-app-trigger')`, 'app card')
    await app.click('[data-app="docs"] .conn-app-trigger')
    await app.waitFor(`!!document.querySelector('${SHEET} [data-facet="destructive"]')`, 'facet preview')
    const text = await app.text(SHEET)
    expect(text).toContain('Sign in with Documents')
    expect(text).not.toContain('CONNECTED')
    expect(text).not.toContain('Available to agents')
    expect(await app.text(`${SHEET} [data-facet="destructive"]`)).toContain('Starts off')
    expect(await app.text(`${SHEET} [data-facet="read"]`)).toContain('Starts on')
    expect(text).toContain('You can change these after you connect.')
    expect(
      await app.eval<boolean>(`!!document.querySelector('${SHEET} [data-tool-facets] [role=switch]')`),
    ).toBe(false)
  })
}, 120_000)
