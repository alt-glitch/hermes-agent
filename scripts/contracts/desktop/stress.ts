// The desktop at the operator's sizes, main's renderer against the rewrite's, in the judge's Chromium
// against the judge's stand-in backends (the same harness as bench.ts).
//
//   bun scripts/contracts/desktop/stress.ts <main-dist> <new-dist> [runs=3] [--out <file.json>]
//   (STRESS_CHATS / STRESS_MESSAGES / STRESS_HUGE shrink the seed; STRESS_SHOTS=<dir> keeps a screenshot of a failure)
//
// The seed is generated: one profile with 1,955 chats (the operator's largest profile), the newest
// of which holds 3,595 messages (their longest session) with prose, code, tables, tool calls and one
// reply of about 200,000 characters (their largest message). Runs alternate main, new, main, new...
// each in a fresh browser context with a real clock. Per run:
// - `list`: navigation to the long chat's row being clickable, with JS heap and DOM nodes then;
// - `open`: the row clicked to the last reply's text in the document, with heap and nodes then;
// - `threadScroll` / `sidebarScroll`: 120 wheel steps of 400 px, one a frame; frames over 33 ms;
// - `stream`: a 200,000-character reply streamed in 2,000-character deltas, one a frame: wall time,
//   time in long tasks (main thread busy), frames over 33 ms, heap and nodes after.

import { resolve } from 'node:path'

import { type CDPSession, chromium, type Page } from 'playwright-core'

import { mainTarget } from './main/target'
import { newTarget } from './new/target'
import type { Message, Scenario, Session } from './scenario'

const CHROMIUM =
  process.env.JUDGE_CHROMIUM ??
  '/home/dev/.cache/ms-playwright/chromium_headless_shell-1248/chrome-headless-shell-linux64/chrome-headless-shell'

const CHATS = Number(process.env.STRESS_CHATS ?? 1955)
const MESSAGES = Number(process.env.STRESS_MESSAGES ?? 3595)
const HUGE = Number(process.env.STRESS_HUGE ?? 200_000)
const LONG_TITLE = 'Longest conversation'
const END_MARKER = 'Closing note zebra-quartz.'

const args = process.argv.slice(2)
const outAt = args.indexOf('--out')
const out = outAt >= 0 ? (args[outAt + 1] ?? null) : null
const positional = outAt >= 0 ? args.filter((_, i) => i !== outAt && i !== outAt + 1) : args
const [mainArg = '', newArg = '', runsArg = '3'] = positional
const mainDist = resolve(mainArg)
const newDist = resolve(newArg)
const runs = Number(runsArg)

const iso = (base: number, offsetSeconds: number): string =>
  new Date(base + offsetSeconds * 1000).toISOString()

const paragraph = (n: number): string =>
  `Step ${n} reads the config, checks the ${n % 2 ? 'gateway' : 'session'} state and writes a short report. ` +
  'It keeps the transcript intact, never deletes stored rows, and retries once on a transient error. '.repeat(
    1 + (n % 3),
  )

const code = (n: number): string =>
  [
    '```python',
    `def step_${n}(state):`,
    '    total = 0',
    '    for row in state.rows:',
    '        total += row.size',
    '    return total',
    '```',
  ].join('\n')

const table = (n: number): string =>
  [
    '| key | value | note |',
    '| --- | --- | --- |',
    ...Array.from({ length: 6 }, (_, i) => `| k${n}_${i} | ${i * n} | row ${i} |`),
  ].join('\n')

const reply = (n: number): string =>
  [paragraph(n), n % 5 === 0 ? code(n) : '', n % 7 === 0 ? table(n) : '', `- point ${n}\n- point ${n + 1}`]
    .filter(Boolean)
    .join('\n\n')

const huge = (): string => {
  const parts: string[] = []
  let size = 0
  for (let n = 0; size < HUGE; n++) {
    const piece = `## Section ${n}\n\n${reply(n)}`
    parts.push(piece)
    size += piece.length + 2
  }
  return parts.join('\n\n')
}

