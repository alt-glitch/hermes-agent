/**
 * The conversation flows a user meets, in the real app against the real backend and the fake
 * model, in Portal: open a stored chat; resume after a restart; stop a reply; approve a
 * command; answer a clarifying question; switch chats mid-stream and come back; attach a file;
 * see a failed turn's words.
 */

import { Database } from 'bun:sqlite'
import { afterEach, expect, test } from 'bun:test'
import {
  appendFileSync,
  copyFileSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  renameSync,
  writeFileSync,
} from 'node:fs'
import { join } from 'node:path'

import { field, isJson, isJsonArray } from '@hermes/wire'

import { guard, sendPrompt } from './conversation.e2e.test'
import { World, type AppWindow, type Step } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`

/**
 * A reader's scroll up begins with a wheel turn (or a touch): use-stick-to-bottom, main's follower,
 * lets go of the end on that event at once. A script's scrollTop alone reaches the library only as
 * a scroll event it ignores while the content is resizing (the windowed list measuring the turns
 * the scroll mounts), and the follower takes the reader back to the end. Not within 64 px of the top,
 * where a wheel turn up reads the previous page in.
 */
const upFirst = (view: string): string =>
  `if (${view}.scrollTop >= 64) ${view}.dispatchEvent(new WheelEvent('wheel', { deltaY: -1, bubbles: true }))`

/** Scroll the thread to `top` as a reader does (`upFirst`). */
const readTo = (top: number): string =>
  `(() => { const view = document.querySelector('.thread-scroll'); ${upFirst('view')}; view.scrollTop = ${top}; return true })()`

/**
 * Every prompt the open thread holds, in order, read as a reader would: the thread is windowed (only
 * the turns near the viewport are drawn), so scroll it from its top to its end half a view at a time
 * and collect the prompts each view draws, by their stored id. Leaves the thread scrolled to its end.
 */
const allPrompts = (window: AppWindow): Promise<string[]> =>
  window.eval<string[]>(`(async () => {
    const view = document.querySelector('.thread-scroll')
    const settle = () => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))
    const seen = new Map()
    ${upFirst('view')}
    view.scrollTop = 0
    for (let step = 0; step < 400; step++) {
      await settle()
      for (const row of view.querySelectorAll('.prompt-row'))
        if (!seen.has(row.dataset.messageId)) seen.set(row.dataset.messageId, row.querySelector('.prompt-text')?.innerText ?? '')
      if (view.scrollTop + view.clientHeight >= view.scrollHeight - 1) break
      view.scrollTop += Math.max(100, view.clientHeight / 2)
    }
    return [...seen.values()]
  })()`)

/** Click the list row whose title is `title`. */
const openRow = async (window: AppWindow, title: string): Promise<void> => {
  await window.waitFor(
    `[...document.querySelectorAll('.portal-session-open')].some(b => b.innerText.trim() === ${JSON.stringify(title)})`,
    `the row ${title}`,
  )
  await window.eval(
    `[...document.querySelectorAll('.portal-session-open')].find(b => b.innerText.trim() === ${JSON.stringify(title)}).click()`,
  )
}

/** Click the button whose accessible name is `name`. */
/** Click the control named `name`, or, for a named box that holds its control (a status bar chip), `target`. */
const press = async (window: AppWindow, name: string, target?: string): Promise<void> => {
  const selector = target ?? `[aria-label=${JSON.stringify(name)}]`
  await window.waitFor(`!!document.querySelector(${JSON.stringify(selector)})`, `the ${name} button`)
  await window.click(selector)
}

const run = (
  name: string,
  steps: readonly Step[],
  body: (w: World, window: AppWindow) => Promise<void>,
  setup?: (w: World) => void,
) => {
  test(`portal: ${name}`, async () => {
    const w = await World.create(steps, { aux: 'A titled chat' })
    world = w
    setup?.(w)
    const window = await w.launch()
    if (process.env['E2E_SCROLL_TRACE'])
      await window.eval(`(() => {
        const proto = Element.prototype
        const desc = Object.getOwnPropertyDescriptor(proto, 'scrollTop')
        const note = (el, how, v) => { if (el.classList?.contains('thread-scroll')) console.warn('SCROLLW ' + how + ' ' + Math.round(el.scrollTop) + '->' + Math.round(v) + ' ' + (new Error().stack || '').split('\\n').slice(2, 7).map(l => l.trim()).join(' | ')) }
        Object.defineProperty(proto, 'scrollTop', { get: desc.get, set(v) { note(this, 'set', v); desc.set.call(this, v) }, configurable: true })
        const to = proto.scrollTo
        proto.scrollTo = function (...a) { note(this, 'to', typeof a[0] === 'object' ? a[0].top : a[1]); return to.apply(this, a) }
        const by = proto.scrollBy
        proto.scrollBy = function (...a) { note(this, 'by', this.scrollTop + (typeof a[0] === 'object' ? a[0].top : a[1])); return by.apply(this, a) }
        return true
      })()`)
    await guard(w, window, `${name.replaceAll(' ', '-')}-portal`, () => body(w, window))
  }, 120_000)
}

run(
  'open a stored chat and see its history',
  [{ text: 'The stored answer.' }],
  async (_w, window) => {
    await openRow(window, 'What was stored?')
    await window.waitFor(has('The stored answer.'), 'the stored reply')
    expect(await window.eval<boolean>(has('What was stored?'))).toBe(true)
  },
  w => w.seed('What was stored?'),
)

run(
  'branch a stored chat from a reply into a new chat',
  [{ text: 'The stored answer.' }],
  async (_w, window) => {
    await openRow(window, 'What was stored?')
    await window.waitFor(has('The stored answer.'), 'the stored reply')
    const before = await window.eval<string>('location.hash')
    await press(window, 'Branch in new chat')
    await window.waitFor(
      `location.hash !== ${JSON.stringify(before)} && /^#\\/\\d{8}_/.test(location.hash)`,
      'the branch opened',
    )
    await window.waitFor(has('The stored answer.'), 'the reply in the branch')
    expect(await window.eval<boolean>(has('What was stored?'))).toBe(true)
  },
  w => w.seed('What was stored?'),
)

test('portal: the context meter shows the measured turn after restart and clears on a new chat', async () => {
  const w = await World.create([{ text: 'A measured response.' }], { aux: 'Measured chat' })
  world = w
  appendFileSync(join(w.home, 'config.yaml'), '  context_length: 64000\n')
  const meter = '[data-status-item="context-usage"] button'
  const panel = '[data-slot="context-usage-panel"]'
  const reading = `document.querySelector('${meter}')?.innerText.trim() === '15/64K'`
  const first = await w.launch()
  await guard(w, first, 'usage-live', async () => {
    await sendPrompt(first, 'Check this reading')
    await first.waitFor(has('A measured response.'), 'the measured reply')
    await first.waitFor(reading, 'measured context, distinct from the local estimate')
    await first.click(meter)
    await first.waitFor(`!!document.querySelector('${panel}') && ${has('15 / 64K Tokens')}`, 'usage panel')
    expect(await first.eval(has('Tool definitions'))).toBe(true)
    expect(await first.eval(has('Provider reading'))).toBe(true)
    expect(await first.eval(has('Estimated by category'))).toBe(true)
    expect(await first.eval(has('Conversation'))).toBe(true)
    await first.screenshot(join(w.dir, 'context-panel.png'))
    await first.press('Escape')
    await first.waitFor(`!document.querySelector('${panel}')`, 'dismissed with Escape')
  })
  const second = await w.launch()
  await guard(w, second, 'usage-resume', async () => {
    await openRow(second, 'Measured chat')
    await second.waitFor(reading, 'same provider reading after reconnect')
    await second.click(meter)
    await second.waitFor(`!!document.querySelector('${panel}')`, 'reopened after restart')
    await second.press('Escape')
    await second.click('.portal-new-session-main')
    await second.waitFor(`!document.querySelector('${meter}')`, 'no stale reading on a new chat')
  })
}, 120_000)

const thousands = (value: string) => {
  const match = /~([\d.]+)K/.exec(value)
  if (!match) throw new Error('Expected a local estimate in thousands, got ' + value)
  return Number(match[1])
}

