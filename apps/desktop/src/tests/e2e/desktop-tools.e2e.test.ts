/** Tool -> gateway -> the submitting Electron window, and the tool result back to the model.
 * The HTML file and conversation both live in the disposable test home. */
import { afterEach, expect, test } from 'bun:test'
import { writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { pressKeys } from '../../../tests/e2e/harness'
import { guard, sendPrompt } from './conversation.e2e.test'
import { World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const answered = (text: string) =>
  `[...document.querySelectorAll('.response-text')].some(node => node.innerText.includes(${JSON.stringify(text)})) && !document.querySelector('[aria-label="Stop"]')`
const preview = (args: Record<string, string | number>) => ({
  tool_calls: [{ name: 'desktop_preview', arguments: args }],
})

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: Desktop tool opens, reads and closes the owning chat preview`, async () => {
    const w = await World.create(
      dir => [
        preview({ action: 'open', url: join(dir, 'my fixture.html'), label: 'Sample page' }),
        { text: 'Opened the example.' },
        preview({ action: 'read', start: 3, count: 12 }),
        { text: 'Requested the excerpt.' },
        preview({ action: 'close', url: join(dir, 'my fixture.html') }),
        { text: 'Dismissed that page.' },
        preview({ action: 'open', url: 'javascript:void(0)' }),
        { text: 'That scheme is unavailable.' },
      ],
      { aux: 'Page test' },
    )
    world = w
    writeFileSync(
      join(w.dir, 'my fixture.html'),
      '<!doctype html><title>My page</title><p>ZZZINITIAL_READ!<span style="display:none">SECRET</span></p>',
    )
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, app, 'desktop-tools-' + shell, async () => {
      await sendPrompt(app, shell, 'Display the example page')
      await app.waitFor(answered('Opened the example.'), 'preview tool reply')
      await app.waitFor(
        `document.querySelector('.browser-panel webview')?.getTitle() === 'My page' && document.querySelector('.preview-tab[data-active="true"]')?.textContent.includes('Sample page')`,
        'local page in active preview',
      )
      await sendPrompt(app, shell, 'Read a few characters')
      await app.waitFor(answered('Requested the excerpt.'), 'page read')
      const read = w.requests().findLast(entry => entry.body['stream'] === true)
      expect(JSON.stringify(read?.body['messages'])).toContain('INITIAL_READ')
      expect(JSON.stringify(read?.body['messages'])).not.toContain('SECRET')
      await sendPrompt(app, shell, 'Dismiss the example')
      await app.waitFor(answered('Dismissed that page.'), 'preview closed')
      expect(await app.eval("!!document.querySelector('.browser-panel')")).toBe(false)
      await sendPrompt(app, shell, 'Try the unsupported address')
      await app.waitFor(answered('That scheme is unavailable.'), 'invalid preview rejected')
      expect(await app.eval("!!document.querySelector('.browser-panel')")).toBe(false)
      const last = w.requests().findLast(entry => entry.body['stream'] === true)
      expect(JSON.stringify(last?.body['messages'])).toContain('Choose a web URL or a local file')
    })
  }, 120000)
}

test('Desktop tool can read a visible terminal, cannot read a hidden shell, and the job view never stops its process', async () => {
  const w = await World.create(
    [
      { tool_calls: [{ name: 'focus_pane', arguments: { pane: 'terminal' } }] },
      { text: 'Terminal is open.' },
      { tool_calls: [{ name: 'read_terminal', arguments: {} }] },
      { text: 'Read the visible terminal.' },
      { tool_calls: [{ name: 'read_terminal', arguments: {} }] },
      { text: 'No terminal is visible.' },
      {
        tool_calls: [
          { name: 'terminal', arguments: { command: 'echo ongoing-job; sleep 60', background: true } },
        ],
      },
      { text: 'Started the task.' },
    ],
    { aux: 'Terminal test' },
  )
  world = w
  const app = await w.launch()
  await guard(w, app, 'desktop-terminal', async () => {
    await sendPrompt(app, 'portal', 'Show the terminal')
    await app.waitFor(answered('Terminal is open.'), 'terminal tool')
    await app.waitFor(
      `!!document.querySelector('.workspace-console:not([hidden]) [data-terminal-status="live"] textarea')`,
      'shell started',
    )
    await app.eval(`document.querySelector('.workspace-console textarea').focus()`)
    await app.type('echo visible-$((10+13))-marker')
    await app.press('Enter')
    await app.waitFor(
      `document.querySelector('.xterm-rows')?.textContent.includes('visible-23-marker')`,
      'terminal output',
    )
    await sendPrompt(app, 'portal', 'Read the terminal')
    await app.waitFor(answered('Read the visible terminal.'), 'terminal read')
    const visible = w.requests().findLast(entry => entry.body['stream'] === true)
    expect(JSON.stringify(visible?.body['messages'])).toContain('visible-23-marker')
    await app.click('button[aria-label="Hide terminal"]')
    await sendPrompt(app, 'portal', 'Read again')
    await app.waitFor(answered('No terminal is visible.'), 'hidden terminal refusal')
    const hidden = w.requests().findLast(entry => entry.body['stream'] === true)
    expect(JSON.stringify(hidden?.body['messages'])).toContain('There is no active terminal')
    await sendPrompt(app, 'portal', 'Run a background task')
    const job = '[data-process-state="running"]'
    await app.waitFor(`!!document.querySelector('${job} button[aria-label="Stop"]')`, 'live job')
    await app.click(job + ' button:not([aria-label])')
    await app.waitFor(
      "document.querySelector('.workspace-job-output')?.textContent.includes('ongoing-job')",
      'live output',
    )
    await app.click('.workspace-terminal-tab:has([aria-selected="true"]) [aria-label="Close terminal"]')
    await app.waitFor("!document.querySelector('.workspace-job-output')", 'job tab closed')
    expect(await app.eval(`!!document.querySelector('${job}')`)).toBe(true)
    await app.click(job + ' button:not([aria-label])')
    await app.waitFor("!!document.querySelector('.workspace-job-output')", 'job reopened')
    await app.eval("document.querySelector('.workspace-job-output').focus()")
    pressKeys('Control_L', 'r')
    pressKeys('Control_L', 'w')
    await app.waitFor(
      `!document.querySelector('.workspace-job-output') && !!document.querySelector('${job}') && !!document.querySelector('.workspace-console')`,
      'native close dismissed only the monitor',
    )
    await app.click(job + ' button[aria-label="Stop"]')
    await app.waitFor(`!document.querySelector('${job}')`, 'user stopped task')
  })
}, 120000)