const longMessages = (base: number): Message[] => {
  const messages: Message[] = []
  for (let i = 0; i < MESSAGES; i++) {
    const at = iso(base, i * 30)
    const n = Math.floor(i / 2)
    if (i % 2 === 0) {
      const question = `Question ${n}: what does step ${n} do?`
      const text = i === MESSAGES - 1 ? `${question} ${END_MARKER}` : question
      messages.push({ role: 'user', at, parts: [{ kind: 'text', text }] })
      continue
    }
    const text =
      i === MESSAGES - 1
        ? `${reply(n)}\n\n${END_MARKER}`
        : i === (Math.floor(MESSAGES / 2) | 1)
          ? huge()
          : reply(n)
    messages.push({
      role: 'assistant',
      at,
      parts:
        n % 3 === 0
          ? [
              {
                kind: 'tool',
                id: `call-${n}`,
                name: 'terminal',
                args: { command: `ls -la /srv/data/${n}` },
                result: `total ${n}\n` + 'drwxr-xr-x 2 dev dev 4096 Dec 13 12:00 entry\n'.repeat(40),
                status: 'ok',
              },
              { kind: 'text', text },
            ]
          : [{ kind: 'text', text }],
    })
  }
  return messages
}

const seedScenario = async (): Promise<Scenario> => {
  const raw = (await Bun.file(
    new URL('../../../contracts/desktop/seeds/base.json', import.meta.url),
  ).json()) as Scenario['seed']
  const base = Date.parse('2026-06-01T09:00:00Z')
  const long: Session = {
    id: 'long-session',
    title: LONG_TITLE,
    createdAt: iso(base, 0),
    updatedAt: '2026-12-12T09:00:00Z',
    messages: longMessages(base),
  }
  const others: Session[] = Array.from({ length: CHATS - 1 }, (_, i) => ({
    id: `chat-${i}`,
    title: `Chat ${i}: notes on ${['release', 'gateway', 'billing', 'search'][i % 4]}`,
    createdAt: iso(base, i * 60),
    updatedAt: iso(base, 9_000_000 - i * 60),
    messages: [
      { role: 'user', at: iso(base, i * 60), parts: [{ kind: 'text', text: `Note ${i}` }] },
      { role: 'assistant', at: iso(base, i * 60 + 5), parts: [{ kind: 'text', text: `Reply ${i}` }] },
    ],
  }))
  return {
    name: 'stress',
    description: 'The operator-sized profile and session.',
    seed: { ...raw, sessions: [long, ...others] },
    settings: { shell: 'portal', locale: 'en', theme: 'light' },
    steps: [{ do: 'navigate', path: '/' }],
  } as unknown as Scenario
}

const metrics = async (cdp: CDPSession): Promise<{ heapMb: number; nodes: number }> => {
  await cdp.send('HeapProfiler.collectGarbage')
  const { metrics: list } = await cdp.send('Performance.getMetrics')
  const value = (name: string) => list.find(m => m.name === name)?.value ?? -1
  return { heapMb: Math.round((value('JSHeapUsedSize') / 1048576) * 10) / 10, nodes: value('Nodes') }
}

/** Long tasks and frame gaps from here on, read by `takeFrames`. */
const watchFrames = (page: Page) =>
  page.evaluate(() => {
    const w = window as unknown as { __stress: { busy: number; gaps: number[]; last: number; on: boolean } }
    w.__stress = { busy: 0, gaps: [], last: performance.now(), on: true }
    new PerformanceObserver(list => {
      for (const entry of list.getEntries()) w.__stress.busy += entry.duration
    }).observe({ type: 'longtask', buffered: false })
    const tick = (now: number) => {
      if (!w.__stress.on) return
      w.__stress.gaps.push(now - w.__stress.last)
      w.__stress.last = now
      requestAnimationFrame(tick)
    }
    requestAnimationFrame(tick)
  })

