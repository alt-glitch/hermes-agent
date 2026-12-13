/**
 * The Star Map in the real app against the real backend. An empty home shows main's empty state and no
 * map. A home with learned skills and memories draws them on the canvas; a right click on a drawn glyph
 * opens its menu; an edit and a delete change MEMORY.md on disk; the timeline plays and Space pauses
 * it; a share code loads someone else's map and "Back to my map" returns; after a restart the map is
 * read again from what the edits left.
 *
 * Glyphs are found the way a person finds them: by looking. The test reads the canvas's pixels, keeps
 * the solid blobs outside the core's glyph field, and right-clicks their centres until one opens a menu.
 */

import { afterEach, expect, test } from 'bun:test'
import { mkdirSync, readFileSync, utimesSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { type AppWindow, until, World } from './world'
import fixture from '../property/support/starmap-main-codes.json'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const DELIMITER = '\n§\n'
const MEMORIES = [
  'Deploys go through docker on Fridays',
  'Project notes live in the research folder',
  'Reviews want short diffs',
]
const DAY = 86_400

const json = (value: string): string => JSON.stringify(value)
const has = (text: string): string => `document.body.innerText.includes(${json(text)})`

const seed = (home: string): void => {
  const now = Math.floor(Date.now() / 1000)
  const skills: [string, string, number][] = [
    ['research/paper-notes', 'paper-notes', now - 200 * DAY],
    ['devops/docker-ops', 'docker-ops', now - 120 * DAY],
    ['devops/kube-tune', 'kube-tune', now - 60 * DAY],
  ]
  const usage: Record<string, unknown> = {}
  for (const [rel, name, at] of skills) {
    mkdirSync(join(home, 'skills', rel), { recursive: true })
    writeFileSync(
      join(home, 'skills', rel, 'SKILL.md'),
      `---\nname: ${name}\ndescription: ${name} does a thing.\nrelated_skills: [docker-ops]\n---\n\n# ${name}\n`,
    )
    usage[name] = { created_by: 'agent', use_count: 4, last_used_at: new Date(at * 1000).toISOString() }
  }
  writeFileSync(join(home, 'skills', '.usage.json'), JSON.stringify(usage))
  mkdirSync(join(home, 'memories'), { recursive: true })
  const file = join(home, 'memories', 'MEMORY.md')
  writeFileSync(file, MEMORIES.join(DELIMITER))
  utimesSync(file, now - DAY, now - DAY)
}

const entries = (home: string): string[] =>
  readFileSync(join(home, 'memories', 'MEMORY.md'), 'utf8')
    .split(DELIMITER)
    .map(e => e.trim())
    .filter(Boolean)

/** Centres of the solid blobs the canvas drew, outside the core (where the glyph field moves), biggest first. */
const BLOBS = `(() => {
  const canvas = document.querySelector('.panel canvas')
  if (!canvas || canvas.width === 0) return []
  const { width: w, height: h } = canvas
  const data = canvas.getContext('2d').getImageData(0, 0, w, h).data
  const rect = canvas.getBoundingClientRect()
  const scale = w / rect.width
  const cx = w / 2, cy = h / 2 + h * 0.05, core = Math.min(w, h) * 0.17
  const seen = new Uint8Array(w * h)
  const solid = i => data[i * 4 + 3] > 120
  const blobs = []
  for (let start = 0; start < w * h; start += 1) {
    if (seen[start] || !solid(start)) continue
    const stack = [start]; seen[start] = 1
    let n = 0, sx = 0, sy = 0
    while (stack.length) {
      const i = stack.pop(); const x = i % w, y = (i - x) / w
      n += 1; sx += x; sy += y
      for (const j of [i - 1, i + 1, i - w, i + w]) {
        if (j >= 0 && j < w * h && !seen[j] && solid(j)) { seen[j] = 1; stack.push(j) }
      }
    }
    const x = sx / n, y = sy / n
    if (n >= 6 && Math.hypot(x - cx, y - cy) > core) blobs.push({ n, x: rect.left + x / scale, y: rect.top + y / scale })
  }
  return blobs.sort((a, b) => b.n - a.n).slice(0, 40)
})()`

const MENU_LABEL = `document.querySelector('[role="menu"] [data-slot="dropdown-menu-label"]')?.textContent ?? null`

const escape = async (app: AppWindow): Promise<void> => {
  await app.press('Escape')
  await app.waitFor(`!document.querySelector('[role="menu"]')`, 'the menu closed')
}

/** Right-click drawn glyphs until a memory's menu opens (one whose label is in `labels`); its label. */
const openMemoryMenu = async (app: AppWindow, labels: readonly string[]): Promise<string> =>
  app.waitFor<string>(
    `(async () => {
      for (const { x, y } of ${BLOBS}) {
        const at = { clientX: x, clientY: y, bubbles: true, cancelable: true, button: 2 }
        document.querySelector('.panel canvas').dispatchEvent(new MouseEvent('contextmenu', at))
        await new Promise(requestAnimationFrame)
        const label = ${MENU_LABEL}
        if (label !== null && ${json(JSON.stringify(labels))}.includes(label)) return label
        if (label !== null) document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
        await new Promise(requestAnimationFrame)
      }
      return null
    })()`,
    'a memory glyph that opens its menu',
    60_000,
  )

const clickText = async (app: AppWindow, selector: string, text: string): Promise<void> => {
  const find = `[...document.querySelectorAll(${json(selector)})].find(e => e.textContent.trim() === ${json(text)})`
  await app.waitFor(`!!(${find})`, text)
  await app.eval(`(${find}).click()`)
}

test('starmap: an empty home shows the empty state and no map', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'starmap-empty', async () => {
    await app.eval('location.hash = "#/starmap"')
    await app.waitFor(has('Nothing learned yet'), 'the empty state')
    expect(
      await app.eval<boolean>(
        has('As your agent builds skills and memories for your work, they appear here.'),
      ),
    ).toBe(true)
    expect(await app.eval<number>("document.querySelectorAll('.panel canvas').length")).toBe(0)
    expect(await app.eval<boolean>("!!document.querySelector('.panel-empty-card')")).toBe(true)
  })
})

