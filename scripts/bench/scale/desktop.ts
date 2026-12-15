// The real desktop app (Electron, the built renderer) against the real backend on a scale fixture: what a
// person does on a large home, timed, with the renderer's DOM nodes and heap and the backend's SQL.
//
//   xvfb-run -a bun --no-install scripts/bench/scale/desktop.ts <home> <out.json> [reply-chars=200000]
//
// Needs `just desktop build renderer`. The model is the e2e fake provider (tests/e2e/fake_provider.py); the
// fixture gets a config.yaml pointing at it. Every backend statement is traced (hook/sitecustomize.py) and
// attributed to the action whose wall-clock window it started in (`sqltrace.py --attribute`).
//
// Actions: cold start to the first clickable chat row; the chat list paged to its end ("Load older" until
// none); search typed a key at a time; the longest chat opened until its newest reply is on screen;
// scrolled back to its first message; a long reply streamed after scrolling back; fast clicks across chats.
// After each: DOM nodes and JS heap (CDP Performance.getMetrics).

import { Database } from 'bun:sqlite'
import { spawn, spawnSync, type ChildProcess } from 'node:child_process'
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { createInterface } from 'node:readline'

import { freePort, until } from '../../../apps/desktop/tests/e2e/harness.ts'
import { AppWindow } from '../../../apps/desktop/src/tests/e2e/world.ts'

const HERE = import.meta.dir
const REPO = resolve(HERE, '..', '..', '..')
const DESKTOP = join(REPO, 'apps', 'desktop')
const ELECTRON = join(DESKTOP, 'node_modules', 'electron', 'dist', 'electron')
const PYTHON = join(REPO, '.venv', 'bin', 'python')
// SCALE_HERMES: another tree's hermes as the backend (the app and renderer stay this tree's).
const HERMES = process.env['SCALE_HERMES'] ?? join(REPO, '.venv', 'bin', 'hermes')
const RENDERER = join(DESKTOP, 'dist', 'renderer', 'index.html')

const [homeArg, outArg, replyArg = '200000'] = process.argv.slice(2)
if (!homeArg || !outArg) throw new Error('usage: desktop.ts <home> <out.json> [reply-chars]')
const home = resolve(homeArg)
const out = resolve(outArg)
const runDir = mkdtempSync(join(resolve(out, '..'), 'desktop-run-'))
const trace = join(runDir, 'trace')
mkdirSync(trace)

// --- what the fixture holds: the longest conversation, its title and newest reply -------------------
const db = new Database(join(home, 'state.db'), { readonly: true })
const giantSegment = db
  .query<{ id: string }, []>(
    "SELECT id FROM sessions WHERE source NOT IN ('subagent','cron') ORDER BY message_count DESC LIMIT 1",
  )
  .get()!.id
let root = giantSegment
for (;;) {
  const parent = db
    .query<{ id: string }, [string]>(
      "SELECT p.id FROM sessions c JOIN sessions p ON p.id = c.parent_session_id WHERE c.id = ? AND p.end_reason = 'compression'",
    )
    .get(root)
  if (!parent) break
  root = parent.id
}
const giantTitle = db
  .query<{ title: string }, [string]>('SELECT title FROM sessions WHERE id = ?')
  .get(root)!.title
const newest = db
  .query<{ content: string }, [string]>(
    "SELECT content FROM messages WHERE session_id = ? AND role = 'assistant' AND length(content) > 40 ORDER BY id DESC LIMIT 1",
  )
  .get(giantSegment)!.content
const newestNeedle = newest.split(/\s+/).slice(0, 4).join(' ')
const giantMessages = db
  .query<{ n: number }, [string]>('SELECT message_count AS n FROM sessions WHERE id = ?')
  .get(giantSegment)!.n
db.close()