const takeFrames = (page: Page) =>
  page.evaluate(() => {
    const w = window as unknown as { __stress: { busy: number; gaps: number[]; on: boolean; moved?: number } }
    w.__stress.on = false
    return {
      // How far the wheel actually moved the content (an app that stops at the top of what it drew moves less).
      ...(w.__stress.moved === undefined ? {} : { movedPx: Math.round(w.__stress.moved) }),
      busyMs: Math.round(w.__stress.busy),
      frames: w.__stress.gaps.length,
      slow: w.__stress.gaps.filter(g => g > 33).length,
    }
  })

/** Press the agent list's "Show more" until about 600 chat rows are listed (or it is gone); the rows listed. */
const CHAT_ROW = /^Chat \d+:/
const listed = (page: Page) =>
  page.evaluate(
    pattern =>
      [...document.querySelectorAll('button')].filter(b =>
        new RegExp(pattern).test(b.textContent?.trim() ?? ''),
      ).length,
    CHAT_ROW.source,
  )
const showMore = async (page: Page, rounds = 60): Promise<number> => {
  const before = await listed(page)
  if (before >= 600 || rounds === 0) return before
  // The measure goes into the page as a value of its own (evaluated over CDP, so no page CSP applies).
  await page.evaluate(`window.__sidebarHeight = ${sidebarHeight.toString()}`)
  const height = await page.evaluate(sidebarHeight)
  const pressed = await page.evaluate(() => {
    const more = [...document.querySelectorAll('button')].find(
      b => b.textContent?.trim() === 'Show more' && !b.disabled,
    )
    more?.click()
    return more !== undefined
  })
  if (!pressed) return before
  // A windowed list keeps about the same number of rows mounted however many it holds: progress is
  // the left side's scroll height growing, or more rows mounted. Nothing in 5 s: the list is done.
  const grew = await page
    .waitForFunction(
      ([pattern, count, height]) =>
        [...document.querySelectorAll('button')].filter(b =>
          new RegExp(pattern).test(b.textContent?.trim() ?? ''),
        ).length > count || (window as unknown as { __sidebarHeight: () => number }).__sidebarHeight() > height,
      [CHAT_ROW.source, before, height] as const,
      { timeout: 5_000 },
    )
    .then(() => true)
    .catch(() => false)
  return grew ? showMore(page, rounds - 1) : before
}
/** The summed scroll height of the scrollers on the window's left side (the sidebar). Runs in the page. */
function sidebarHeight(): number {
  return [...document.querySelectorAll('body *')]
    .filter(
      node =>
        node.getBoundingClientRect().left < 400 &&
        node.scrollHeight > node.clientHeight &&
        /auto|scroll/.test(getComputedStyle(node).overflowY),
    )
    .reduce((sum, node) => sum + node.scrollHeight, 0)
}

/** Wheel the scroller holding `text` by 120 steps of `dy`, one a frame. */
/** The thread's own scroller in each app (main's assistant-ui viewport, the rewrite's thread). Found by
 * walking up from the text, a nested scroller (a wide table, a code block) took the wheel instead. */
const THREAD_SCROLLER = '[data-slot="aui_thread-viewport"], .thread-scroll'