test('portal: context meter confirms once, refreshes and keeps earlier messages after compaction', async () => {
  const w = await World.create([{ text: 'Opening answer' }], { aux: '## Goal\nKeep the notes.' })
  world = w
  seedTimeline(w)
  const db = new Database(join(w.home, 'state.db'))
  try {
    db.run("UPDATE messages SET content=content||? WHERE role='assistant' AND id BETWEEN 6 AND 36", [
      ' details'.repeat(700),
    ])
  } finally {
    db.close()
  }
  const before = w.requests().length
  const app = await w.launch()
  await guard(w, app, 'context-compact', async () => {
    await openRow(app, 'Earliest question')
    const reading = `document.querySelector('[aria-label="Context usage"]')?.innerText`
    const dialog = `document.querySelector('.app-dialog')`
    await app.waitFor(`!!${reading}`, 'context before compression')
    const used = await app.eval<string>(reading)
    const local = `document.querySelector('.portal-usage-source + .portal-usage-source span:last-child')?.textContent`
    const ask = async () => {
      await press(app, 'Context usage', '[data-status-item="context-usage"] button')
      await app.waitFor(has('Provider reading + estimate'), 'opening turn plus the seeded rows')
      const estimate = await app.eval<string>(local)
      await press(app, 'Compact conversation')
      await app.waitFor(`${dialog}?.innerText.includes('Earliest question')`, 'confirmation names the chat')
      expect(await app.eval(`!!document.querySelector('[data-slot="context-usage-panel"]')`)).toBe(false)
      return estimate
    }
    const original = await ask()
    await app.press('Escape')
    await app.waitFor(`!${dialog}`, 'cancelled without sending')
    expect(w.requests().length).toBe(before)
    expect(await ask()).toBe(original)
    await app.click('.app-dialog-footer button:last-child')
    await app.waitFor(`!${dialog} && !!${reading} && ${reading} !== ${JSON.stringify(used)}`, 'new reading')
    // The provider measured the opening turn only. Compare like-for-like local totals.
    await press(app, 'Context usage', '[data-status-item="context-usage"] button')
    await app.waitFor(has('Local estimate'), 'retired provider measurement')
    const estimated = await app.eval<string>(local)
    expect(thousands(estimated)).toBeLessThan(thousands(original))
    expect(thousands(await app.eval<string>(reading))).toBe(thousands(estimated))
    await app.press('Escape')
    await app.waitFor(has('Reply 62'), 'recent reply still visible')
    expect(
      w
        .requests()
        .slice(before)
        .filter(r => r.body['messages']),
    ).toHaveLength(1)
    await app.screenshot(join(w.dir, 'context-compacted.png'))
  })
  const saved = new Database(join(w.home, 'state.db'), { readonly: true })
  try {
    expect(
      saved.query('SELECT count(*) AS n FROM messages WHERE active=1 AND _compressed_summary=1').get(),
    ).toEqual({ n: 1 })
    expect(
      saved.query("SELECT content FROM messages WHERE compacted=1 AND message_uid='question-4'").get(),
    ).toEqual({ content: 'Question 4' })
    expect(
      saved.query("SELECT content FROM messages WHERE active=1 AND message_uid='question-10'").get(),
    ).toEqual({ content: 'Question 10' })
  } finally {
    saved.close()
  }
  const resumed = await w.launch()
  await guard(w, resumed, 'context-resumed', async () => {
    await openRow(resumed, 'Earliest question')
    await resumed.waitFor(has('Question 62'), 'recent questions')
    expect(await allPrompts(resumed)).toEqual(Array.from({ length: 25 }, (_, n) => 'Question ' + (n + 38)))
    await resumed.click('.timeline-tick[aria-label="Show earlier messages"]')
    await resumed.waitFor(has('Question 13'), 'previous page')
    expect(await allPrompts(resumed)).toHaveLength(50)
    await resumed.eval(readTo(0))
    await resumed.click('.thread-earlier button')
    await resumed.waitFor(`!document.querySelector('.thread-earlier')`, 'oldest page')
    expect(await allPrompts(resumed)).toEqual([
      'Earliest question',
      ...Array.from({ length: 62 }, (_, n) => 'Question ' + (n + 1)),
    ])
  })
}, 120_000)

test(`portal: resume after the app restarts`, async () => {
  const w = await World.create([{ text: 'Kept across restarts.' }], { aux: 'Restart chat' })
  world = w
  const first = await w.launch()
  await guard(w, first, `restart-first-portal`, async () => {
    await sendPrompt(first, 'Remember this')
    await first.waitFor(has('Kept across restarts.'), 'the reply')
    await first.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
  })
  const second = await w.launch()
  await guard(w, second, `restart-second-portal`, async () => {
    await openRow(second, 'Restart chat')
    await second.waitFor(has('Kept across restarts.'), 'the reply after the restart')
    expect(await second.eval<boolean>(has('Remember this'))).toBe(true)
  })
}, 120_000)

const LONG = Array.from({ length: 80 }, (_, i) => `word${i}`).join(' ')

const TALL = Array.from({ length: 150 }, (_, i) => `para${i}`).join('\n\n')

/** How far the transcript sits from its end, in pixels. */
const fromEnd = `(() => { const s = document.querySelector('.thread-scroll'); return s.scrollHeight - s.scrollTop - s.clientHeight })()`

// main's transcript follows a streaming reply only while the reader is at the end (use-stick-to-bottom);
// scrolling up to read must not be undone by the next delta.
run(
  'scroll up while a reply streams and stay there',
  [{ text: TALL, chunk_delay: 0.03 }],
  async (_w, window) => {
    await sendPrompt(window, 'Write a tall answer')
    await window.waitFor(has('para100'), 'the reply to fill the view')
    // The transcript itself scrolls (the reply is taller than the view), and sits at its end.
    expect(
      await window.eval<number>(
        `(() => { const s = document.querySelector('.thread-scroll'); return s.scrollHeight - s.clientHeight })()`,
      ),
    ).toBeGreaterThan(200)
    await window.waitFor(`${fromEnd} < 8`, 'the transcript at its end')
    await window.eval(
      `(() => { const s = document.querySelector('.thread-scroll'); s.dispatchEvent(new WheelEvent('wheel', { deltaY: -2000, bubbles: true })); s.scrollTop = 0; return true })()`,
    )
    await window.waitFor(has('para149'), 'the reply to finish')
    await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
    expect(await window.eval<number>(`document.querySelector('.thread-scroll').scrollTop`)).toBeLessThan(40)
  },
)

// A short scroll up, still inside the reply that streams: the windowed list must not follow the
// reply's growth either (it sits a line from the end, not at it).
run(
  'scroll up a little while a reply streams and stay there',
  [{ text: TALL, chunk_delay: 0.03 }],
  async (_w, window) => {
    await sendPrompt(window, 'Write a tall answer')
    await window.waitFor(has('para100'), 'the reply to fill the view')
    // At the end in a drawn frame: read between a redraw and the next frame, the end has grown and the
    // follower has not moved yet (it moves before that frame is painted).
    await window.waitFor(`${fromEnd} < 8`, 'the transcript at its end')
    const top = await window.eval<number>(
      `(() => { const s = document.querySelector('.thread-scroll'); s.dispatchEvent(new WheelEvent('wheel', { deltaY: -40, bubbles: true })); s.scrollTop -= 40; return s.scrollTop })()`,
    )
    await window.waitFor(has('para149'), 'the reply to finish')
    await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
    expect(
      Math.abs((await window.eval<number>(`document.querySelector('.thread-scroll').scrollTop`)) - top),
    ).toBeLessThan(2)
  },
)