// --- the fake model: one long reply ------------------------------------------------------------------
// Words from a fixed pseudo-random sequence: no phrase repeats. A repeated sentence is what it looks like to the
// product, a model stuck in a loop, and the turn stops it (model/repetition.py: "Response Stopped").
const prose = (chars: number): string => {
  const syllables =
    'ba be bi bo bu da de di do du ka ke ki ko ku la le li lo lu ma me mi mo mu na ne ni no nu'.split(' ')
  let seed = 12345
  // 32-bit integer steps (Math.imul): a float product past 2 ** 53 loses bits and the sequence falls into a short cycle.
  const next = (): number => (seed = (Math.imul(seed, 1103515245) + 12345) & 0x7fffffff)
  const out: string[] = []
  let size = 0
  while (size < chars) {
    const n = 2 + (seed % 3)
    let word = ''
    for (let i = 0; i < n; i++) word += syllables[next() % syllables.length]
    if (next() % 17 === 0) word += '.'
    out.push(word)
    size += word.length + 1
  }
  return out.join(' ').slice(0, chars)
}
// The end marker is this run's own: a home an earlier run streamed into already holds that run's reply.
const MARK = `REPLYEND${Date.now().toString(36)}`
const long = prose(Number(replyArg) - MARK.length - 1) + ' ' + MARK
writeFileSync(join(runDir, 'steps.json'), JSON.stringify([{ text: long }]))
const provider = spawn(
  PYTHON,
  [
    join(REPO, 'tests', 'e2e', 'fake_provider.py'),
    '--script',
    join(runDir, 'steps.json'),
    '--log',
    join(runDir, 'requests.jsonl'),
  ],
  {
    stdio: ['ignore', 'pipe', 'inherit'],
  },
)
const providerLine = await new Promise<string>((ok, fail) => {
  createInterface({ input: provider.stdout! }).once('line', ok)
  provider.once('exit', code => fail(new Error(`fake provider exited ${code}`)))
})
const { port: modelPort } = JSON.parse(providerLine) as { port: number }
writeFileSync(
  join(home, 'config.yaml'),
  // multiplex_profiles: the gateway writes it on a multi-profile home after it starts, and a config change seen
  // later stops the launch profile's listener (handed to gateway-v1, plans/gateway-v1.md "From scale").
  `model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:${modelPort}/v1\ngateway:\n  multiplex_profiles: true\n` +
    'telemetry:\n  shared_metrics:\n    enabled: false\n    send: false\n    offer_version: 2\n',
)
writeFileSync(join(home, '.env'), 'OPENAI_API_KEY=sk-fake-key-for-bench\n')

// --- measuring -----------------------------------------------------------------------------------------
type Action = {
  action: string
  start: number
  end: number
  ms: number
  nodes?: number
  heap_mb?: number
  note?: string
}
const actions: Action[] = []
let app: ChildProcess | null = null
let win: AppWindow | null = null

const metrics = async (): Promise<{ nodes: number; heap_mb: number }> => {
  const raw = (await win!.page.call('Performance.getMetrics', {})) as {
    result?: { metrics?: { name: string; value: number }[] }
  }
  const all = Object.fromEntries((raw.result?.metrics ?? []).map(m => [m.name, m.value]))
  return {
    nodes: all['Nodes'] ?? -1,
    heap_mb: Math.round(((all['JSHeapUsedSize'] ?? 0) / 1048576) * 10) / 10,
  }
}

const act = async (name: string, fn: () => Promise<string | void>): Promise<void> => {
  const start = Date.now() / 1000
  const t0 = performance.now()
  let note: string | undefined
  try {
    note = (await fn()) ?? undefined
  } catch (error) {
    note = `FAILED: ${String(error).slice(0, 300)}`
  }
  const ms = Math.round(performance.now() - t0)
  const end = Date.now() / 1000
  const m = win ? await metrics().catch(() => ({ nodes: -1, heap_mb: -1 })) : {}
  actions.push({ action: name, start, end, ms, ...m, ...(note ? { note } : {}) })
  console.log(`${String(ms).padStart(8)} ms  ${JSON.stringify(m)}  ${name}${note ? '  ' + note : ''}`)
}

/** Resolves when the page's DOM has not changed for `quiet` ms (or after `max`): the time of the last change. */
const settle = (quiet = 400, max = 60_000): Promise<number> =>
  win!.eval<number>(`new Promise(done => {
    const began = performance.now(); let last = began
    const mo = new MutationObserver(() => { last = performance.now() })
    mo.observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true })
    const tick = () => {
      const now = performance.now()
      if (now - last >= ${quiet} || now - began >= ${max}) { mo.disconnect(); done(Math.round(last - began)) }
      else setTimeout(tick, 50)
    }
    setTimeout(tick, 50)
  })`)

const rowsWith = (text: string): string =>
  `[...document.querySelectorAll('.portal-session-open')].find(r => r.innerText.includes(${JSON.stringify(text)}))`