const wheel = async (page: Page, text: string, dy: number, selector?: string) => {
  await watchFrames(page)
  await page.evaluate(
    ({ text: needle, dy: step, selector: named }) =>
      new Promise<void>(done => {
        const holder = [...document.querySelectorAll('body *')].find(
          node => node.childElementCount === 0 && node.textContent?.includes(needle),
        )
        const scrolls = (node: Element) =>
          node.scrollHeight > node.clientHeight + 50 && /auto|scroll/.test(getComputedStyle(node).overflowY)
        let scroller: Element | null = named
          ? (holder?.closest(named) ?? document.querySelector(named))
          : (holder ?? null)
        while (scroller && !scrolls(scroller)) scroller = scroller.parentElement
        // Not under the text (a virtualized or portaled list): the tallest scroller on that side of the window.
        if (!scroller) {
          const right = needle.startsWith('Chat ') ? false : true
          scroller =
            [...document.querySelectorAll('body *')]
              .filter(node => scrolls(node) && node.getBoundingClientRect().left > 400 === right)
              .sort((a, b) => b.scrollHeight - a.scrollHeight)[0] ?? null
        }
        let left = 120
        const w = window as unknown as { __stress: { moved: number } }
        w.__stress.moved = 0
        const step1 = () => {
          if (!scroller || left-- <= 0) return done()
          const before = scroller.scrollTop
          scroller.scrollTop += step
          w.__stress.moved += Math.abs(scroller.scrollTop - before)
          scroller.dispatchEvent(new WheelEvent('wheel', { deltaY: step, bubbles: true }))
          requestAnimationFrame(step1)
        }
        requestAnimationFrame(step1)
      }),
    { text, dy, selector },
  )
  return takeFrames(page)
}