// The follower moves in the frame after the reply grows (use-stick-to-bottom scrolls on the next
// animation frame, as in main), so a frame may show the reader behind the end by what that frame
// added; never by more, or the follower has let go or the end it keeps sits short of the real one.
// Sampled in every frame the content resizes, after the follower's own observer, before paint.
run(
  'a reply streamed at the end is followed in every drawn frame',
  [{ text: TALL, chunk_delay: 0.03 }],
  async (_w, window) => {
    await sendPrompt(window, 'Write a tall answer')
    await window.waitFor(
      `(() => { const s = document.querySelector('.thread-scroll'); return !!s && s.scrollHeight - s.clientHeight > 200 })()`,
      'the reply to fill the view',
    )
    await window.waitFor(`${fromEnd} < 8`, 'the transcript at its end')
    await window.eval(`(() => {
      const s = document.querySelector('.thread-scroll')
      const out = { frames: 0, worst: 0, behind: 0, grown: 0, start: s.clientHeight }
      let height = s.scrollHeight
      new ResizeObserver(() => {
        const grown = Math.max(0, s.scrollHeight - height)
        height = s.scrollHeight
        const behind = s.scrollHeight - s.scrollTop - s.clientHeight
        out.frames += 1
        if (behind - grown > out.worst)
          Object.assign(out, {
            worst: behind - grown,
            behind,
            grown,
            streaming: !!document.querySelector('[aria-label="Stop"]'),
            height: s.clientHeight,
            at: out.frames,
          })
      }).observe(document.querySelector('.thread-body'))
      globalThis.followSample = out
      return true
    })()`)
    await window.waitFor(has('para149'), 'the reply to finish')
    await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
    const sample = await window.eval<{ frames: number; worst: number; behind: number; grown: number }>(
      'globalThis.followSample',
    )
    expect(sample.frames).toBeGreaterThan(5)
    // The worst frame, whole, when it fails.
    expect(sample.worst < 8 ? null : sample).toBeNull()
    await window.waitFor(`${fromEnd} < 8`, 'the last line in view')
  },
)

/** A reply of tall blocks (code fences of 24 lines): four of them are taller than the view. */
const BLOCKS = Array.from(
  { length: 14 },
  (_block, b) =>
    '```\n' + Array.from({ length: 24 }, (_line, l) => `block ${b} line ${l}`).join('\n') + '\n```',
).join('\n\n')

// A streaming reply lays out its last four blocks and lets older ones skip layout while out of view
// (85b364bfd3): a block that leaves the last four above a reader who stopped a little short of the
// end must keep the height it was drawn at, or what the reader looks at jumps up (the thread does not
// anchor its scroll: overflow-anchor is off for the windowed list).
run(
  'a reader a little short of a streaming end sees nothing above them move',
  [{ text: BLOCKS, chunk_delay: 0.03 }],
  async (_w, window) => {
    await sendPrompt(window, 'Write tall blocks')
    await window.waitFor(has('block 6 line 23'), 'the reply to fill the view')
    await window.waitFor(`${fromEnd} < 8`, 'the transcript at its end')
    // A little short of the end, inside the last blocks: the block above the viewport leaves the
    // last four while the reader stays here.
    await window.eval(`(() => {
      const s = document.querySelector('.thread-scroll')
      s.dispatchEvent(new WheelEvent('wheel', { deltaY: -120, bubbles: true }))
      s.scrollTop -= 120
      const top = s.getBoundingClientRect().top
      const blocks = [...document.querySelectorAll('.reply-live > *')]
      const seen = blocks.find(b => b.getBoundingClientRect().bottom > top + 40)
      const out = { frames: 0, moved: 0, from: seen.getBoundingClientRect().top - top }
      const look = () => {
        if (!seen.isConnected || !document.querySelector('.reply-live')) return
        out.frames += 1
        out.moved = Math.max(out.moved, Math.abs(seen.getBoundingClientRect().top - top - out.from))
        requestAnimationFrame(look)
      }
      requestAnimationFrame(look)
      globalThis.anchorSample = out
      return true
    })()`)
    await window.waitFor(has('block 13 line 23'), 'the reply to finish')
    await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
    const sample = await window.eval<{ frames: number; moved: number }>('globalThis.anchorSample')
    expect(sample.frames).toBeGreaterThan(5)
    expect(sample.moved < 2 ? null : sample).toBeNull()
  },
)

run('stop a reply while it streams', [{ text: LONG, chunk_delay: 0.15 }], async (_w, window) => {
  await sendPrompt(window, 'Write a long answer')
  await window.waitFor(has('word2'), 'the reply to start streaming')
  await press(window, 'Stop')
  await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to stop')
  await window.waitFor(has('Response stopped'), 'the stopped marker')
  expect(await window.eval<boolean>(has('word79'))).toBe(false)
})

run(
  'approve a command from the approval card',
  [
    { tool_calls: [{ name: 'terminal', arguments: { command: 'rm -rf build-output/' } }] },
    { text: 'The folder is gone.' },
  ],
  async (_w, window) => {
    await sendPrompt(window, 'Clean the build folder.')
    await window.waitFor(`!!document.querySelector('.approval-card')`, 'the approval card', 60_000)
    expect(await window.eval<string>(`document.querySelector('.approval-detail').innerText`)).toContain(
      'rm -rf build-output/',
    )
    await window.click('.approval-run')
    await window.waitFor(has('The folder is gone.'), 'the reply after approving')
    await window.waitFor(`!document.querySelector('.approval-card')`, 'the card to leave')
  },
)

run(
  'an approval nobody answers expires and its card leaves',
  [
    { tool_calls: [{ name: 'terminal', arguments: { command: 'rm -rf build-output/' } }] },
    { text: 'The command was not run.' },
  ],
  async (w, window) => {
    await sendPrompt(window, 'Clean the build folder.')
    await window.waitFor(`!!document.querySelector('.approval-card')`, 'the approval card', 60_000)
    // The server closes it at `expires_at` (`prompt.closed{expired}`); nobody clicks.
    await window.waitFor(`!document.querySelector('.approval-card')`, 'the card to leave', 30_000)
    await window.waitFor(has('The command was not run.'), 'the reply after the expiry')
    const last = w.requests().findLast(r => r.body['stream'] === true)
    expect(JSON.stringify(last?.body['messages'])).toContain('rm -rf build-output/')
  },
  w => appendFileSync(join(w.home, 'config.yaml'), 'approvals:\n  timeout: 3\n'),
)

run(
  'what a background review saved shows once as its note',
  [
    { text: 'Noted.' },
    {
      tool_calls: [
        {
          name: 'memory',
          arguments: { target: 'user', operations: [{ action: 'add', content: 'Likes green tea.' }] },
        },
      ],
    },
    { text: 'Saved.' },
  ],
  async (_w, window) => {
    await sendPrompt(window, 'I like green tea.')
    await window.waitFor(has('Noted.'), 'the reply')
    await window.waitFor(`!!document.querySelector('.review-note')`, 'the review note', 60_000)
    const note = await window.eval<string>(`document.querySelector('.review-note').innerText`)
    expect(note).toContain('Self-improvement review')
    expect(note).not.toContain('\u{1F4BE}')
    expect(await window.eval<number>(`document.querySelectorAll('.review-note').length`)).toBe(1)
  },
  w =>
    appendFileSync(
      join(w.home, 'config.yaml'),
      'memory:\n  nudge_interval: 1\nskills:\n  creation_nudge_interval: 0\n',
    ),
)

run(
  'the backend stops: the toast restarts it and the chat goes on',
  [{ text: 'First answer.' }, { text: 'Second answer.' }],
  async (w, window) => {
    await sendPrompt(window, 'First prompt')
    await window.waitFor(has('First answer.'), 'the first answer')
    await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
    process.kill(w.backendPid(), 'SIGKILL')
    // Main notices after three missed health probes, 5 s apart.
    await window.waitFor(has('Hermes stopped working in the background'), 'the toast', 45_000)
    await window.click('.toast-action')
    await window.waitFor(`!${has('Hermes stopped working in the background')}`, 'the toast to leave')
    // The new server takes a few seconds to start; a send before it answers is refused and its
    // words stay in the composer, so Enter again until one is taken.
    await sendPrompt(window, 'Second prompt')
    const deadline = Date.now() + 60_000
    let presses = 0
    while (!(await window.eval<boolean>(has('Second answer.')))) {
      if (Date.now() > deadline) throw new Error('timed out waiting for the restarted backend')
      await Bun.sleep(2_000)
      const waiting = await window.eval<boolean>(
        `!!document.querySelector('[data-composer-input]')?.value || !!document.querySelector('[data-composer-input]')?.innerText?.trim()`,
      )
      if (waiting) {
        presses += 1
        await window.press('Enter')
      }
    }
    expect(presses).toBeLessThan(30)
    const replies = w.requests().filter(({ body }) => body['stream'] === true)
    expect(replies).toHaveLength(2)
    expect(JSON.stringify(replies[1]?.body['messages'])).toContain('Second prompt')
  },
)