// Whatever an earlier run left on this home (a backend, a shared gateway) would serve or lock this one's.
spawnSync(PYTHON, [join(HERE, 'stop.py'), home], { stdio: 'inherit' })
try {
  const cdp = await freePort()
  console.log(`cdp port ${cdp}, run ${runDir}`)
  const url = `file://${RENDERER}`
  await act('cold start: spawn to the first clickable chat row', async () => {
    app = spawn(ELECTRON, [DESKTOP], {
      stdio: ['ignore', 'pipe', 'pipe'],
      env: {
        ...process.env,
        HERMES_DESKTOP_USER_DATA_DIR: join(runDir, 'user-data'),
        HERMES_HOME: home,
        HERMES_DESKTOP_HERMES: HERMES,
        HERMES_DESKTOP_SKIP_QUIT_CONFIRM: '1',
        HERMES_DESKTOP_DEV_SERVER: url,
        HERMES_DESKTOP_CDP_PORT: String(cdp),
        HERMES_SQLTRACE: trace,
        PYTHONPATH: join(HERE, 'hook'),
        TZ: 'UTC',
      },
    })
    app.stdout?.on('data', () => undefined)
    app.stderr?.on('data', () => undefined)
    win = await AppWindow.first(cdp, url, 120_000)
    await win.page.call('Performance.enable', {})
    await win.waitFor("document.querySelectorAll('.portal-session-open').length > 0", 'a chat row', 180_000)
    return `${await win.eval<number>("document.querySelectorAll('.portal-session-open').length")} rows mounted`
  })

  await act('chat list: Show more, then Load older, until the end (default agent)', async () => {
    const control = `(() => { const box = document.querySelector('[data-loose-chats="default"]'); if (!box) return null;
      return box.querySelector('.portal-session-more') ?? box.querySelector('.session-search-more') })()`
    await win!.waitFor(
      `!!document.querySelector('[data-loose-chats="default"] .portal-session-open')`,
      "the agent's chats",
      120_000,
    )
    let pages = 0
    const t0 = performance.now()
    for (; performance.now() - t0 < 600_000; pages += 1) {
      const clicked = await win!.eval<boolean>(
        `(() => { const b = ${control}; if (!b) return false; b.scrollIntoView({block:'end'}); if (!b.disabled) b.click(); return true })()`,
      )
      if (!clicked) break
      // oxlint-disable-next-line no-await-in-loop -- each click waits for what the one before drew
      await settle(150, 60_000)
    }
    const loaded = await win!.eval<string>(
      `document.querySelector('[data-loose-chats="default"]')?.dataset.groups ?? '?'`,
    )
    const mounted = await win!.eval<number>(
      `document.querySelectorAll('[data-loose-chats="default"] .portal-session-open').length`,
    )
    return `${pages} clicks; ${loaded} chats loaded, ${mounted} rows mounted${performance.now() - t0 >= 600_000 ? ' (STOPPED at 600 s)' : ''}`
  })

  await act('search: open and type "zq12" a key at a time (each key settled)', async () => {
    await win!.click('[data-open-chat-search]')
    await win!.waitFor(
      "document.querySelector('.portal-chat-search input')?.matches(':focus')",
      'search focused',
    )
    const each: number[] = []
    for (const key of 'zq12') {
      const t = performance.now()
      // oxlint-disable-next-line no-await-in-loop
      await win!.type(key)
      // oxlint-disable-next-line no-await-in-loop
      await settle(300, 30_000)
      each.push(Math.round(performance.now() - t - 300))
    }
    return `per key ${each.join(', ')} ms`
  })
  await act('search: a common word', async () => {
    await win!.eval(
      "(() => { const i = document.querySelector('.portal-chat-search input'); i.select(); })()",
    )
    await win!.type('ba')
    await settle(300, 30_000)
  })
  await act('search: close (Escape clears, Escape closes)', async () => {
    await win!.press('Escape')
    await win!.press('Escape')
    await win!.waitFor("!document.querySelector('.portal-chat-search')", 'the search closed', 10_000)
    await settle(300, 10_000)
  })

  await act(
    `open the longest chat (${giantMessages} rows): click to its newest reply on screen`,
    async () => {
      await win!.waitFor(`!!${rowsWith(giantTitle)}`, 'the longest chat row', 30_000)
      await win!.eval(`${rowsWith(giantTitle)}.click()`)
      await win!.waitFor(
        `document.querySelector('.thread-scroll')?.innerText.includes(${JSON.stringify(newestNeedle)})`,
        'the newest reply',
        120_000,
      )
      return `${await win!.eval<number>("document.querySelectorAll('.thread-scroll *').length")} thread elements`
    },
  )

  await act('scroll back to the first message (earlier pages until none)', async () => {
    let pages = 0
    const t0 = performance.now()
    for (; pages < 400 && performance.now() - t0 < 300_000; pages += 1) {
      const more = await win!.eval<boolean>(
        "(() => { const s = document.querySelector('.thread-scroll'); if (s) s.scrollTop = 0; const b = document.querySelector('.thread-earlier button'); if (!b) return false; if (!b.disabled) b.click(); return true })()",
      )
      if (!more) break
      // oxlint-disable-next-line no-await-in-loop
      await settle(250, 60_000)
    }
    const done = !(await win!.eval<boolean>("!!document.querySelector('.thread-earlier')"))
    return `${pages} pages, ${done ? 'reached the first message' : 'NOT at the first message'}; ${await win!.eval<number>("document.querySelectorAll('.thread-scroll *').length")} thread elements`
  })

  await act(`a ${replyArg}-character reply streamed after scrolling back`, async () => {
    // The store says how the turn ended: the reply, or a failed turn's notice (then the screen never shows it).
    const store = new Database(join(home, 'state.db'), { readonly: true })
    const before = store.query<{ id: number }, []>('SELECT MAX(id) AS id FROM messages').get()!.id
    const ended = (): { content: string; display_kind: string | null } | null =>
      store
        .query<{ content: string; display_kind: string | null }, [number]>(
          "SELECT content, display_kind FROM messages WHERE id > ? AND role = 'assistant' ORDER BY id DESC LIMIT 1",
        )
        .get(before)
    await win!.eval("document.querySelector('[data-composer-input]').focus()")
    await win!.type('Write the long answer.')
    await win!.press('Enter')
    // A reader in history who sends stays there (main's run-start snap needs the end within 64 px), and the
    // windowed thread draws only the turns in view: go to the end to watch the reply, as a person would.
    await win!.waitFor("!!document.querySelector('.thread-jump-bottom')", 'the jump to the end', 30_000)
    await win!.click('.thread-jump-bottom')
    // Poll with a long per-call patience: while the stream renders the page can stop answering for seconds; the
    // longest answer time is the worst main-thread stall a person would feel.
    let stall = 0
    let storedAt = 0
    let jumped = false
    const deadline = performance.now() + 900_000
    for (;;) {
      if (performance.now() > deadline)
        throw new Error(`no end of the reply in 900 s (worst stall ${stall} ms)`)
      const stored = ended()
      if (stored?.display_kind === 'failed_turn') {
        store.close()
        throw new Error(`the turn ended without the reply: ${stored.content.slice(0, 120)}`)
      }
      if (stored?.content.includes('REPLYENDMARK') && storedAt === 0) {
        // The reader scrolled back: like main (no snap to the end on a send unless within 64 px of it), the
        // thread leaves them there and the reply lands below its window. They go down with the jump button.
        storedAt = performance.now()
        jumped = await win!.eval<boolean>(
          "(() => { const b = document.querySelector('.thread-jump-bottom'); if (!b) return false; b.click(); return true })()",
        )
      }
      if (storedAt > 0 && performance.now() - storedAt > 60_000) {
        // The backend finished the turn a minute ago and the screen still lacks its end: say what the screen shows.
        store.close()
        await win!.screenshot(join(runDir, 'long-reply.png')).catch(() => undefined)
        const seen = await win!
          .eval<string>(
            `(() => { const t = document.querySelector('.thread-scroll')?.textContent ?? ''; return JSON.stringify({ chars: t.length, start: t.includes(${JSON.stringify(long.slice(0, 40))}), tail: t.slice(-160) }) })()`,
          )
          .catch(error => String(error))
        throw new Error(`stored, not on screen 60 s later (jump ${jumped}; worst stall ${stall} ms): ${seen}`)
      }
      const asked = performance.now()
      // textContent, not innerText: the probe must not lay out a thread of thousands of elements four times a second.
      // oxlint-disable-next-line no-await-in-loop -- one probe at a time
      const done = await win!
        .eval<boolean>(
          `document.querySelector('.thread-scroll')?.textContent.includes('${MARK}') ?? false`,
        )
        .catch(() => false)
      stall = Math.max(stall, Math.round(performance.now() - asked))
      if (done) break
      // oxlint-disable-next-line no-await-in-loop
      await Bun.sleep(250)
    }
    store.close()
    const shown = storedAt > 0 ? Math.round(performance.now() - storedAt) : 0
    return `worst main-thread stall ${stall} ms; ${jumped ? `end on screen ${shown} ms after the jump to the bottom` : 'end on screen without a jump'}`
  })

  await act('click around fast: 15 chats, 80 ms apart, then settle', async () => {
    const titles = await win!.eval<string[]>(
      "[...document.querySelectorAll('.portal-session-open')].slice(0, 15).map(r => r.innerText.split('\\n')[0])",
    )
    for (const title of titles) {
      // oxlint-disable-next-line no-await-in-loop
      await win!.eval(`${rowsWith(title)}?.click()`)
      // oxlint-disable-next-line no-await-in-loop
      await Bun.sleep(80)
    }
    const last = await settle(400, 60_000)
    return `${titles.length} clicks; settled ${last} ms after the last`
  })
} finally {
  win?.close()
  app?.kill('SIGKILL')
  spawnSync(PYTHON, [join(HERE, 'stop.py'), home], { stdio: 'inherit' })
  provider.kill('SIGTERM')
}

writeFileSync(
  out,
  JSON.stringify({ surface: 'desktop', home, giant: root, giant_messages: giantMessages, actions }, null, 1),
)
spawnSync(PYTHON, [join(HERE, 'sqltrace.py'), '--attribute', out, trace, join(home, 'state.db')], {
  stdio: 'inherit',
})
console.log(`wrote ${out}`)
