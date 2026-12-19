/**
 * A reader leaves the end of a stored chat with the input a person uses (a real wheel, PageUp after
 * clicking into the text, Home), in the real app against the real backend. The windowed thread
 * mounts and measures the turns that scroll brings in, which resizes its content: the follower
 * (use-stick-to-bottom, main's library) must not take that resize as a reason to bring the reader
 * back to the end.
 */

import { Database } from 'bun:sqlite'
import { afterEach, expect, test } from 'bun:test'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const PROMPTS = 40

/** A reply a few screens tall in all, of lines that differ, so each turn is measured when it mounts. */
const reply = (n: number): string =>
  Array.from({ length: 12 }, (_, line) => `Reply ${n}, paragraph ${line}: the answer goes on here.`).join(
    '\n\n',
  )

const seedLong = (w: World) => {
  w.seed('Question 0')
  const db = new Database(join(w.home, 'state.db'))
  try {
    db.transaction(() => {
      const insert = db.prepare(
        'INSERT INTO messages (session_id,role,content,timestamp,message_uid) SELECT id,?,?,started_at+?,? FROM sessions WHERE rowid=1',
      )
      for (let n = 1; n <= PROMPTS; n++) {
        insert.run('user', 'Question ' + n, n * 2, 'question-' + n)
        insert.run('assistant', reply(n), n * 2 + 1, 'answer-' + n)
      }
      db.run(`UPDATE sessions SET message_count=${PROMPTS * 2 + 2},title='The read chat' WHERE rowid=1`)
    })()
  } finally {
    db.close()
  }
}

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`
const fromEnd = `(() => { const s = document.querySelector('.thread-scroll'); return s.scrollHeight - s.scrollTop - s.clientHeight })()`

/** Where the reader is after `frames` drawn frames: the follower acts within a frame of a resize. */
const after = (window: AppWindow, frames: number): Promise<number> =>
  window.eval<number>(`(async () => {
    for (let i = 0; i < ${frames}; i++) await new Promise(done => requestAnimationFrame(done))
    return ${fromEnd}
  })()`)

/** The middle of the thread's viewport, in window coordinates. */
const middle = (window: AppWindow): Promise<{ x: number; y: number }> =>
  window.eval<{ x: number; y: number }>(`(() => {
    const r = document.querySelector('.thread-scroll').getBoundingClientRect()
    return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) }
  })()`)

const key = async (window: AppWindow, name: 'PageUp' | 'Home', code: number): Promise<void> => {
  const base = { key: name, code: name, windowsVirtualKeyCode: code }
  await window.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...base })
  await window.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...base })
}

const toEnd = async (window: AppWindow): Promise<void> => {
  await window.click('.thread-jump-bottom')
  await window.waitFor(`${fromEnd} < 2`, 'the end')
}

test('portal: a reader scrolled up by wheel, PageUp or Home stays where they went', async () => {
  const w = await World.create([{ text: 'Unused.' }], { aux: 'A titled chat' })
  world = w
  seedLong(w)
  const window = await w.launch()
  await guard(w, window, 'thread-reader-portal', async () => {
    await window.waitFor(
      `[...document.querySelectorAll('.portal-session-open')].some(b => b.innerText.includes('The read chat'))`,
      'the chat row',
    )
    await window.eval(
      `[...document.querySelectorAll('.portal-session-open')].find(b => b.innerText.includes('The read chat')).click()`,
    )
    await window.waitFor(`${has(`Reply ${PROMPTS}, paragraph 11`)} && ${fromEnd} < 2`, 'the end of the chat')
    for (let round = 0; round < 5; round++) {
      const { x, y } = await middle(window)
      // A real wheel turn up, three notches.
      for (let notch = 0; notch < 3; notch++)
        // oxlint-disable-next-line no-await-in-loop -- one notch after another, as a hand turns it
        await window.page.call('Input.dispatchMouseEvent', {
          type: 'mouseWheel',
          x,
          y,
          deltaX: 0,
          deltaY: -400,
        })
      expect(await after(window, 30)).toBeGreaterThan(600)
      await toEnd(window)
      // Click into the text (no wheel), then PageUp twice.
      await window.page.call('Input.dispatchMouseEvent', {
        type: 'mousePressed',
        x,
        y,
        button: 'left',
        clickCount: 1,
      })
      await window.page.call('Input.dispatchMouseEvent', {
        type: 'mouseReleased',
        x,
        y,
        button: 'left',
        clickCount: 1,
      })
      await key(window, 'PageUp', 33)
      await key(window, 'PageUp', 33)
      expect(await after(window, 30)).toBeGreaterThan(600)
      await toEnd(window)
      await window.page.call('Input.dispatchMouseEvent', {
        type: 'mousePressed',
        x,
        y,
        button: 'left',
        clickCount: 1,
      })
      await window.page.call('Input.dispatchMouseEvent', {
        type: 'mouseReleased',
        x,
        y,
        button: 'left',
        clickCount: 1,
      })
      await key(window, 'Home', 36)
      expect(await after(window, 30)).toBeGreaterThan(600)
      await toEnd(window)
    }
  })
}, 180_000)

const pageKey = async (window: AppWindow, name: 'PageUp' | 'PageDown', autoRepeat = false): Promise<void> => {
  const base = { key: name, code: name, windowsVirtualKeyCode: name === 'PageUp' ? 33 : 34 }
  await window.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...base, autoRepeat })
  await window.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...base })
}

interface Place {
  readonly fromEnd: number
  readonly height: number
  /** The scroll offsets of every box around the composer, the page's own included. */
  readonly around: readonly number[]
}

/** The thread of `pane` (the focused one by default) and the boxes around the composer, after `frames` drawn frames. */
const place = (window: AppWindow, frames = 30, pane = 'true'): Promise<Place> =>
  window.eval<Place>(`(async () => {
    for (let i = 0; i < ${frames}; i++) await new Promise(done => requestAnimationFrame(done))
    const s = document.querySelector('[data-pane-active="${pane}"] .thread-scroll')
    const around = []
    for (let n = document.querySelector('[data-composer-input]'); n; n = n.parentElement) around.push(n.scrollTop)
    around.push(document.scrollingElement.scrollTop)
    return { fromEnd: s.scrollHeight - s.scrollTop - s.clientHeight, height: s.clientHeight, around }
  })()`)

const option = (label: string): string =>
  `[...document.querySelectorAll('[role=menuitem]')].find(item => item.textContent.trim() === ${JSON.stringify(label)})`

const ROW = `[...document.querySelectorAll('.portal-session-open')].find(b => b.innerText.includes('The read chat'))`

test('portal: PageUp and PageDown page the focused chat by one viewport, from outside its text', async () => {
  const w = await World.create([{ text: 'Unused.' }], { aux: 'A titled chat' })
  world = w
  seedLong(w)
  const window = await w.launch()
  await guard(w, window, 'thread-paging-portal', async () => {
    await window.waitFor(`!!(${ROW})`, 'the chat row')
    await window.eval(`(${ROW}).click()`)
    await window.waitFor(`${has(`Reply ${PROMPTS}, paragraph 11`)} && ${fromEnd} < 2`, 'the end of the chat')
    // The keyboard on the chat's own row in the list, not in the thread: main pages the focused chat.
    await window.eval(`(${ROW}).focus()`)
    const start = await place(window, 2)
    await pageKey(window, 'PageUp')
    const one = await place(window)
    expect(Math.abs(one.fromEnd - start.height)).toBeLessThan(3)
    // A held key repeats the page.
    await pageKey(window, 'PageUp', true)
    const two = await place(window)
    expect(Math.abs(two.fromEnd - one.fromEnd - start.height)).toBeLessThan(3)
    expect(await window.eval<boolean>(`document.activeElement === (${ROW})`)).toBe(true)
    await pageKey(window, 'PageDown')
    expect(Math.abs((await place(window)).fromEnd - start.height)).toBeLessThan(3)
    await pageKey(window, 'PageDown')
    expect((await place(window)).fromEnd).toBeLessThan(3)
    // At the end PageDown changes nothing.
    await pageKey(window, 'PageDown')
    expect((await place(window)).fromEnd).toBeLessThan(3)

    // In the composer the keys edit nothing and page nothing: neither the thread nor the boxes around it move.
    await window.eval(`document.querySelector('[data-composer-input]').focus()`)
    const typing = await place(window, 2)
    await pageKey(window, 'PageUp')
    await pageKey(window, 'PageDown')
    await pageKey(window, 'PageUp')
    const typed = await place(window)
    expect(typed.fromEnd).toBeLessThan(3)
    expect(typed.around).toEqual(typing.around)

    // From the row, PageUp all the way up reads the older pages in, as the wheel at the top does.
    await window.eval(`(${ROW}).focus()`)
    for (let press = 0; press < 80; press++) {
      // oxlint-disable-next-line no-await-in-loop -- one press after another, as a hand presses them
      if (await window.eval<boolean>(has('Question 0'))) break
      // oxlint-disable-next-line no-await-in-loop -- each press waits for the page it read to land
      await pageKey(window, 'PageUp')
      // oxlint-disable-next-line no-await-in-loop -- as above
      await place(window, 6)
    }
    await window.waitFor(has('Question 0'), 'the first question, read in by PageUp')
  })
}, 180_000)

test('portal: PageUp in one pane of a split leaves the other chat where it is', async () => {
  const w = await World.create([{ text: 'Unused.' }], { aux: 'A titled chat' })
  world = w
  seedLong(w)
  const window = await w.launch()
  await guard(w, window, 'thread-paging-split', async () => {
    await window.waitFor(`!!(${ROW})`, 'the chat row')
    await window.eval(`(${ROW}).click()`)
    await window.waitFor(`${has(`Reply ${PROMPTS}, paragraph 11`)} && ${fromEnd} < 2`, 'the end of the chat')
    await window.eval(
      "document.querySelector('.portal-new-session-main').dispatchEvent(new MouseEvent('contextmenu',{button:2,bubbles:true,cancelable:true,clientX:270,clientY:118}))",
    )
    await window.waitFor(`!!(${option('Open in split')})`, 'New chat split submenu')
    await window.eval(`(${option('Open in split')}).focus()`)
    await window.press('ArrowRight')
    await window.waitFor(`!!(${option('Left')})`, 'split directions')
    await window.eval(`(${option('Left')}).click()`)
    await window.waitFor(
      `document.querySelectorAll('[data-composer-input]').length === 2 && !!document.querySelector('[data-pane-active="false"] .thread-scroll')`,
      'a new chat focused beside the read chat',
    )
    // The new chat has the focus and no thread: the read chat beside it does not move.
    await window.eval('document.activeElement.blur()')
    await pageKey(window, 'PageUp')
    await pageKey(window, 'PageUp')
    expect((await place(window, 30, 'false')).fromEnd).toBeLessThan(3)
    // Once a click in the read chat gives it the focus, it is the one that pages.
    const { x, y } = await window.eval<{ x: number; y: number }>(`(() => {
      const r = document.querySelector('[data-pane-active="false"] .thread-scroll').getBoundingClientRect()
      return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) }
    })()`)
    for (const type of ['mousePressed', 'mouseReleased'])
      // oxlint-disable-next-line no-await-in-loop -- press, then release
      await window.page.call('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1 })
    await window.waitFor(
      `!!document.querySelector('[data-pane-active="true"] .thread-scroll')`,
      'the read chat focused',
    )
    const start = await place(window, 2)
    await pageKey(window, 'PageUp')
    expect(Math.abs((await place(window)).fromEnd - start.height)).toBeLessThan(3)
  })
}, 180_000)