run(
  'answer a clarifying question',
  [
    {
      tool_calls: [
        {
          name: 'clarify',
          arguments: { questions: [{ question: 'Which colour?', choices: ['Red', 'Blue'] }] },
        },
      ],
    },
    { text: 'Blue it is.' },
  ],
  async (w, window) => {
    await sendPrompt(window, 'Paint it')
    await window.waitFor(`!!document.querySelector('.clarify-card')`, 'the clarify card', 60_000)
    await window.eval(
      `[...document.querySelectorAll('.clarify-choice')].find(l => l.innerText.includes('Blue')).querySelector('input').click()`,
    )
    await window.eval(`document.querySelector('.clarify-card button[type=submit]').click()`)
    await window.waitFor(has('Blue it is.'), 'the reply after answering')
    const tool = w.requests().flatMap(r => (r.body['messages'] as { role: string; content: unknown }[]) ?? [])
    expect(JSON.stringify(tool.filter(m => m.role === 'tool'))).toContain('Blue')
  },
)

const secretInput = (name: string) => `.secret-card input[type=password][aria-label="${name}"]`

run(
  'save a skill key and skip the next one',
  [{ tool_calls: [{ name: 'skill_view', arguments: { name: 'demo-keyed' } }] }, { text: 'Setup checked.' }],
  async (w, window) => {
    const token = 'synthetic-desktop-example'
    await sendPrompt(window, 'Open the demo skill')
    await window.waitFor(`!!document.querySelector('${secretInput('DEMO_KEY')}')`, 'the first key', 60_000)
    await window.eval(`document.querySelector('${secretInput('DEMO_KEY')}').focus()`)
    await window.type(token)
    await window.press('Enter')
    await window.waitFor(`!!document.querySelector('${secretInput('OTHER_KEY')}')`, 'the second key')
    expect(await window.eval<string>(`document.querySelector('${secretInput('OTHER_KEY')}').value`)).toBe('')
    await window.click('.secret-card button[type=button]')
    await window.waitFor(has('Setup checked.'), 'the response after skipping')
    const env = readFileSync(join(w.home, '.env'), 'utf8')
    expect(env).toContain(`DEMO_KEY=${token}`)
    expect(env).not.toContain('OTHER_KEY')
    expect(JSON.stringify(w.requests())).not.toContain(token)
    expect(await window.eval<boolean>(has(token))).toBe(false)
    expect(w.output + window.page.logs.join('')).not.toContain(token)
  },
  w => {
    const dir = join(w.home, 'skills', 'demo-keyed')
    mkdirSync(dir, { recursive: true })
    writeFileSync(
      join(dir, 'SKILL.md'),
      '---\nname: demo-keyed\ndescription: Demo\nrequired_environment_variables: [DEMO_KEY, OTHER_KEY]\n---\nExample.\n',
    )
  },
)

run(
  'switch chats mid-stream and come back',
  [{ text: 'Stored before.' }, { text: LONG, chunk_delay: 0.05 }],
  async (_w, window) => {
    await sendPrompt(window, 'Stream for a while')
    await window.waitFor(has('word2'), 'the stream to start')
    await openRow(window, 'An older chat')
    await window.waitFor(has('Stored before.'), 'the other chat')
    await window.waitFor(`!${has('word2')}`, 'the first chat to be gone from view')
    await openRow(window, 'A titled chat')
    await window.waitFor(has('word79'), 'the whole reply after coming back', 60_000)
    const words = await window.eval<string>(`document.querySelector('.response-text')?.innerText ?? ''`)
    expect(words.split('word5 ').length).toBe(2)
  },
  w => w.seed('An older chat'),
)

run(
  'a failed turn says what failed and offers the fix main offers: a rejected key opens Keys, Retry runs it again',
  [{ status: 401, error: 'invalid api key' }, { text: 'Fine now.' }],
  async (_w, window) => {
    await sendPrompt(window, 'Try to answer')
    const card = '[data-slot=aui_error-card]'
    // main's card for a provider that rejected its key (agent/error_surface.py + lib/error-surface.ts),
    // once the turn's end arrives with its classified failure (the stored failed row can come first).
    const title = `document.querySelector('${card} .aui-error-card-title')?.innerText`
    await window.waitFor(`${title} === 'custom rejected your API key'`, 'the failure', 60_000)
    expect(await window.eval<number>(`document.querySelectorAll('${card}').length`)).toBe(1)
    expect(await window.eval<string>(`document.querySelector('${card}').dataset.severity`)).toBe('blocking')
    const actions = `[...document.querySelectorAll('${card} .aui-error-btn')].map(b => b.dataset.action)`
    expect(await window.eval<string[]>(actions)).toEqual(['update_api_key', 'retry'])
    await window.click(`${card} .aui-error-card-toggle`)
    await window.waitFor(`!document.querySelector('${card} .aui-error-details').hidden`, 'the error details')
    await window.screenshot(`${world?.dir}/failed-portal.png`)
    const chat = await window.eval<string>('location.hash')
    await window.click(`${card} [data-action=update_api_key]`)
    await window.waitFor(
      `location.hash.includes('tab=providers') && location.hash.includes('pview=keys')`,
      'Keys',
    )
    await window.eval(`location.hash = ${JSON.stringify(chat)}`)
    await window.waitFor(`!!document.querySelector('${card} [data-action=retry]')`, 'the card again')
    await window.click(`${card} [data-action=retry]`)
    await window.waitFor(has('Fine now.'), 'the retried answer', 60_000)
    expect(await window.eval<boolean>(`!document.querySelector('${card}')`)).toBe(true)
  },
)

run(
  "a reply cut at the output cap reads as main's cut-off card, and Continue sends continue",
  [
    // main's length continuation asks again three times; a fourth reply cut at the cap ends the turn cut off.
    { text: 'Part one,', finish: 'length' },
    { text: ' part two,', finish: 'length' },
    { text: ' part three,', finish: 'length' },
    { text: ' part four,', finish: 'length' },
    { text: 'Picking up where I left off.' },
  ],
  async (w, window) => {
    await sendPrompt(window, 'Write the long thing')
    const card = '[data-slot=aui_error-card]'
    await window.waitFor(`!!document.querySelector('${card}')`, 'the cut-off card', 60_000)
    expect(await window.eval<string>(`document.querySelector('${card}').dataset.severity`)).toBe('degraded')
    const actions = `[...document.querySelectorAll('${card} .aui-error-btn')].map(b => b.dataset.action)`
    expect(await window.eval<string[]>(actions)).toEqual(['continue'])
    await window.click(`${card} [data-action=continue]`)
    await window.waitFor(has('Picking up where I left off.'), 'the continued reply', 60_000)
    const sent = w.requests().findLast(({ body }) => body['stream'] === true)
    expect(JSON.stringify(sent?.body['messages']).includes('"continue"')).toBe(true)
  },
)

export const dragFile = async (window: AppWindow, file: string) => {
  const target = '[data-composer-input]'
  await window.waitFor(`!!document.querySelector(${JSON.stringify(target)})`, 'the composer')
  const box = await window.eval<{ x: number; y: number }>(
    `(() => { const r = document.querySelector(${JSON.stringify(target)}).getBoundingClientRect(); return { x: r.x + 20, y: r.y + 10 } })()`,
  )
  const data = { items: [], files: [file], dragOperationsMask: 1 }
  for (const type of ['dragEnter', 'dragOver', 'drop'])
    // oxlint-disable-next-line no-await-in-loop -- one drag, in order
    await window.page.call('Input.dispatchDragEvent', { type, x: box.x, y: box.y, data })
}

