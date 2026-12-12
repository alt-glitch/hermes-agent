import { afterEach, expect, test } from 'bun:test'
import { appendFileSync, copyFileSync, existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { guard, sendPrompt } from './conversation.e2e.test'
import { World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

test('portal: pull request and issue links share lookups, honor labels and show hover and focus cards', async () => {
  const pull = 'https://github.com/story/demo/pull/91'
  const issue = 'https://linear.app/story/issue/cal-17/opening'
  const text = [pull, '[Calendar diff](' + pull + '/files#discussion)', issue].join('\n\n')
  const w = await World.create([{ text }], { aux: 'Reference' })
  world = w
  copyFileSync(join(import.meta.dir, 'fixture', 'preview_transport.py'), join(w.dir, 'sitecustomize.py'))
  appendFileSync(join(w.home, '.env'), 'GH_TOKEN=story-token\nLINEAR_API_KEY=story-linear\n')
  const app = await w.launch({
    env: {
      PYTHONPATH: w.dir,
      HTTPS_PROXY: 'http://127.0.0.1:1',
      NO_PROXY: '127.0.0.1,localhost,::1',
    },
  })
  await guard(w, app, 'tracked-references', async () => {
    await app.waitFor("!!document.querySelector('[data-composer-input]')", 'app ready')
    expect(existsSync(join(w.dir, 'mock-' + w.backendPid()))).toBe(true)
    await sendPrompt(app, 'portal', 'Which change relates to this issue?')
    const git = "document.querySelector('[data-tracked-link=github]')"
    const linear = "document.querySelector('[data-tracked-link=linear]')"
    await app.waitFor(
      `document.querySelectorAll('[data-status=merged]').length===2 && !!${linear}?.querySelector('[data-status=started]')`,
      'matched states',
    )
    expect(
      await app.eval("[...document.querySelectorAll('[data-tracked-link]')].map(el=>el.textContent)"),
    ).toEqual(['PR #91', 'Calendar diff', 'CAL-17'])
    expect(await app.eval("document.querySelectorAll('[data-tracked-link]')[1].href")).toBe(
      pull + '/files#discussion',
    )
    const box = await app.eval<{ x: number; y: number }>(git + '.getBoundingClientRect().toJSON()')
    await app.page.call('Input.dispatchMouseEvent', { type: 'mouseMoved', x: box.x + 4, y: box.y + 6 })
    const card = "document.querySelector('[data-link-card]')"
    await app.waitFor(`${card}?.textContent.includes("Fix reservation calendar")`, 'PR card')
    expect(await app.eval(card + '.innerText')).toContain('Allows Friday bookings')
    await app.press('Escape')
    await app.waitFor('!' + card, 'dismissed')
    await app.eval(linear + '.focus()')
    await app.waitFor(`${card}?.textContent.includes('Extend opening hours')`, 'issue card')
    expect(await app.eval(card + '.innerText')).toContain('Omar')
    expect(await app.eval(card + '.innerText')).toContain('Testing')
    await app.screenshot(join(w.dir, 'tracked-links.png'))
    const log = readFileSync(join(w.dir, 'lookups.log'), 'utf8').trim().split('\n')
    expect(log.toSorted()).toEqual([
      'https://api.github.com/repos/story/demo/pulls/91',
      'https://api.linear.app/graphql',
    ])
  })
})
