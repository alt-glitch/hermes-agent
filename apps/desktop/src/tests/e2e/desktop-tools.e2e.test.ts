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

test(`portal: Desktop tool opens, reads and closes the owning chat preview`, async () => {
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
  const app = await w.launch()
  await guard(w, app, 'desktop-tools-portal', async () => {
    await sendPrompt(app, 'Display the example page')
    await app.waitFor(answered('Opened the example.'), 'preview tool reply')
    await app.waitFor(
      `document.querySelector('.browser-panel webview')?.getTitle() === 'My page' && document.querySelector('.preview-tab[data-active="true"]')?.textContent.includes('Sample page')`,
      'local page in active preview',
    )
    await sendPrompt(app, 'Read a few characters')
    await app.waitFor(answered('Requested the excerpt.'), 'page read')
    const read = w.requests().findLast(entry => entry.body['stream'] === true)
    expect(JSON.stringify(read?.body['messages'])).toContain('INITIAL_READ')
    expect(JSON.stringify(read?.body['messages'])).not.toContain('SECRET')
    await sendPrompt(app, 'Dismiss the example')
    await app.waitFor(answered('Dismissed that page.'), 'preview closed')
    expect(await app.eval("!!document.querySelector('.browser-panel')")).toBe(false)
    await sendPrompt(app, 'Try the unsupported address')
    await app.waitFor(answered('That scheme is unavailable.'), 'invalid preview rejected')
    expect(await app.eval("!!document.querySelector('.browser-panel')")).toBe(false)
    const last = w.requests().findLast(entry => entry.body['stream'] === true)
    expect(JSON.stringify(last?.body['messages'])).toContain('Choose a web URL or a local file')
  })
}, 120000)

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
    await sendPrompt(app, 'Show the terminal')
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
    await sendPrompt(app, 'Read the terminal')
    await app.waitFor(answered('Read the visible terminal.'), 'terminal read')
    const visible = w.requests().findLast(entry => entry.body['stream'] === true)
    expect(JSON.stringify(visible?.body['messages'])).toContain('visible-23-marker')
    await app.click('button[aria-label="Hide terminal"]')
    await sendPrompt(app, 'Read again')
    await app.waitFor(answered('No terminal is visible.'), 'hidden terminal refusal')
    const hidden = w.requests().findLast(entry => entry.body['stream'] === true)
    expect(JSON.stringify(hidden?.body['messages'])).toContain('There is no active terminal')
    await sendPrompt(app, 'Run a background task')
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

const composerTarget = '[data-tour="composer"]'
const bubble = "document.querySelector('[data-guidance]')"

test('portal: agent tours spotlight only the active chat and named controls', async () => {
  const w = await World.create(
    [
      { tool_calls: [{ name: 'gui_tour', arguments: { action: 'targets' } }] },
      { text: 'Read the visible controls.' },
      {
        tool_calls: [
          {
            name: 'gui_tour',
            arguments: {
              action: 'start',
              steps: [
                { selector: composerTarget, title: 'Write a message' },
                { title: 'All set', text: 'That is all.' },
              ],
            },
          },
        ],
      },
      { text: 'Follow the steps.' },
      {
        tool_calls: [
          {
            name: 'gui_tour',
            arguments: { action: 'show', selector: '[data-composer-input]', text: 'Not a stable control' },
          },
        ],
      },
      { text: 'Skipped that control.' },
      { tool_calls: [{ name: 'gui_tour', arguments: { action: 'start', preset: 'quick' } }] },
      { text: 'Built-in tour started.' },
    ],
    { aux: 'Guidance' },
  )
  world = w
  const app = await w.launch()
  const results = () =>
    JSON.stringify(w.requests().findLast(entry => entry.body['stream'] === true)?.body['messages'])
  await guard(w, app, 'desktop-tour', async () => {
    await sendPrompt(app, 'Name the available controls.')
    await app.waitFor(answered('Read the visible controls.'), 'target selectors')
    expect(results()).toContain('data-tour')
    expect(results()).toContain('composer')
    await sendPrompt(app, 'Help me send a message.')
    await app.waitFor(answered('Follow the steps.'), 'tour response')
    await app.waitFor(`${bubble}?.innerText.includes('Write a message')`, 'the first step')
    await app.click('[data-guidance] [data-next]')
    await app.waitFor(`${bubble}?.innerText.includes('All set')`, 'the second step')
    await app.press('Escape')
    await app.waitFor(`!${bubble}`, 'escape dismisses the tour')
    await sendPrompt(app, 'Try to highlight a private field.')
    await app.waitFor(answered('Skipped that control.'), 'unavailable target')
    expect(await app.eval(`!!${bubble}`)).toBe(false)
    expect(results()).toContain('No element matches')
    await sendPrompt(app, 'Show the quick tour.')
    await app.waitFor(answered('Built-in tour started.'), 'guided tour')
    await app.waitFor(`${bubble}?.innerText.includes('Your chats')`, 'first visible quick-tour target')
    await app.eval("location.hash='#/settings'")
    await app.waitFor(
      `!${bubble} && !!document.querySelector('.sp-main')`,
      'tour cannot follow into Settings',
    )
  })
}, 120_000)