export const dropFile = async (window: AppWindow, file: string) => {
  await dragFile(window, file)
  await window.waitFor(`!!document.querySelector('.composer-attachment')`, 'the attachment tile')
}

run(
  'a failed draft save cannot lose the latest words when a file arrives',
  [{ text: 'Draft received.' }],
  async (w, window) => {
    const file = join(w.dir, 'notes.txt')
    writeFileSync(file, 'Keep this file')
    await window.eval(`(() => {
      const set = Storage.prototype.setItem
      window.storageFull = true
      Storage.prototype.setItem = function(key, value) {
        if (window.storageFull && key.startsWith('hermes.desktop.draft.v1:'))
          throw new DOMException('Full', 'QuotaExceededError')
        return set.call(this, key, value)
      }
    })()`)
    await sendPrompt(window, 'Keep these words')
    const held = `document.querySelector('[data-composer-input]').innerText.trim()==='Keep these words'`
    await window.waitFor(
      `${held} && !!document.querySelector('.composer-unsaved') && document.querySelector('.portal-composer-send')?.disabled`,
      'unsaved draft stays visible',
    )
    expect(w.requests()).toHaveLength(0)
    await window.eval('window.storageFull = false')
    await dropFile(window, file)
    await window.waitFor(
      `${held} && !document.querySelector('.composer-unsaved')`,
      'the upload saves the latest words with the file',
    )
    await window.click('.portal-composer-send')
    await window.waitFor(has('Draft received.'), 'a single explicit send')
    expect(w.requests().filter(({ body }) => body['stream'] === true)).toHaveLength(1)
  },
)

run(
  'a pending or failed upload holds the draft until explicit retry or removal',
  [{ text: 'Notes received.' }],
  async (w, window) => {
    const file = join(w.dir, 'notes.txt')
    const moved = join(w.dir, 'elsewhere.txt')
    writeFileSync(file, 'My notes')
    await window.eval(`(() => {
    const send = WebSocket.prototype.send
    WebSocket.prototype.send = function(raw) {
      const frame = JSON.parse(raw)
      if (frame.method === 'attachments.add_path' && !window.resumeUpload) {
        window.resumeUpload = () => send.call(this, raw)
        return
      }
      return send.call(this, raw)
    }
  })()`)
    await dragFile(window, file)
    await window.waitFor('!!window.resumeUpload', 'upload in progress')
    await sendPrompt(window, 'Keep the file')
    const blocked = `document.querySelector('[data-composer-input]').innerText.trim()==='Keep the file'
    && document.querySelector('.portal-composer-send')?.disabled`
    await window.waitFor(blocked, 'Enter preserves the draft during upload', 5000)
    renameSync(file, moved)
    await window.eval('window.resumeUpload()')
    await window.waitFor('!!document.querySelector(".composer-upload [role=alert]")', 'file not found')
    await window.press('Enter')
    expect(await window.eval(blocked)).toBe(true)
    expect(w.requests()).toHaveLength(0)
    renameSync(moved, file)
    await window.click('.composer-upload button:first-child')
    await window.waitFor(
      '!!document.querySelector(".composer-attachment") && !document.querySelector(".composer-upload")',
      'retry stages the file',
    )
    await window.click('.portal-composer-send')
    await window.waitFor(has('Notes received.'), 'answer after explicit send')
    expect(await window.eval('document.querySelectorAll("button.prompt-attachment").length')).toBe(1)
    expect(w.requests().filter(({ body }) => body['stream'] === true)).toHaveLength(1)
  },
)

run(
  'typing before a draft notification cannot resend a removed attachment',
  [{ text: 'Words only.' }],
  async (w, window) => {
    const file = join(w.dir, 'withdrawn.txt')
    writeFileSync(file, 'UNSHARED TEXT MARKER')
    await dropFile(window, file)
    // Simulate the shared store moving ahead while this window has not received
    // the other editor's storage event. The file remains visible on this side.
    await window.eval(`(()=>{
    const key=Object.keys(localStorage).find(key=>key.startsWith('hermes.desktop.draft.v1:')&&JSON.parse(localStorage.getItem(key)).files?.[0]?.name==='withdrawn.txt')
    if(!key)throw Error('missing draft')
    const current=JSON.parse(localStorage.getItem(key))
    localStorage.setItem(key,JSON.stringify({...current,files:[]}))
  })()`)
    await sendPrompt(window, 'Keep my words')
    await window.waitFor(
      "!!document.querySelector('.composer-unsaved')&&document.querySelector('.portal-composer-send')?.disabled",
      'review removed attachment before send',
      5000,
    )
    expect(w.requests().filter(({ body }) => body['stream'] === true)).toHaveLength(0)
    await window.screenshot(join(w.dir, 'attachment-conflict.png'))
    expect(await window.eval("!!document.querySelector('.composer-attachment')")).toBe(false)
    await window.click('.composer-unsaved button:first-of-type')
    await window.waitFor(
      "!document.querySelector('.composer-attachment, .composer-unsaved')",
      'use the updated file list',
    )
    expect(await window.text('[data-composer-input]')).toContain('Keep my words')
    await window.click('.portal-composer-send')
    await window.waitFor(has('Words only.'), 'reply without attachment')
    expect(await window.eval('document.querySelectorAll("button.prompt-attachment").length')).toBe(0)
    const requests = w.requests().filter(({ body }) => body['stream'] === true)
    expect(requests).toHaveLength(1)
    expect(JSON.stringify(requests)).not.toContain('UNSHARED TEXT MARKER')
  },
)

run('attach a file by dropping it on the composer', [{ text: 'I read your file.' }], async (w, window) => {
  const file = join(w.dir, 'notes.txt')
  writeFileSync(file, 'attached contents\n')
  await dropFile(window, file)
  expect(await window.eval<string>(`document.querySelector('.composer-attachment')?.innerText`)).toContain(
    'notes.txt',
  )
  await sendPrompt(window, 'Read this')
  await window.waitFor(has('I read your file.'), 'the reply')
  // This text file stays on disk. Images also reach the provider as parts.
  expect(readdirSync(join(w.home, 'attachments')).length).toBe(1)
  expect(await window.eval<number>(`document.querySelectorAll('.composer-attachment').length`)).toBe(0)
  await window.waitFor('!!document.querySelector("button.prompt-attachment:enabled")', 'a stored file')
  await window.click('button.prompt-attachment')
  await window.waitFor(
    'document.querySelector(".library-preview pre")?.textContent.includes("attached contents")',
    'the sent file opens from chat history',
  )
  await window.press('Escape')
  await window.waitFor('!document.querySelector(".library-preview")', 'closed attachment')
})

const expectRefusal = async (window: AppWindow) => {
  await window.waitFor(has('Keeping the folder.'), 'the reply after refusing')
  await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to finish')
  const fold = '.work-fold .scaffold-button[aria-expanded="false"]'
  if (await window.eval<boolean>(`!!document.querySelector('${fold}')`)) await window.click(fold)
  const label = await window.waitFor<string>(
    `document.querySelector('.work-tool[data-end="refused"] .scaffold-label')?.innerText`,
    'the refused command',
  )
  expect(label).toContain('Refused')
  expect(label).toContain('build-output')
}

test(`portal: a refused command stays refused after restart`, async () => {
  const w = await World.create(
    [
      { tool_calls: [{ name: 'terminal', arguments: { command: 'rm -rf build-output/' } }] },
      { text: 'Keeping the folder.' },
    ],
    { aux: 'Keep build' },
  )
  world = w
  const first = await w.launch()
  await guard(w, first, `refuse-first-portal`, async () => {
    await sendPrompt(first, 'Clean the build folder.')
    await first.waitFor(`!!document.querySelector('.approval-card')`, 'the approval card', 60_000)
    await first.click('.approval-actions .approval-button:first-child')
    await expectRefusal(first)
  })
  const second = await w.launch()
  await guard(w, second, `refuse-second-portal`, async () => {
    await openRow(second, 'Keep build')
    await expectRefusal(second)
  })
}, 120_000)

