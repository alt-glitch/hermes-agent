/**
 * The conversation flows a user meets, in the real app against the real backend and the fake
 * model, in both shells: open a stored chat; resume after a restart; stop a reply; approve a
 * command; answer a clarifying question; switch chats mid-stream and come back; attach a file;
 * see a failed turn's words.
 */

import { afterEach, expect, test } from 'bun:test'
import { appendFileSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { field, parseJson } from '@hermes/wire'

import { guard, sendPrompt } from './conversation.e2e.test'
import { World, type AppWindow, type Step } from './world'

const SHELL_KEY = 'hermes.desktop.agentShell.v1'
const SHELLS = ['portal', 'classic'] as const
type ShellName = (typeof SHELLS)[number]

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const prefs = (shell: ShellName) => (shell === 'classic' ? { [SHELL_KEY]: 'false' } : {})

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`

/** Click the list row whose title is `title`. */
const openRow = async (window: AppWindow, title: string): Promise<void> => {
  await window.waitFor(
    `[...document.querySelectorAll('.portal-chat-row-main, .classic-session-title')].some(b => b.innerText.trim() === ${JSON.stringify(title)})`,
    `the row ${title}`,
  )
  await window.eval(
    `[...document.querySelectorAll('.portal-chat-row-main, .classic-session-title')].find(b => b.innerText.trim() === ${JSON.stringify(title)}).click()`,
  )
}

/** Click the button whose accessible name is `name`. */
const press = async (window: AppWindow, name: string): Promise<void> => {
  const selector = `[aria-label=${JSON.stringify(name)}]`
  await window.waitFor(`!!document.querySelector(${JSON.stringify(selector)})`, `the ${name} button`)
  await window.click(selector)
}

const run = (
  name: string,
  steps: readonly Step[],
  body: (w: World, window: AppWindow, shell: ShellName) => Promise<void>,
  setup?: (w: World) => void,
) => {
  for (const shell of SHELLS) {
    test(`${shell}: ${name}`, async () => {
      const w = await World.create(steps, { aux: 'A titled chat' })
      world = w
      setup?.(w)
      const window = await w.launch({ prefs: prefs(shell) })
      await guard(w, window, `${name.replaceAll(' ', '-')}-${shell}`, () => body(w, window, shell))
    }, 120_000)
  }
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

for (const shell of SHELLS) {
  test(`${shell}: resume after the app restarts`, async () => {
    const w = await World.create([{ text: 'Kept across restarts.' }], { aux: 'Restart chat' })
    world = w
    const first = await w.launch({ prefs: prefs(shell) })
    await guard(w, first, `restart-first-${shell}`, async () => {
      await sendPrompt(first, shell, 'Remember this')
      await first.waitFor(has('Kept across restarts.'), 'the reply')
      await first.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
    })
    const second = await w.launch({ prefs: prefs(shell) })
    await guard(w, second, `restart-second-${shell}`, async () => {
      await openRow(second, 'Restart chat')
      await second.waitFor(has('Kept across restarts.'), 'the reply after the restart')
      expect(await second.eval<boolean>(has('Remember this'))).toBe(true)
    })
  }, 120_000)
}

const LONG = Array.from({ length: 80 }, (_, i) => `word${i}`).join(' ')

const TALL = Array.from({ length: 150 }, (_, i) => `para${i}`).join('\n\n')

/** How far the transcript sits from its end, in pixels. */
const fromEnd = `(() => { const s = document.querySelector('.thread-scroll'); return s.scrollHeight - s.scrollTop - s.clientHeight })()`

// main's transcript follows a streaming reply only while the reader is at the end (use-stick-to-bottom);
// scrolling up to read must not be undone by the next delta.
run(
  'scroll up while a reply streams and stay there',
  [{ text: TALL, chunk_delay: 0.03 }],
  async (_w, window, shell) => {
    await sendPrompt(window, shell, 'Write a tall answer')
    await window.waitFor(has('para100'), 'the reply to fill the view')
    // The transcript itself scrolls (the reply is taller than the view), and sits at its end.
    expect(
      await window.eval<number>(
        `(() => { const s = document.querySelector('.thread-scroll'); return s.scrollHeight - s.clientHeight })()`,
      ),
    ).toBeGreaterThan(200)
    expect(await window.eval<number>(fromEnd)).toBeLessThan(8)
    await window.eval(
      `(() => { const s = document.querySelector('.thread-scroll'); s.dispatchEvent(new WheelEvent('wheel', { deltaY: -2000, bubbles: true })); s.scrollTop = 0; return true })()`,
    )
    await window.waitFor(has('para149'), 'the reply to finish')
    await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
    expect(await window.eval<number>(`document.querySelector('.thread-scroll').scrollTop`)).toBeLessThan(40)
  },
)

run('stop a reply while it streams', [{ text: LONG, chunk_delay: 0.15 }], async (_w, window, shell) => {
  await sendPrompt(window, shell, 'Write a long answer')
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
  async (_w, window, shell) => {
    await sendPrompt(window, shell, 'Clean the build folder.')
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
  async (w, window, shell) => {
    await sendPrompt(window, shell, 'Clean the build folder.')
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
  async (_w, window, shell) => {
    await sendPrompt(window, shell, 'I like green tea.')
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
  async (w, window, shell) => {
    await sendPrompt(window, shell, 'First prompt')
    await window.waitFor(has('First answer.'), 'the first answer')
    await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
    const endpoint = parseJson(readFileSync(join(w.home, 'rpc', 'endpoint.json'), 'utf8'))
    const pid = field(field(endpoint, 'process'), 'pid')
    expect(typeof pid).toBe('number')
    process.kill(Number(pid), 'SIGKILL')
    // Main notices after three missed health probes, 5 s apart.
    await window.waitFor(has('Hermes stopped working in the background'), 'the toast', 45_000)
    await window.click('.toast-action')
    await window.waitFor(`!${has('Hermes stopped working in the background')}`, 'the toast to leave')
    // The new server takes a few seconds to start; a send before it answers is refused and its
    // words stay in the composer, so Enter again until one is taken.
    await sendPrompt(window, shell, 'Second prompt')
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
  async (w, window, shell) => {
    await sendPrompt(window, shell, 'Paint it')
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

run(
  'switch chats mid-stream and come back',
  [{ text: 'Stored before.' }, { text: LONG, chunk_delay: 0.05 }],
  async (_w, window, shell) => {
    await sendPrompt(window, shell, 'Stream for a while')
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

run('a failed turn shows why', [{ status: 401, error: 'invalid api key' }], async (_w, window, shell) => {
  await sendPrompt(window, shell, 'Try to answer')
  await window.waitFor(`!!document.querySelector('.turn-end-failed')`, 'the failure', 60_000)
  await window.screenshot(`${world?.dir}/failed-${shell}.png`)
})

run(
  'attach a file by dropping it on the composer',
  [{ text: 'I read your file.' }],
  async (w, window, shell) => {
    const file = join(w.dir, 'notes.txt')
    writeFileSync(file, 'attached contents\n')
    const target = '[data-composer-input]'
    await window.waitFor(`!!document.querySelector(${JSON.stringify(target)})`, 'the composer')
    const box = await window.eval<{ x: number; y: number }>(
      `(() => { const r = document.querySelector(${JSON.stringify(target)}).getBoundingClientRect(); return { x: r.x + 20, y: r.y + 10 } })()`,
    )
    const data = { items: [], files: [file], dragOperationsMask: 1 }
    for (const type of ['dragEnter', 'dragOver', 'drop'])
      // oxlint-disable-next-line no-await-in-loop -- one drag, in order
      await window.page.call('Input.dispatchDragEvent', { type, x: box.x, y: box.y, data })
    await window.waitFor(`!!document.querySelector('.composer-attachment')`, 'the attachment tile')
    expect(await window.eval<string>(`document.querySelector('.composer-attachment')?.innerText`)).toContain(
      'notes.txt',
    )
    await sendPrompt(window, shell, 'Read this')
    await window.waitFor(has('I read your file.'), 'the reply')
    // The backend holds the file under the attachment id the send carried. It does not reach the
    // model yet: rpc's engine runs `run_turn(job.text)` without `job.attachments` (plan, needs).
    expect(readdirSync(join(w.home, 'attachments')).length).toBe(1)
    expect(await window.eval<number>(`document.querySelectorAll('.composer-attachment').length`)).toBe(0)
  },
)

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

for (const shell of SHELLS) {
  test(`${shell}: a refused command stays refused after restart`, async () => {
    const w = await World.create(
      [
        { tool_calls: [{ name: 'terminal', arguments: { command: 'rm -rf build-output/' } }] },
        { text: 'Keeping the folder.' },
      ],
      { aux: 'Keep build' },
    )
    world = w
    const first = await w.launch({ prefs: prefs(shell) })
    await guard(w, first, `refuse-first-${shell}`, async () => {
      await sendPrompt(first, shell, 'Clean the build folder.')
      await first.waitFor(`!!document.querySelector('.approval-card')`, 'the approval card', 60_000)
      await first.click('.approval-actions .approval-button:first-child')
      await expectRefusal(first)
    })
    const second = await w.launch({ prefs: prefs(shell) })
    await guard(w, second, `refuse-second-${shell}`, async () => {
      await openRow(second, 'Keep build')
      await expectRefusal(second)
    })
  }, 120_000)
}