test('portal: agent tips use plain text and respect dismissal', async () => {
  const hint = {
    name: 'show_tip',
    arguments: { selector: composerTarget, text: 'Type <b>here</b>.', title: 'One hint' },
  }
  const w = await World.create(
    [
      { tool_calls: [hint] },
      { text: 'A useful reminder.' },
      { tool_calls: [hint] },
      { text: 'I already told you.' },
    ],
    { aux: 'Hints' },
  )
  world = w
  const app = await w.launch()
  await guard(w, app, 'desktop-tip', async () => {
    await sendPrompt(app, 'Give me a hint.')
    await app.waitFor(answered('A useful reminder.'), 'tip response')
    await app.waitFor(`${bubble}?.innerText.includes('Type <b>here</b>.')`, 'plain text tip')
    await app.click('[data-guidance] [data-dismiss]')
    await app.waitFor(`!${bubble}`, 'tip dismissed')
    await sendPrompt(app, 'Say that again.')
    await app.waitFor(answered('I already told you.'), 'repeated hint response')
    expect(await app.eval(`!!${bubble}`)).toBe(false)
    const saved =
      "window.hermes.invoke('prefs.read').then(({values})=>values['hermes.desktop.tips.retired.v1'])"
    expect(await app.eval<string>(saved)).toMatch(/^\["agent:[0-9a-f]{16}"\]$/)
    await app.eval("location.hash='#/settings?tab=config:appearance&setting=appearance.tips'")
    const reset = '[id="setting-field-appearance.tips"] .s-row-desc button'
    const shown = `document.querySelector('${reset}')`
    await app.waitFor(`${shown}?.textContent.includes('Show 1 tip again')`, 'reset retired tips')
    await app.click(reset)
    await app.waitFor(`!${shown}`, 'reset completed')
    expect(await app.eval(saved)).toBeUndefined()
  })
}, 120_000)