/** The same workflow runs on a seeded session or scripts/compat/desktop_history.py's disposable profile. */

test(`portal: pick up history, approve a tool, send a picture and restart`, async () => {
  const source = process.env['DESKTOP_UI_STAGED_HISTORY']
  if (
    source &&
    readFileSync('/proc/net/dev', 'utf8')
      .split('\n')
      .slice(2)
      .some(line => line.trim() && !line.trim().startsWith('lo:'))
  ) {
    throw new Error('Staged history needs an isolated loopback network')
  }
  const title = 'Picked up history'
  const w = await World.create(
    dir => {
      const target = join(dir, 'build-output')
      if (!/^[/a-zA-Z0-9_.-]+$/.test(target)) throw new Error('Unexpected scratch path')
      mkdirSync(target)
      writeFileSync(join(target, 'scratch.txt'), 'temporary output')
      return [
        ...(source ? [] : [{ text: 'Stored before the app launched.' }]),
        { tool_calls: [{ name: 'terminal', arguments: { command: `rm -rf ${target}` } }] },
        { text: 'Removed temporary files.' },
        { text: 'The image arrived.' },
      ]
    },
    { aux: title },
  )
  world = w
  const config = join(w.home, 'config.yaml')
  const model = readFileSync(config, 'utf8')
  if (source) {
    copyFileSync(join(source, 'state.db'), join(w.home, 'state.db'))
    copyFileSync(join(source, 'config.yaml'), config)
    appendFileSync(config, '\n' + model)
  }
  appendFileSync(config, '  supports_vision: true\nauxiliary:\n  background_review:\n    enabled: false\n')
  if (!source) w.seed(title)
  const first = await w.launch()
  let route = ''
  await guard(w, first, `history-portal`, async () => {
    await openRow(first, title)
    await first.waitFor(`!!document.querySelector('.response-text')`, 'existing reply')
    route = await first.eval<string>('location.hash')
    const before = w.requests().length
    await sendPrompt(first, 'Clean up the temporary output.')
    await first.waitFor(`!!document.querySelector('.approval-card')`, 'the approval card')
    expect(existsSync(join(w.dir, 'build-output', 'scratch.txt'))).toBe(true)
    await first.click('.approval-run')
    await first.waitFor(has('Removed temporary files.'), 'the result after approval')
    expect(existsSync(join(w.dir, 'build-output'))).toBe(false)
    const image = join(w.dir, 'square.png')
    const png = readFileSync(join(import.meta.dir, '../../../../../tests/differential/fixtures/red.png'))
    writeFileSync(image, png)
    await dropFile(first, image)
    await sendPrompt(first, 'What is in this picture?')
    await first.waitFor(has('The image arrived.'), 'the image reply')
    await first.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to finish')
    const requests = w
      .requests()
      .slice(before)
      .filter(r => r.body['tools'])
    const history = requests.at(0)?.body['messages']
    expect(
      isJson(history) && isJsonArray(history) && history.slice(0, -1).some(m => field(m, 'role') === 'user'),
    ).toBe(true)
    const messages = requests.at(-1)?.body['messages']
    const last = isJson(messages) && isJsonArray(messages) ? messages.at(-1) : undefined
    expect(field(last, 'role') === 'user').toBe(true)
    const content = field(last, 'content')
    const parts = isJsonArray(content) ? content : []
    expect(
      parts.some(part => {
        const text = field(part, 'text')
        return typeof text === 'string' && text.startsWith('What is in this picture?')
      }),
    ).toBe(true)
    expect(
      parts.some(part => {
        const url = field(field(part, 'image_url'), 'url')
        return url === `data:image/png;base64,${png.toString('base64')}`
      }),
    ).toBe(true)
    expect(await first.eval<boolean>(`location.hash === ${JSON.stringify(route)}`)).toBe(true)
  })
  const pid = w.backendPid()
  process.kill(pid, 'SIGKILL')
  const second = await w.launch()
  await guard(w, second, `history-reopened-portal`, async () => {
    await openRow(second, title)
    await second.waitFor(has('The image arrived.'), 'the image reply after restart')
    expect(w.backendPid()).not.toBe(pid)
    expect(await second.eval<boolean>(has('Removed temporary files.'))).toBe(true)
    expect(await second.eval<boolean>(`location.hash === ${JSON.stringify(route)}`)).toBe(true)
  })
}, 120_000)

run(
  'follow a running delegation in the spawn tree and open its answer',
  [
    { tool_calls: [{ name: 'delegate_task', arguments: { goal: 'Check the release date' } }] },
    { text: 'Scheduled for Friday.', delay: 2 },
    { text: 'Scheduled for Friday.', delay: 2 },
    { text: 'The date is confirmed.' },
  ],
  async (_w, window) => {
    await sendPrompt(window, 'Ask a worker for the release date.')
    await window.waitFor(`!!document.querySelector('[data-child-state="running"]')`, 'a running worker')
    const parent = await window.eval<string>('location.hash')
    await window.click('[data-agents-toggle]')
    await window.waitFor(`!!document.querySelector('[data-agent="running"]')`, 'the live delegation')
    expect(await window.text('.agent-tree')).toContain('1 active')
    await window.waitFor(`!!document.querySelector('[data-agent="succeeded"]')`, 'the finished worker')
    expect(await window.text('.agent-tree')).not.toContain('1 active')
    await window.click('[data-agent="succeeded"] button')
    await window.waitFor(
      `location.hash !== ${JSON.stringify(parent)} && !location.hash.includes('agents')`,
      'the worker chat',
    )
    await window.waitFor(has('Scheduled for Friday.'), 'the worker response')
    expect(await window.eval(has('Ask a worker for the release date.'))).toBe(false)
  },
)

for (const action of ['stop', 'steer'] as const) {
  const pause = { tool_calls: [{ name: 'terminal', arguments: { command: 'sleep 3' } }] }
  run(
    `${action} one live worker without interrupting the parent`,
    [
      { tool_calls: [{ name: 'delegate_task', arguments: { goal: 'Review the files' } }] },
      pause,
      pause,
      { text: 'Review finished.' },
      { text: 'Review finished.' },
      { text: 'Summary received.' },
    ],
    async (w, window) => {
      await sendPrompt(window, 'Please delegate the review.')
      await window.waitFor(`!!document.querySelector('[data-child-state="running"]')`, 'the review')
      await window.click('[data-agents-toggle]')
      await window.waitFor(
        `document.querySelector('[data-agent="running"]')?.innerText.includes('terminal')`,
        'the worker tool',
      )
      if (action === 'steer') {
        await window.eval(`document.querySelector('.agent-controls input').focus()`)
        await window.type('Include the appendix.')
        await window.press('Enter')
        await window.waitFor(
          `document.querySelector('.agent-controls [role="status"]')?.innerText.includes('Queued')`,
          'steer accepted',
        )
        await window.waitFor(`!!document.querySelector('[data-agent="succeeded"]')`, 'the review to end')
        expect(
          w.requests().some(({ body }) => JSON.stringify(body['messages']).includes('Include the appendix.')),
        ).toBe(true)
      } else {
        await window.click('.agent-controls button[type="button"]')
        await window.waitFor(`!!document.querySelector('[data-agent="interrupted"]')`, 'the worker to stop')
      }
      await window.click('[aria-label="Close agents"]')
      await window.waitFor(has('Review finished.'), 'the parent reply')
    },
  )
}

const checkBackgroundWork = async (window: AppWindow) => {
  await window.waitFor(`!!document.querySelector('[data-process-state="exited"]')`, 'the finished job')
  await window.waitFor(`!!document.querySelector('[data-process-state="signalled"]')`, 'the stopped job')
  await window.waitFor(`!!document.querySelector('[data-child-state="succeeded"]')`, 'the child answer')
  await window.click('[data-process-state="exited"] summary')
  await window.click('[data-child-state="succeeded"] summary')
  const rows = await window.eval<string[]>(
    `[...document.querySelectorAll('[data-process-state], [data-child-state]')].map(row => row.innerText)`,
  )
  expect(rows).toHaveLength(3)
  expect(rows.join(' ')).toContain('exit 3')
  expect(rows.join(' ')).toContain('Stopped by you')
  expect(rows.join(' ')).toContain('Count files in the project')
  expect(rows.join(' ')).toContain('There are 3 files.')
  expect(
    await window.eval(`document.querySelector('[data-process-state="exited"] pre')?.innerText.trim()`),
  ).toBe('short-output')
}

