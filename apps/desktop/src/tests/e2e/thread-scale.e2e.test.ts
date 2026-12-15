/**
 * A long chat at scale, in the real app against the real backend: read back to its first message
 * page by page, then send and watch a long reply stream. The thread stays bounded the whole way
 * (main bounds it with its transcript window and content-visibility; the rewrite windows turns on
 * main's list library), so a chat read back through hundreds of turns costs what a short one does.
 */

import { Database } from 'bun:sqlite'
import { afterEach, expect, test } from 'bun:test'
import { join } from 'node:path'

import { guard, sendPrompt } from './conversation.e2e.test'
import { World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const PROMPTS = 300

/** A stored reply with the parts a real one has: a paragraph, a list and a fenced block. */
const reply = (n: number): string =>
  [
    `Answer ${n} explains the step in a short paragraph of plain prose.`,
    `- the first point of answer ${n}\n- the second point\n- the third point`,
    `\`\`\`python\ndef step_${n}():\n    return ${n}\n\`\`\``,
  ].join('\n\n')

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
      db.run(`UPDATE sessions SET message_count=${PROMPTS * 2 + 2},title='The long chat' WHERE rowid=1`)
    })()
  } finally {
    db.close()
  }
}

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`
const turns = "document.querySelectorAll('.thread-turn').length"
const elements = "document.querySelectorAll('.thread-scroll *').length"

/** What a window of turns may hold: the view, the list's overscan and the turn kept in focus. An
 * unwindowed thread of this chat mounts every turn read in (300 turns, ~9,000 elements). */
const MOST_TURNS = 30
const MOST_ELEMENTS = 1_500

const END = 'STREAMEDREPLYEND'
/** Prose that never repeats a phrase (a repeated sentence is a model stuck in a loop to the product,
 * which stops it): words from a fixed 32-bit pseudo-random sequence, a paragraph every 40 words. */
const prose = (words: number): string => {
  const syllables = 'ba be bi bo bu da de di do du ka ke ki ko ku la le li lo lu ma me mi mo mu'.split(' ')
  let seed = 12345
  const next = (): number => (seed = (Math.imul(seed, 1103515245) + 12345) & 0x7fffffff)
  const out: string[] = []
  for (let i = 0; i < words; i++) {
    let word = ''
    for (let n = 2 + (next() % 3); n > 0; n--) word += syllables[next() % syllables.length]
    out.push(word + (i % 40 === 39 ? '.\n\n' : ' '))
  }
  return out.join('')
}
const LONG_REPLY = prose(5_000) + END

test('portal: a long chat read back to its first message and a long reply after it stay bounded', async () => {
  const w = await World.create([{ text: LONG_REPLY }], { aux: 'A titled chat' })
  world = w
  seedLong(w)
  const window = await w.launch()
  await guard(w, window, 'thread-scale-portal', async () => {
    await window.waitFor(
      `[...document.querySelectorAll('.portal-session-open')].some(b => b.innerText.includes('The long chat'))`,
      'the long chat row',
    )
    await window.eval(
      `[...document.querySelectorAll('.portal-session-open')].find(b => b.innerText.includes('The long chat')).click()`,
    )
    await window.waitFor(has(`Question ${PROMPTS}`), 'the newest turn')
    expect(await window.eval<number>(turns)).toBeLessThanOrEqual(MOST_TURNS)

    // Read back page by page to the first message, as a reader pressing "Show earlier" at the top.
    let pages = 0
    for (; pages < 40; pages++) {
      // oxlint-disable-next-line no-await-in-loop -- each page waits for the one before it
      const more = await window.eval<boolean>(`(() => {
        document.querySelector('.thread-scroll').scrollTop = 0
        const button = document.querySelector('.thread-earlier button')
        if (!button) return false
        if (!button.disabled) button.click()
        return true
      })()`)
      if (!more) break
      // oxlint-disable-next-line no-await-in-loop
      await window.waitFor(
        `!document.querySelector('.thread-earlier button[aria-busy="true"]')`,
        'the earlier page',
      )
      // oxlint-disable-next-line no-await-in-loop
      expect(await window.eval<number>(turns)).toBeLessThanOrEqual(MOST_TURNS)
    }
    expect(pages).toBeGreaterThan(5)
    await window.eval("document.querySelector('.thread-scroll').scrollTop = 0")
    await window.waitFor(has('Question 0'), 'the first message')
    expect(await window.eval<number>(turns)).toBeLessThanOrEqual(MOST_TURNS)
    expect(await window.eval<number>(elements)).toBeLessThan(MOST_ELEMENTS)

    // Send from up there: the reader stays in history (main's run-start rule), goes down to watch,
    // and the reply streams to its end with the thread still bounded.
    await sendPrompt(window, 'Write the long answer')
    await window.waitFor("!!document.querySelector('.thread-jump-bottom')", 'the jump to the end')
    await window.click('.thread-jump-bottom')
    await window.waitFor(has(END), 'the end of the long reply')
    await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
    expect(await window.eval<number>(turns)).toBeLessThanOrEqual(MOST_TURNS)
    expect(
      await window.eval<number>(
        `(() => { const s = document.querySelector('.thread-scroll'); return s.scrollHeight - s.scrollTop - s.clientHeight })()`,
      ),
    ).toBeLessThan(8)
  })
}, 180_000)