test('portal: preview tours stay with the visible page and expose only named controls', async () => {
  const w = await World.create(
    dir => [
      preview({ action: 'open', url: join(dir, 'walkthrough.html'), label: 'Checklist' }),
      { text: 'Checklist opened.' },
      { tool_calls: [{ name: 'gui_tour', arguments: { action: 'targets', surface: 'preview' } }] },
      { text: 'Found the controls.' },
      {
        tool_calls: [
          {
            name: 'gui_tour',
            arguments: { action: 'show', surface: 'preview', selector: '#export', title: 'Export now' },
          },
        ],
      },
      { text: 'Look at the export button.' },
      {
        tool_calls: [
          {
            name: 'gui_tour',
            arguments: {
              action: 'start',
              surface: 'preview',
              steps: [
                { selector: '#export', title: 'Export again' },
                { selector: '[data-tour="help"]', title: 'Ask for help' },
              ],
            },
          },
        ],
      },
      { text: 'Here are both controls.' },
      {
        tool_calls: [
          {
            name: 'gui_tour',
            arguments: {
              action: 'show',
              surface: 'preview',
              selector: 'button,#secret',
              title: 'Not a stable selector',
            },
          },
        ],
      },
      { text: 'Unknown target refused.' },
    ],
    { aux: 'Guide checklist' },
  )
  world = w
  writeFileSync(
    join(w.dir, 'walkthrough.html'),
    '<title>Checklist</title><button id="export">Save report</button><input id="secret" type="password" value="SECRET"><button hidden id="private">PRIVATE</button><button id="same">ONE</button><button id="same">TWO</button><form><button aria-label="TOKEN" id="private-submit">PRIVATE FORM</button></form><button contenteditable id="secret-note">SECRET NOTE</button><button data-tour="help">Help me</button><button id="masked">Yes<span style="opacity:0">PRIVATE HINT</span></button><button id="mask2">OK<span style="position:absolute;left:-99999px">PRIVATE OFFSCREEN</span></button><button id="mask3">OK<span style="position:absolute;clip-path:inset(100%)">PRIVATE CLIP</span></button><button form="linked" id="private-form">PRIVATE LINK</button><form id="linked"></form><script>document.querySelectorAll=()=>{throw Error("page script")}</script>',
  )
  const app = await w.launch()
  await guard(w, app, 'preview-guidance', async () => {
    await sendPrompt(app, 'Open my checklist.')
    await app.waitFor(answered('Checklist opened.'), 'example page')
    const guest = "document.querySelector('.browser-panel webview')"
    await app.waitFor(`${guest}?.getTitle()==='Checklist'`, 'local test page')
    await sendPrompt(app, 'Find available controls.')
    await app.waitFor(answered('Found the controls.'), 'read controls')
    const results = JSON.stringify(
      w.requests().findLast(entry => entry.body['stream'] === true)?.body['messages'],
    )
    expect(results).toContain('Save report')
    for (const value of ['PRIVATE', 'SECRET', '#secret', '#same', 'TOKEN', 'private-submit'])
      expect(results).not.toContain(value)
    await sendPrompt(app, 'Show me the export button.')
    await app.waitFor(answered('Look at the export button.'), 'guided preview response')
    await app.waitFor(`${bubble}?.innerText.includes('Export now')`, 'guest anchor')
    expect(
      await app.eval(
        `(()=>{const g=${guest}.getBoundingClientRect(),t=document.querySelector('.tour-spotlight').getBoundingClientRect();return t.x>=g.x && t.y>=g.y && t.right<=g.right && t.bottom<=g.bottom && t.width>12 && t.width<g.width/2})()`,
      ),
    ).toBe(true)
    await app.screenshot(join(w.dir, 'preview-guidance.png'))
    await app.eval(`${guest}.reload()`)
    await app.waitFor(`!${bubble}`, 'reload invalidates the prior page')
    await sendPrompt(app, 'Show both controls.')
    await app.waitFor(answered('Here are both controls.'), 'a multi-step preview tour')
    await app.waitFor(`${bubble}?.innerText.includes('Export again')`, 'first guest control')
    await app.click('[data-guidance] [data-next]')
    await app.waitFor(`${bubble}?.innerText.includes('Ask for help')`, 'second guest control')
    await app.eval(`${guest}.executeJavaScript('document.querySelector("[data-tour]").hidden=true')`)
    await app.waitFor(`!${bubble}`, 'a vanished control closes its tour')
    await sendPrompt(app, 'Try the unlisted selector.')
    await app.waitFor(answered('Unknown target refused.'), 'guest target refused')
    expect(await app.eval(`!!${bubble}`)).toBe(false)
    expect(
      JSON.stringify(w.requests().findLast(entry => entry.body['stream'] === true)?.body['messages']),
    ).toContain('No element matches')
  })
}, 120_000)