test(`portal: stop a background job and open a delegated chat after restart`, async () => {
  const title = 'Check the project'
  const w = await World.create(
    [
      {
        tool_calls: [
          {
            name: 'terminal',
            arguments: { command: 'echo short-output; sleep 0.3; exit 3', background: true },
          },
          { name: 'terminal', arguments: { command: 'sleep 60', background: true } },
          { name: 'delegate_task', arguments: { goal: 'Count files in the project' } },
        ],
      },
      // The parent and the child race for the next two requests.
      { text: 'There are 3 files.' },
      { text: 'There are 3 files.' },
      { text: 'Finished the count.' },
    ],
    { aux: title },
  )
  world = w
  const first = await w.launch()
  await guard(w, first, `jobs-live-portal`, async () => {
    await sendPrompt(first, 'Start two jobs and delegate the count.')
    const stop = '[data-process-state="running"] button[aria-label="Stop"]'
    await first.waitFor(`!!document.querySelector('[data-process-state="exited"]')`, 'the short job to end')
    await first.waitFor(`!!document.querySelector('${stop}')`, 'the long job to start')
    await first.click(stop)
    await checkBackgroundWork(first)
    await first.screenshot(`${w.dir}/jobs-portal.png`)
  })
  process.kill(w.backendPid(), 'SIGKILL')
  const second = await w.launch()
  await guard(w, second, `jobs-restored-portal`, async () => {
    await openRow(second, title)
    await checkBackgroundWork(second)
    const parent = await second.eval<string>('location.hash')
    await second.click('[data-agents-toggle]')
    await second.waitFor(`!!document.querySelector('[data-agent="succeeded"]')`, 'the restored spawn tree')
    const worker = await second.text('[data-agent="succeeded"]')
    expect(worker).toContain('Count files in the project')
    expect(worker).toContain('There are 3 files.')
    await second.screenshot(`${w.dir}/agents-portal.png`)
    await second.click('[aria-label="Close agents"]')
    await second.waitFor(`location.hash === ${JSON.stringify(parent)}`, 'the original chat')
    await second.waitFor(`!!document.querySelector('[data-child-state="succeeded"]')`, 'the child row')
    await second.click('[data-child-state="succeeded"] button')
    await second.waitFor(`location.hash !== ${JSON.stringify(parent)}`, 'the child route')
    await second.waitFor(
      `document.querySelector('.response-text')?.innerText.includes('There are 3 files.')`,
      'the child transcript',
    )
    await second.waitFor(`!document.querySelector('[data-process-state]')`, 'the parent jobs to leave')
    expect(await second.eval(has('Start two jobs and delegate the count.'))).toBe(false)
  })
}, 120_000)

test(`portal: edit a photo prompt after restart and recover a missing staged file`, async () => {
  const w = await World.create([{ text: 'First picture answer.' }, { text: 'Revised picture answer.' }], {
    aux: 'Photo notes',
  })
  world = w
  appendFileSync(
    join(w.home, 'config.yaml'),
    '  supports_vision: true\nauxiliary:\n  background_review:\n    enabled: false\n',
  )
  const photo = join(w.dir, 'tile.png')
  const bytes = readFileSync(join(import.meta.dir, '../../../../../tests/differential/fixtures/red.png'))
  writeFileSync(photo, bytes)
  const first = await w.launch()
  await guard(w, first, 'photo-first-portal', async () => {
    await dropFile(first, photo)
    writeFileSync(photo, 'replacement bytes')
    await sendPrompt(first, 'What shape?')
    await first.waitFor(has('First picture answer.'), 'first photo answer')
    await first.waitFor(
      'document.querySelector(".prompt-attachment img")?.naturalWidth > 0',
      'staged sent photo despite changed original',
      4000,
    )
    await first.waitFor(
      `!document.querySelector('[aria-label="Stop"]') && ${has('Photo notes')}`,
      'a named chat',
    )
  })
  const directory = join(w.home, 'attachments')
  const id = readdirSync(directory)[0]
  if (!id) throw new Error('No upload was staged')
  const staged = join(directory, id, 'tile.png')
  const backup = join(w.dir, 'kept.png')
  const second = await w.launch()
  await guard(w, second, 'photo-edit-portal', async () => {
    await openRow(second, 'Photo notes')
    await second.waitFor(
      "document.querySelector('.prompt-attachment')?.innerText.includes('tile.png')",
      'original staged photo',
    )
    await second.waitFor(
      'document.querySelector(".prompt-attachment img")?.naturalWidth > 0',
      'staged thumbnail after restart',
    )
    await second.click('button.prompt-attachment')
    await second.waitFor(
      'document.querySelector(".library-preview img")?.naturalWidth > 0',
      'original photo opens',
    )
    await second.press('Escape')
    await second.waitFor('!document.querySelector(".library-preview")', 'closed photo')
    await second.click('button.prompt-bubble[aria-label="Edit message"]')
    await second.waitFor(
      "document.activeElement?.classList.contains('prompt-edit-field')",
      'editing the prompt',
    )
    expect(await second.text('.prompt-edit-field')).toBe('What shape?')
    await second.eval("document.activeElement.textContent=''")
    await second.type('What color?')
    renameSync(staged, backup)
    const sent = w.requests().length
    await second.press('Enter')
    await second.waitFor(
      "document.querySelector('.prompt-edit-error')?.innerText.includes('tile.png')",
      'an actionable refusal',
    )
    expect(w.requests().length).toBe(sent)
    expect(await second.text('.prompt-edit-field')).toBe('What color?')
    expect(await second.eval<boolean>(has('First picture answer.'))).toBe(true)
    renameSync(backup, staged)
    await second.click('.prompt-edit-send')
    await second.waitFor(has('Revised picture answer.'), 'the edited photo reply')
    expect(await second.eval<boolean>(has('First picture answer.'))).toBe(false)
    const request = w.requests().findLast(r => r.body['tools'])?.body['messages']
    const content = field(isJson(request) && isJsonArray(request) ? request.at(-1) : null, 'content')
    expect(
      isJsonArray(content) &&
        content.some(
          part =>
            field(field(part, 'image_url'), 'url') === 'data:image/png;base64,' + bytes.toString('base64'),
        ),
    ).toBe(true)
    expect(JSON.stringify(content)).toContain('What color?')
  })
}, 120_000)

const selectedPrompt = (n: number) =>
  `document.querySelector('.timeline-tick[aria-current]')?.ariaLabel === 'Question ${n}'`

const seedTimeline = (w: World) => {
  w.seed('Earliest question')
  const db = new Database(join(w.home, 'state.db'))
  try {
    db.transaction(() => {
      const insert = db.prepare(
        'INSERT INTO messages (session_id,role,content,timestamp,message_uid) SELECT id,?,?,started_at+?,? FROM sessions WHERE rowid=1',
      )
      for (let n = 1; n <= 62; n++) {
        insert.run('user', 'Question ' + n, n * 2, 'question-' + n)
        insert.run('assistant', 'Reply ' + n, n * 2 + 1, 'answer-' + n)
      }
      db.run("UPDATE sessions SET message_count=126,title='Earliest question' WHERE rowid=1")
    })()
  } finally {
    db.close()
  }
}