test('starmap: draw, edit and delete a memory, play the timeline, load a share code, restart', async () => {
  const w = await World.create([])
  world = w
  seed(w.home)
  const app = await w.launch()
  let deleted = ''
  await guard(w, app, 'starmap-map', async () => {
    await app.eval('location.hash = "#/starmap"')
    await app.waitFor("!!document.querySelector('.panel canvas')", 'the map')
    expect(await app.eval<boolean>(has('Nothing learned yet'))).toBe(false)
    await app.waitFor(`${BLOBS}.length >= 3`, 'glyphs drawn on the canvas')

    // Edit: the menu, the editor over the entry, Save; the file has the new text.
    const edited = await openMemoryMenu(app, MEMORIES)
    await clickText(app, '[role="menuitem"]', 'Edit memory…')
    await app.waitFor('!!document.querySelector(\'[role="dialog"] .cm-content\')', 'the editor')
    await app.waitFor(
      `document.querySelector('[role="dialog"] .cm-content').innerText.includes(${json(edited)})`,
      'the entry in the editor',
    )
    await app.eval('document.querySelector(\'[role="dialog"] .cm-content\').focus()')
    await app.type('Edited: ')
    await clickText(app, '[role="dialog"] button', 'Save')
    await app.waitFor(`!document.querySelector('[role="dialog"]')`, 'the editor closed')
    await until(
      () => entries(w.home).includes(`Edited: ${edited}`) || null,
      15_000,
      'the edited entry on disk',
    )

    // Delete: another memory, confirmed; it leaves the file and the others stay.
    const remaining = MEMORIES.filter(m => m !== edited)
    deleted = await openMemoryMenu(app, remaining)
    await clickText(app, '[role="menuitem"]', 'Delete memory')
    await app.waitFor(has(`Delete ${deleted}?`), 'the confirmation')
    await clickText(app, '.app-dialog-button', 'Delete')
    await until(() => !entries(w.home).includes(deleted) || null, 15_000, 'the entry gone from disk')
    expect(entries(w.home)).toEqual(
      MEMORIES.filter(m => m !== deleted).map(m => (m === edited ? `Edited: ${edited}` : m)),
    )

    // The timeline plays from the start; Space pauses it where it stands.
    await app.click('button[aria-label="Play timeline"]')
    await app.waitFor('!!document.querySelector(\'button[aria-label="Pause"]\')', 'playing')
    await app.waitFor(
      "Number(document.querySelector('[role=\"slider\"]').getAttribute('aria-valuenow')) > 0 && Number(document.querySelector('[role=\"slider\"]').getAttribute('aria-valuenow')) < 100",
      'the playhead moving',
    )
    await app.eval('document.activeElement.blur()')
    await app.page.call('Input.dispatchKeyEvent', {
      type: 'rawKeyDown',
      key: ' ',
      code: 'Space',
      windowsVirtualKeyCode: 32,
    })
    await app.page.call('Input.dispatchKeyEvent', {
      type: 'keyUp',
      key: ' ',
      code: 'Space',
      windowsVirtualKeyCode: 32,
    })
    await app.waitFor('!!document.querySelector(\'button[aria-label="Play timeline"]\')', 'paused by Space')
    const paused = await app.eval<number>(
      "Number(document.querySelector('[role=\"slider\"]').getAttribute('aria-valuenow'))",
    )
    expect(paused).toBeLessThan(100)

    // A share code: this map's is offered; main's code for another map loads it; back to mine.
    await app.click('button[aria-label="Import / export map"]')
    await app.waitFor(
      `document.querySelector('[role="dialog"] textarea')?.value.startsWith('HML')`,
      "this map's code",
    )
    const other = (fixture as unknown as readonly { code: string }[])[1]?.code ?? ''
    await app.eval(
      `(() => { const t = document.querySelector('[role="dialog"] textarea'); t.focus(); t.select() })()`,
    )
    await app.type(other)
    await clickText(app, '[role="dialog"] button', 'Load')
    await app.waitFor(has('Back to my map'), 'the loaded map')
    await clickText(app, 'button', 'Back to my map')
    await app.waitFor(`!${has('Back to my map')}`, 'my map again')
  })

  const second = await w.launch()
  await guard(w, second, 'starmap-restart', async () => {
    await second.eval('location.hash = "#/starmap"')
    await second.waitFor("!!document.querySelector('.panel canvas')", 'the map after a restart')
    await second.waitFor(`${BLOBS}.length >= 3`, 'glyphs drawn again')
    const label = await openMemoryMenu(
      second,
      entries(w.home).map(e => e.split('\n')[0] ?? e),
    )
    expect(label).not.toBe(deleted)
    await escape(second)
  })
})
