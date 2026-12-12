import { afterEach, expect, test } from 'bun:test'
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { guard, sendPrompt } from './conversation.e2e.test'
import { until, World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

test('classic: embedded media asks for a retry after a player error and fits a social post', async () => {
  const w = await World.create([{ text: 'https://www.instagram.com/p/abcd/' }], { aux: 'Post' })
  world = w
  const app = await w.launch({
    entry: join(import.meta.dir, 'fixture', 'media-player.mjs'),
    prefs: { 'hermes.desktop.agentShell.v1': 'false', 'hermes.desktop.embed-mode': 'always' },
    env: { TEST_PLAYER: 'social' },
  })
  await guard(w, app, 'media-social', async () => {
    await sendPrompt(app, 'classic', 'Show a post')
    const card = '.media-card[data-media="instagram"] '
    await app.waitFor(`!!document.querySelector('${card}[role=alert] button')`, 'offline error')
    await app.click(card + '[role=alert] button')
    await app.waitFor(`document.querySelector('${card}webview')?.clientHeight===232`, 'size from provider')
  })
})

test('portal: embedded media asks before a request, remembers the provider and respects Off', async () => {
  const clip = 'https://youtu.be/abcdefghijk?t=1m20s'
  const w = await World.create([{ text: '[Labeled](https://youtu.be/abcdefghijk)\n\n' + clip }], {
    aux: 'Clip',
  })
  world = w
  const entry = join(import.meta.dir, 'fixture', 'media-player.mjs')
  const log = join(w.home, 'embed.log')
  const rows = () => (existsSync(log) ? readFileSync(log, 'utf8').trim().split('\n') : [])
  const load = (count: number) =>
    until(() => (rows().length >= count ? true : null), 10000, 'offline player request ' + count)
  const card = '.media-card[data-media="youtube"] '
  let route = ''
  const app = await w.launch({ entry })
  await guard(w, app, 'media-ask', async () => {
    await sendPrompt(app, 'portal', 'Show a clip')
    await app.waitFor(`!!document.querySelector('${card}.media-ask button')`, 'ask before loading')
    expect(await app.eval('document.querySelectorAll(".media-card").length')).toBe(1)
    expect(await app.eval('document.querySelectorAll(".media-card webview").length')).toBe(0)
    expect(rows()).toEqual([])
    route = await app.eval<string>('location.hash')
    await app.click(card + '.media-ask button:first-child')
    await load(1)
    const first = rows()[0]
    if (!first) throw new Error('Missing player request')
    expect(JSON.parse(first)).toMatchObject({
      url: 'https://www.youtube-nocookie.com/embed/abcdefghijk?modestbranding=1&rel=0&origin=http%3A%2F%2F127.0.0.1&start=80',
      referrer: 'http://127.0.0.1/',
      persistent: false,
    })
    expect(JSON.parse(readFileSync(join(w.home, 'guest.log'), 'utf8').trim())).toEqual({
      preload: false,
      node: false,
      isolated: true,
      sandbox: true,
      partition: true,
    })
    await app.waitFor(
      `document.querySelector('${card}webview')?.getBoundingClientRect().height > 100 &&
         !document.querySelector('${card}webview').isLoading()`,
      'visible player',
    )
    await until(() => (existsSync(join(w.home, 'painted.log')) ? true : null), 10000, 'offline player paint')
    await app.screenshot(join(w.dir, 'media-player.png'))
    await app.click(card + '.media-actions button')
    await app.waitFor('!document.querySelector(".media-card webview")', 'unload')
    expect(rows()).toHaveLength(1)
    await app.click(card + '.media-ask button:last-child')
    await load(2)
  })
  const restart = await w.launch({ entry })
  await guard(w, restart, 'media-granted', async () => {
    await restart.eval('location.hash=' + JSON.stringify(route))
    await restart.waitFor(`!!document.querySelector('${card}webview')`, 'remembered permission')
    await load(3)
  })
  const count = rows().length
  const off = await w.launch({
    entry,
    prefs: { 'hermes.desktop.embed-mode': 'off', 'hermes.desktop.embed-allowed': '["youtube"]' },
  })
  await guard(w, off, 'media-off', async () => {
    await off.eval('location.hash=' + JSON.stringify(route))
    await off.waitFor(
      `[...document.querySelectorAll('a')].some(a=>a.textContent===${JSON.stringify(clip)})`,
      'plain link',
    )
    expect(await off.eval('document.querySelectorAll(".media-card, webview").length')).toBe(0)
    expect(rows()).toHaveLength(count)
  })
})