run(
  'page through the transcript and jump along the timeline',
  [{ text: 'The first reply.' }],
  async (_w, window) => {
    await openRow(window, 'Earliest question')
    const viewport = "document.querySelector('.thread-scroll')"
    const earlier = '.timeline-tick[aria-label="Show earlier messages"]'
    await window.waitFor(`${has('Question 62')} && ${viewport}.scrollTop > 200`, 'the latest page')
    expect(await allPrompts(window)).toEqual(Array.from({ length: 25 }, (_, n) => 'Question ' + (n + 38)))
    await window.click(earlier)
    // The earlier page shows from its start: its first prompt is at the top of the view.
    await window.waitFor(`${has('Question 13')} && ${viewport}.scrollTop < 1`, 'the previous page')
    expect(await allPrompts(window)).toHaveLength(50)
    await window.eval(readTo(0))
    await window.click('.thread-earlier button')
    await window.waitFor(`!document.querySelector('.thread-earlier')`, 'all three pages')
    expect(await allPrompts(window)).toEqual([
      'Earliest question',
      ...Array.from({ length: 62 }, (_, n) => 'Question ' + (n + 1)),
    ])
    // The rail mounts only the ticks in its own viewport (main's timeline-rail on react-virtual).
    await window.waitFor(
      "document.querySelectorAll('.timeline-tick').length > 0 && document.querySelectorAll('.timeline-tick').length < 63",
      'a windowed rail',
    )
    await window.eval("document.querySelector('.timeline-ticks').scrollTop = 0")
    await window.waitFor(
      '!!document.querySelector(\'.timeline-tick[aria-label="Question 16"]\')',
      'an early tick',
    )
    await window.click('.timeline-tick[aria-label="Question 16"]')
    await window.waitFor(selectedPrompt(16), 'the prompt under the timeline marker')
    await window.eval(`document.querySelector('.timeline-tick[aria-current]').focus()
      document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key:'ArrowDown', bubbles:true}))`)
    await window.press('Enter')
    await window.waitFor(selectedPrompt(17), 'the next prompt via the keyboard')
    await window.click('.thread-jump-bottom')
    await window.waitFor(
      `${viewport}.scrollHeight - ${viewport}.clientHeight - ${viewport}.scrollTop < 2 && !document.querySelector('.thread-jump-bottom')`,
      'following the newest reply again',
    )
  },
  seedTimeline,
)

// Wheeling into the top of the thread reads the previous page in above the reader; what they were
// reading stays where it was on the screen (main keeps it with native anchoring; the windowed list
// anchors at its end).
run(
  'an older page read in by the wheel keeps the reader in place',
  [{ text: 'The first reply.' }],
  async (_w, window) => {
    await openRow(window, 'Earliest question')
    const viewport = "document.querySelector('.thread-scroll')"
    await window.waitFor(`${has('Question 62')} && ${viewport}.scrollTop > 200`, 'the latest page')
    // The prompt nearest the top of the view, and how far below the top it is.
    const reading = `(() => {
      const view = ${viewport}
      const top = view.getBoundingClientRect().top
      const rows = [...view.querySelectorAll('.prompt-row')].filter(r => r.getBoundingClientRect().bottom > top)
      const row = rows[0]
      return row ? [row.querySelector('.prompt-text').innerText, Math.round(row.getBoundingClientRect().top - top)] : null
    })()`
    await window.eval(readTo(20))
    await window.waitFor(`${reading} !== null`, 'a prompt in view')
    const before = await window.eval<[string, number]>(reading)
    expect(before[0]).toBe('Question 38')
    await window.eval(`${viewport}.dispatchEvent(new WheelEvent('wheel', { deltaY: -100, bubbles: true }))`)
    await window.waitFor(`${viewport}.scrollTop > 600`, 'the previous page above the reader')
    const after = await window.eval<[string, number]>(reading)
    expect(after[0]).toBe(before[0])
    expect(Math.abs(after[1] - before[1])).toBeLessThan(3)
  },
  seedTimeline,
)

run(
  'open a search hit at its older reply and then at another prompt in the same tab',
  [{ text: 'The first reply.' }],
  async (_w, window) => {
    await press(window, 'Search chats')
    const selector = '.portal-chat-search input'
    const box = `document.querySelector(${JSON.stringify(selector)})`
    await window.waitFor(`!!${box}`, 'search box')
    for (const [text, id] of [
      ['Reply 16', 'answer-16'],
      ['Question 55', 'question-55'],
    ] as const) {
      await window.eval(`${box}.select()`)
      await window.type(text)
      const row = `[...document.querySelectorAll('.portal-session-open')].find(e => e.title===${JSON.stringify(text)})`
      await window.waitFor(`!!(${row})`, 'the matching snippet for ' + text)
      expect(await window.eval<string>(`(${row}).innerText.trim()`)).toBe('Earliest question')
      await window.eval(`(${row}).click()`)
      await window.waitFor(
        `(() => {
        const item = document.querySelector('[data-message-id="${id}"]')
        if (!item) return false
        const row = item.getBoundingClientRect()
        const view = item.closest('.thread-scroll').getBoundingClientRect()
        return row.top >= view.top && row.bottom <= view.bottom && item.innerText.includes(${JSON.stringify(text)})
      })()`,
        'jump to ' + text,
      )
    }
    // Each jump read only as far back as its hit: two pages of the three.
    expect(await allPrompts(window)).toHaveLength(50)
  },
  seedTimeline,
)

// Find in the open chat reads the document, and the thread draws only the turns near its viewport:
// a match in a loaded turn far above must still count and be reached (main's find sees every turn it
// has drawn).
run(
  'find in the chat reaches a match in a turn scrolled far away',
  [{ text: 'The first reply.' }],
  async (_w, window) => {
    await openRow(window, 'Earliest question')
    const viewport = "document.querySelector('.thread-scroll')"
    await window.waitFor(`${has('Question 62')} && ${viewport}.scrollTop > 200`, 'the latest page')
    // Reply 39 sits near the top of the page read in, well out of view from the end.
    expect(await window.eval<boolean>(has('Reply 39'))).toBe(false)
    const key = { key: 'f', code: 'KeyF', modifiers: 2, windowsVirtualKeyCode: 70 }
    await window.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...key })
    await window.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...key })
    await window.waitFor(
      "document.querySelector('.page-find input')===document.activeElement",
      'the find input',
    )
    await window.type('Reply 39')
    const count = "document.querySelector('.page-find output')?.textContent"
    await window.waitFor(`${count}==='1/1'`, 'the far match counted')
    await window.press('Enter')
    await window.waitFor(
      `(() => {
        const match = [...CSS.highlights.get('page-find-active') ?? []][0]
        if (!match) return false
        const box = match.getBoundingClientRect()
        const view = ${viewport}.getBoundingClientRect()
        return String(match) === 'Reply 39' && box.top >= view.top && box.bottom <= view.bottom
      })()`,
      'the far match in view',
    )
  },
  seedTimeline,
)

/** Whether the element `selector` names lies inside the thread's viewport. */
const inView = (selector: string) => `(() => {
  const item = document.querySelector(${JSON.stringify(selector)})
  if (!item) return false
  const box = item.getBoundingClientRect()
  const view = document.querySelector('.thread-scroll').getBoundingClientRect()
  return box.top >= view.top && box.bottom <= view.bottom
})()`

// GFM footnotes as main draws them (remark-gfm through streamdown): the reference jumps to its note
// inside the reply and back, and never changes the app's route (which lives in the location hash).
run(
  'a footnote moves within the reply and leaves the route alone',
  [{ text: `A claim worth checking.[^1]\n\n${TALL}\n\n[^1]: The source of the claim.` }],
  async (_w, window) => {
    await sendPrompt(window, 'Cite it')
    await window.waitFor(
      `${has('The source of the claim.')} && !document.querySelector('[aria-label="Stop"]')`,
      'the reply',
    )
    const route = await window.eval<string>('location.hash')
    await window.eval(readTo(0))
    await window.waitFor("!!document.querySelector('a[data-footnote-ref]')", 'the reference')
    await window.eval("document.querySelector('a[data-footnote-ref]').click()")
    await window.waitFor(inView('a[data-footnote-backref]'), 'the note in view')
    expect(await window.eval<string>("document.querySelector('a[data-footnote-backref]').ariaLabel")).toBe(
      'Back to reference 1',
    )
    await window.eval("document.querySelector('a[data-footnote-backref]').click()")
    await window.waitFor(inView('a[data-footnote-ref]'), 'back at the reference')
    expect(await window.eval<string>('location.hash')).toBe(route)
  },
)