const run = async (
  which: 'main' | 'new',
  scenario: Scenario,
  browser: Awaited<ReturnType<typeof chromium.launch>>,
) => {
  const target = which === 'main' ? await mainTarget(mainDist, scenario) : await newTarget(newDist, scenario)
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, locale: 'en-US' })
  const page = await context.newPage()
  page.on('pageerror', error => console.error(which, 'pageerror', String(error).slice(0, 300)))
  page.on('console', message => {
    if (message.type() === 'error') console.error(which, 'console', message.text().slice(0, 300))
  })
  let phase = 'load'
  try {
    await target.prepare(context, page, scenario.settings, 'first')
    const start = Date.now()
    await page.goto(target.url('/', scenario.settings, 'first'))
    // The chat's row: an enabled button whose text is its title (bench.ts's rule; accessible names differ).
    const findRow = (title: string) =>
      [...document.querySelectorAll('button')].find(b => b.textContent?.trim() === title && !b.disabled) ??
      null
    await page.waitForFunction(findRow, LONG_TITLE, { timeout: 120_000 })
    const cdp = await context.newCDPSession(page)
    await cdp.send('Performance.enable')
    const list = { ms: Date.now() - start, ...(await metrics(cdp)) }
    phase = 'open'
    console.error(which, phase, Date.now())
    const opened = Date.now()
    await page.evaluate(
      title =>
        [...document.querySelectorAll('button')]
          .find(b => b.textContent?.trim() === title && !b.disabled)
          ?.click(),
      LONG_TITLE,
    )
    await page.waitForFunction(marker => document.body.textContent?.includes(marker), END_MARKER, {
      timeout: 120_000,
    })
    const open = { ms: Date.now() - opened, ...(await metrics(cdp)) }
    phase = 'scroll'
    console.error(which, phase, Date.now())
    // STRESS_PROFILE=<dir>: a CPU profile of each app's thread scroll, for finding what a slow frame spends.
    const profile = process.env.STRESS_PROFILE
    if (profile) await cdp.send('Profiler.enable').then(() => cdp.send('Profiler.start'))
    const threadScroll = await wheel(page, END_MARKER, -400, THREAD_SCROLLER)
    if (profile) {
      const { profile: taken } = await cdp.send('Profiler.stop')
      await Bun.write(`${profile}/${which}-scroll.cpuprofile`, JSON.stringify(taken))
    }
    // Both apps fold an agent's chats to a few rows and "Show more": open the list out to hundreds of
    // rows first, so the sidebar scroll moves through a long (windowed, in the rewrite) list.
    const rows = await showMore(page)
    const sidebarScroll = { rows, ...(await wheel(page, 'Chat 0: notes', 400)) }
    phase = 'stream'
    console.error(which, phase, Date.now())
    // Stream a reply the size of the largest stored message.
    await page.getByRole('textbox', { name: 'Message' }).first().click()
    await page.keyboard.type('Write the long report.')
    await page.keyboard.press('Enter')
    // The reader scrolled far back above; bring the thread to its end in both apps so the reply
    // streams on screen (a reply streamed out of view costs neither app anything to draw).
    await page.evaluate(
      () =>
        new Promise<void>(done => {
          const scrolls = (node: Element) =>
            node.scrollHeight > node.clientHeight + 50 && /auto|scroll/.test(getComputedStyle(node).overflowY)
          const thread = [...document.querySelectorAll('body *')]
            .filter(node => scrolls(node) && node.getBoundingClientRect().left > 400)
            .sort((a, b) => b.scrollHeight - a.scrollHeight)[0]
          const settle = (left: number) => {
            if (thread) thread.scrollTop = thread.scrollHeight
            if (left > 0) requestAnimationFrame(() => settle(left - 1))
            else done()
          }
          settle(10)
        }),
    )
    await watchFrames(page)
    if (profile) await cdp.send('Profiler.start')
    const streamed = Date.now()
    await target.push([page], { type: 'turn.started', turn: 't1' } as never)
    const body = `${huge()}\n\nStream end kiwi-77.`
    // One delta a frame, in order.
    const deliver = async (offset: number): Promise<void> => {
      if (offset >= body.length) return
      await target.push([page], {
        type: 'text.delta',
        turn: 't1',
        segment: 0,
        offset,
        text: body.slice(offset, offset + 2000),
      } as never)
      await page.evaluate(() => new Promise(requestAnimationFrame))
      return deliver(offset + 2000)
    }
    await deliver(0)
    await target.push([page], { type: 'turn.completed', turn: 't1', text: body } as never)
    await page.waitForFunction(() => document.body.textContent?.includes('Stream end kiwi-77.'), null, {
      timeout: 120_000,
    })
    const frames = await takeFrames(page)
    if (profile) {
      const { profile: taken } = await cdp.send('Profiler.stop')
      await Bun.write(`${profile}/${which}-stream.cpuprofile`, JSON.stringify(taken))
    }
    // Streamed on screen: the reply's end is in the viewport, not only in the document.
    const onScreen = await page.evaluate(() => {
      const holder = [...document.querySelectorAll('body *')].find(
        node => node.childElementCount === 0 && node.textContent?.includes('Stream end kiwi-77.'),
      )
      const box = holder?.getBoundingClientRect()
      return box !== undefined && box.bottom > 0 && box.top < innerHeight
    })
    const stream = { ms: Date.now() - streamed, onScreen, ...frames, ...(await metrics(cdp)) }
    return { list, open, threadScroll, sidebarScroll, stream }
  } catch (error) {
    if (process.env.STRESS_SHOTS)
      await page
        .screenshot({ path: `${process.env.STRESS_SHOTS}/${which}-${phase}.png` })
        .catch(() => undefined)
    throw new Error(`${phase}: ${String(error)}`)
  } finally {
    await context.close()
    await target.close()
  }
}

const scenario = await seedScenario()
const browser = await chromium.launch({ executablePath: CHROMIUM })
const results: Record<'main' | 'new', unknown[]> = { main: [], new: [] }
// Runs are sequential by design: main, new, main, new...
const runFrom = async (i: number): Promise<void> => {
  if (i >= runs * 2) return
  const which = i % 2 === 0 ? 'main' : 'new'
  try {
    const result = await run(which, scenario, browser)
    results[which].push(result)
    console.log(which, JSON.stringify(result))
  } catch (error) {
    results[which].push({ error: String(error) })
    console.log(which, 'error', String(error))
  }
  return runFrom(i + 1)
}
try {
  await runFrom(0)
} finally {
  await browser.close()
}
if (out) await Bun.write(out, JSON.stringify(results, null, 2))
