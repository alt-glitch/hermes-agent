/**
 * The Webhooks page against the real backend (main's app/webhooks/index.tsx over /api/webhooks): with the
 * receiver switched off it offers Enable; with it on, a subscription is created (its URL and its secret shown
 * once), listed with its details, turned off from its menu and deleted, each step landing in the profile's
 * `webhook_subscriptions.json` (the file `hermes webhook` reads). Before, the page drew every control disabled.
 */

import { afterEach, expect, test } from 'bun:test'
import { appendFileSync, existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const json = JSON.stringify
const has = (text: string): string => `document.body.innerText.includes(${json(text)})`

const routes = (w: World): Record<string, Record<string, unknown>> => {
  const path = join(w.home, 'webhook_subscriptions.json')
  return existsSync(path)
    ? (JSON.parse(readFileSync(path, 'utf8')) as Record<string, Record<string, unknown>>)
    : {}
}

const byText = (selector: string, text: string): string =>
  `[...document.querySelectorAll(${json(selector)})].find(e => e.textContent.trim() === ${json(text)})`

const clickText = async (window: AppWindow, selector: string, text: string): Promise<void> => {
  await window.waitFor(`!!(${byText(selector, text)})`, text)
  await window.eval(`(${byText(selector, text)}).click()`)
}

const fill = async (window: AppWindow, selector: string, text: string): Promise<void> => {
  await window.waitFor(`!!document.querySelector(${json(selector)})`, selector)
  await window.eval(`document.querySelector(${json(selector)}).focus()`)
  await window.type(text)
}

/** A row's kebab opens from the keyboard (Radix dropdowns open on a key or a press, not a synthetic click). */
const rowMenu = async (window: AppWindow, name: string, item: string): Promise<void> => {
  const kebab = `document.querySelector('.panel-row-kebab[aria-label=${json(name)}]')`
  await window.waitFor(`!!${kebab}`, `the menu of ${name}`)
  await window.eval(`${kebab}.focus()`)
  await window.press('Enter')
  await clickText(window, '[role="menuitem"]', item)
}

test('portal: webhooks: the receiver off offers Enable', async () => {
  const w = await World.create([])
  world = w
  const window = await w.launch()
  await guard(w, window, 'webhooks-off', async () => {
    await window.eval('location.hash = "#/webhooks"')
    await window.waitFor(has('Webhook receiver disabled'), 'the disabled receiver')
    expect(await window.eval<boolean>(`${byText('button', 'Enable webhooks')}?.disabled === false`)).toBe(
      true,
    )
    expect(await window.eval<boolean>(`${byText('button', 'New subscription')}?.disabled`)).toBe(true)
  })
}, 120_000)

test('portal: webhooks: a subscription is created, shown once, turned off and deleted', async () => {
  const w = await World.create([])
  world = w
  appendFileSync(
    join(w.home, 'config.yaml'),
    '\nplatforms:\n  webhook:\n    enabled: true\n    extra:\n      port: 8655\n',
  )
  const window = await w.launch()
  await guard(w, window, 'webhooks-crud', async () => {
    await window.eval('location.hash = "#/webhooks"')
    await window.waitFor(has('No webhook subscriptions yet.'), 'the empty list')
    expect(await window.eval<boolean>(has('Webhook receiver disabled'))).toBe(false)
    await clickText(window, 'button', 'New subscription')
    await fill(window, '#webhook-name', 'GitHub Push')
    await fill(window, '#webhook-events', 'push, ping')
    await fill(window, '#webhook-prompt', 'Summarise the push.')
    await clickText(window, 'button', 'Create')
    await window.waitFor(has('Subscription created'), 'the created dialog')
    const url = 'http://localhost:8655/webhooks/github-push'
    await window.waitFor(has(url), 'the route URL')
    const secret = await window.eval<string>(
      `[...document.querySelectorAll('.webhooks-created .webhooks-copy-value')].at(-1)?.textContent ?? ''`,
    )
    const stored = routes(w)['github-push']
    expect(secret.length).toBeGreaterThan(20)
    expect(stored?.['secret']).toBe(secret)
    expect(stored?.['events']).toEqual(['push', 'ping'])
    expect(stored?.['signature']).toBe('generic')
    expect(stored?.['prompt']).toBe('Summarise the push.')
    await clickText(window, 'button', 'Done')
    await window.waitFor(`!document.querySelector('.webhooks-created')`, 'the dialog to close')
    // The list and the detail: the secret is never read back.
    await window.waitFor(`!!${byText('.panel-row-title', 'github-push')}`, 'the row')
    await window.waitFor(has('Summarise the push.'), 'the prompt in the detail')
    expect(await window.eval<boolean>(has(secret))).toBe(false)

    await rowMenu(window, 'github-push', 'Disable')
    await window.waitFor(
      `document.querySelector('.webhooks-dot')?.dataset.enabled === 'false'`,
      'the row turned off',
    )
    expect(routes(w)['github-push']?.['enabled']).toBe(false)

    await rowMenu(window, 'github-push', 'Delete')
    await clickText(window, '.app-dialog button', 'Delete')
    await window.waitFor(has('No webhook subscriptions yet.'), 'the list empty again')
    expect(routes(w)).toEqual({})
  })
}, 120_000)
