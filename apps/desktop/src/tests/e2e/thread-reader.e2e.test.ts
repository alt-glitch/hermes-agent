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
