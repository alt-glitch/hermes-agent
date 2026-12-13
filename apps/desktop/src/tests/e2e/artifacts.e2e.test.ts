/** A scripted assistant delivers real files. Exercise retrieval via the rail
 * and return to the chat after a clean renderer restart. */
import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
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
import { pathToFileURL } from 'node:url'
import { guard, sendPrompt } from './conversation.e2e.test'
import { dropFile } from './flows.e2e.test'
import { HERMES, until, World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const library = async (window: AppWindow) => {
  const row = 'document.querySelector(\'.portal-rail button[aria-label="Library"]\')'
  await window.waitFor('!!(' + row + ')', 'the Library entry')
  await window.eval('(' + row + ').click()')
  await window.waitFor(
    'document.querySelector(\'.library-page button[title="brief.md"]\')?.getBoundingClientRect().width > 60',
    'a visible generated document',
  )
}

test('portal: simple chat items count routines before the first message and include the first delivery', async () => {
  const w = await World.create(
    dir => {
      const file = join(dir, 'plan.md')
      writeFileSync(file, '# Plan')
      return [{ text: 'Plan complete.\nMEDIA:' + file }]
    },
    { aux: 'Plan' },
  )
  world = w
  mkdirSync(join(w.home, 'cron'))
  const jobs = [
    {
      id: 'brief',
      name: 'Morning brief',
      prompt: 'Summarize reports',
      enabled: false,
      state: 'paused',
      schedule: { kind: 'interval', minutes: 30, display: 'every 30m' },
    },
  ]
  writeFileSync(join(w.home, 'cron/jobs.json'), JSON.stringify({ jobs }))
  const app = await w.launch({ prefs: { 'hermes.desktop.interfaceMode.v1': 'simple' } })
  await guard(w, app, 'simple-items', async () => {
    await app.waitFor(
      'document.querySelector(".chat-items-count")?.textContent.trim()==="1 item"',
      'draft item count',
    )
    await app.click('.chat-items-count')
    await app.waitFor(
      `!!document.querySelector('.chat-items button[title="Morning brief"]') && document.querySelector(".chat-items [role=tab][aria-selected=true]")?.getAttribute("aria-label")==="All, 1"`,
      'the selected agent’s routine',
    )
    expect(w.requests().length).toBe(0)
    await app.click('.chat-items-count')
    await app.waitFor('!document.querySelector(".chat-items")', 'closed pane')
    await app.click('.chat-items-count')
    await app.waitFor('!!document.querySelector(".chat-items")', 'reopened draft items')
    await sendPrompt(app, 'Make a plan')
    await app.waitFor(
      'document.querySelector(".chat-items-count")?.textContent.trim()==="2 items"',
      'routine and file count',
    )
    await app.waitFor(
      `!!document.querySelector('.chat-items [role=tab][aria-label="Files, 1"]') && !!document.querySelector('.chat-items-count[aria-pressed=true]')`,
      'items stay open as the draft becomes a chat',
    )
    await app.eval('document.querySelector(".chat-items [role=tab][aria-selected=true]").focus()')
    for (const label of ['Routines, 1', 'Library, 0', 'Files, 1']) {
      await app.press('ArrowRight')
      await app.waitFor(
        `document.querySelector('.chat-items [role=tab][aria-selected=true]')?.getAttribute('aria-label')==="${label}"`,
        'keyboard navigation to ' + label,
      )
    }
    await app.waitFor(
      `!!document.querySelector('.chat-items button[title="plan.md"]') && !document.querySelector('.chat-items button[title="Morning brief"]')`,
      'filtered items',
    )
    await app.screenshot(w.dir + '/simple-items.png')
  })
}, 120_000)

test(`portal: artifact library finds deliveries, previews a document and resumes its chat after restart`, async () => {
  const w = await World.create(
    dir => {
      writeFileSync(join(dir, 'brief.md'), '# Brief\n\nA **generated** document.')
      const linked = join(dir, 'home', 'artifacts', 'prior account.md')
      mkdirSync(join(dir, 'home', 'artifacts'), { recursive: true })
      writeFileSync(linked, 'An **existing** report.')
      writeFileSync(
        join(dir, 'sample.svg'),
        '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><circle r="10" cx="10" cy="10"/></svg>',
      )
      return [
        {
          text: [
            'The brief is ready.',
            'MEDIA:' + join(dir, 'brief.md'),
            'MEDIA:' + join(dir, 'sample.svg'),
            '[Prior report](' + pathToFileURL(linked).href + ')',
            'See [notes](https://example.org/notes).',
          ].join('\n'),
        },
      ]
    },
    { aux: 'Recently delivered' },
  )
  world = w
  mkdirSync(join(w.home, 'cron'))
  const jobs = ['Weekly briefing', 'Daily briefing'].map((name, i) => ({
    id: 'brief' + i,
    name,
    prompt: 'Summarize reports',
    enabled: false,
    state: 'paused',
    schedule: { kind: 'interval', minutes: 30, display: 'every 30m' },
  }))
  writeFileSync(join(w.home, 'cron/jobs.json'), JSON.stringify({ jobs }))
  const app = await w.launch()
  let route = ''
  await guard(w, app, 'library-portal', async () => {
    await sendPrompt(app, 'Prepare my brief')
    await app.waitFor(
      'document.body.innerText.includes("The brief is ready.") && !document.querySelector(\'[aria-label="Stop"]\')',
      'saved output',
    )
    route = await app.eval<string>('location.hash')
    await app.waitFor(
      'document.querySelector(\'.response-text .inline-delivery button[title="brief.md"]\')?.getBoundingClientRect().width > 40 && document.querySelector(".response-text .inline-delivery img")?.naturalWidth===20',
      'completed deliveries render in the assistant reply',
    )
    expect(await app.text('.response-text')).not.toContain('MEDIA:')
    await app.click('.response-text .inline-delivery button[title="brief.md"]')
    await app.waitFor(
      'document.querySelector(".library-preview [data-streamdown=strong]")?.textContent==="generated"',
      'inline delivery preview',
    )
    await app.press('Escape')
    await app.waitFor('!document.querySelector(".library-preview")', 'closed delivery')
    await app.click('.response-text .chat-file-link')
    await app.waitFor(
      'document.querySelector(".library-preview [data-streamdown=strong]")?.textContent==="existing"',
      'an ordinary file link opens without publishing a new artifact',
    )
    await app.press('Escape')
    await app.waitFor('!document.querySelector(".library-preview")', 'closed file link')
    await app.click('button[aria-label="Chat items"]')
    await app.waitFor(
      'document.querySelectorAll(".chat-items [data-kind=files] > button").length === 2 && !!document.querySelector(".chat-items [data-kind=web] > button")',
      'chat files and link',
    )
    await app.screenshot(w.dir + '/chat-items-portal.png')
    await app.click('.chat-items button[title="brief.md"]')
    await app.waitFor(
      'document.querySelector(".library-preview [data-streamdown=strong]")?.textContent==="generated"',
      'chat item preview',
    )
    await app.press('Escape')
    await app.waitFor('!document.querySelector(".library-preview")', 'closed chat item')
    await app.click('button[aria-label="Chat items"]')
    await library(app)
    await app.waitFor('document.querySelector(".library-tile img")?.naturalWidth===20', 'image bytes')
    // main draws the Library across the frame beside the rail, without the Chats panel.
    expect(await app.eval("!!document.querySelector('.portal-frame-page .library-page')")).toBe(true)
    expect(await app.eval("!!document.querySelector('.portal-chats-panel')")).toBe(false)
    await app.screenshot(w.dir + '/library-list-portal.png')
    await app.click('.library-tile')
    await app.waitFor(
      'document.querySelector(".library-image-view img")?.naturalWidth===20 && document.querySelector(".library-image-view img").getBoundingClientRect().height > 40',
      'image lightbox',
    )
    const fit = '.library-preview [aria-label="Fit"]'
    expect(await app.text(fit + '[aria-pressed=true]')).toBe('Fit')
    await app.click('.library-preview [aria-label="Zoom in"]')
    expect(await app.text(fit + '[aria-pressed=false]')).toBe('150%')
    await app.click(fit)
    expect(await app.text(fit + '[aria-pressed=true]')).toBe('Fit')
    await app.press('Escape')
    await app.waitFor('!document.querySelector(".library-preview")', 'closed image')
    await app.eval('document.querySelector(".library-search input").focus()')
    await app.type('brief.md')
    await app.waitFor(
      'document.querySelectorAll(".library-table tbody tr").length===1 && !document.querySelector(".library-tile")',
      'filtered files',
    )
    await app.click('.library-table button[title="brief.md"]')
    await app.waitFor(
      'document.querySelector(".library-preview [data-streamdown=strong]")?.textContent==="generated"',
      'rendered Markdown',
    )
    expect(await app.text('.library-mode [aria-pressed=true]')).toBe('Preview')
    await app.click('.library-mode button:last-child')
    await app.waitFor(
      'document.querySelector(".library-detail pre code")?.textContent.includes("# Brief")',
      'the source view preserves Markdown markup',
    )
    expect(await app.text('.library-mode [aria-pressed=true]')).toBe('Source')
    await app.click('.library-mode button:first-child')
    await app.waitFor(
      'document.querySelector(".library-detail [data-streamdown=strong]")?.textContent==="generated"',
      'return to the formatted document',
    )
    await app.screenshot(w.dir + '/library-portal.png')
    await app.click('.library-detail .library-actions button:has(+ .library-chat)')
    await app.waitFor(
      '!!document.querySelector("[role=dialog] .workspace-preview")',
      'local Open file retains the workspace editor',
    )
    await app.press('Escape')
    await app.waitFor(
      '!document.querySelector("[role=dialog]") && document.activeElement?.textContent==="Open file"',
      'leaving the editor returns focus to the same Library document',
    )
  })
  const next = await w.launch()
  await guard(w, next, 'library-reopen-portal', async () => {
    await library(next)
    await next.eval('document.querySelectorAll(".portal-page-tabs [role=tab]")[3].click()')
    await next.waitFor(
      'location.hash.includes("tab=link") && !!document.querySelector(\'.library-table button[title="notes"]\')',
      'persisted link',
    )
    await next.click('.library-table td:last-child button')
    await next.waitFor('document.body.innerText.includes("Prepare my brief")', 'original chat')
    expect(await next.eval<string>('location.hash')).toBe(route)
    await next.click('button[aria-label="Chat items"]')
    await next.waitFor(
      '!!document.querySelector(\'.chat-items button[title="Daily briefing"]\')',
      'agent schedules',
    )
    await next.click('.chat-items button[title="Daily briefing"]')
    await next.waitFor(
      'document.querySelector(".routines-card[tabindex] h2")?.textContent === "Daily briefing"',
      'the selected schedule',
    )
  })
}, 120_000)

const generated = (version: number) =>
  [
    'Here is the updated page.',
    '```html',
    '<!doctype html><html><head><title>Story board</title></head>',
    '<body><p>Edition ' + version + '</p>',
    '<script>',
    'let access = false',
    'try { access = !!parent.document } catch {}',
    'parent.postMessage({edition:' +
      version +
      ', access, api: typeof window.hermesDesktop, origin: self.origin}, "*")',
    '</script>',
    '</body></html>',
    '```',
  ].join('\n')

test(`portal: artifact card opens the chosen version in an isolated interactive frame`, async () => {
  const w = await World.create([{ text: generated(1) }, { text: generated(2) }], { aux: 'Story' })
  world = w
  const app = await w.launch({
    entry: join(import.meta.dir, 'fixture', 'artifact-browser.mjs'),
  })
  let route = ''
  await guard(w, app, 'artifact-card-portal', async () => {
    await app.eval(
      'window.addEventListener("message",event=>{if (event.data?.edition) window.testFrame=event.data})',
    )
    await sendPrompt(app, 'Draft a page')
    await app.waitFor('!!document.querySelector(".artifact-card:enabled")', 'settled card')
    route = await app.eval<string>('location.hash')
    await sendPrompt(app, 'Revise that page')
    await app.waitFor(
      'document.querySelectorAll(".artifact-card:enabled").length===2 && document.querySelector(".artifact-card")?.innerText.includes("2 versions")',
      'second version',
    )
    expect(await app.eval('!!document.querySelector(".document-preview")')).toBe(false)
    await app.click('.artifact-card')
    const probe = await app.waitFor('window.testFrame', 'interactive preview')
    expect(probe).toEqual({ edition: 1, access: false, api: 'undefined', origin: 'null' })
    await app.click('.document-versions button[aria-label="Newer version"]')
    await app.waitFor('window.testFrame?.edition===2', 'latest frame')
    await app.click('.document-toolbar > button:first-child')
    await app.waitFor(
      'document.querySelector(".document-preview pre")?.textContent.includes("Edition 2")',
      'source view',
    )
    await app.click('.document-versions button[aria-label="Older version"]')
    await app.waitFor(
      'document.querySelector(".document-preview pre")?.textContent.includes("Edition 1")',
      'previous source',
    )
    await app.click('.document-toolbar [aria-label="Download"]')
    const exported = join(w.home, 'Story-board.html')
    await until(async () => existsSync(exported) || null, 10000, 'native HTML export')
    expect(readFileSync(exported, 'utf8')).toContain('<p>Edition 1</p>')
    await app.click('.document-toolbar [aria-label="Open in browser"]')
    const preview = join(w.home, 'browser-preview.html')
    await until(async () => existsSync(preview) || null, 10000, 'sandboxed browser preview')
    const wrapper = readFileSync(preview, 'utf8')
    expect(wrapper).toContain('<iframe sandbox="allow-scripts"')
    expect(wrapper).toContain('&lt;p&gt;Edition 1&lt;/p&gt;')
    expect(wrapper).not.toContain('<script>')
    await app.screenshot(w.dir + '/artifact-card-portal.png')
  })
  const next = await w.launch()
  await guard(w, next, 'artifact-card-reopen-portal', async () => {
    await next.eval('location.hash=' + JSON.stringify(route))
    await next.waitFor(
      'document.querySelector(".artifact-card")?.innerText.includes("2 versions")',
      'restored version history',
    )
    await next.click('.artifact-card')
    await next.waitFor(
      'document.querySelector(".document-preview iframe")?.srcdoc.includes("Edition 1")',
      'restored first version',
    )
    await next.click('.document-preview header button:first-of-type')
    await next.waitFor(
      'document.querySelectorAll(".chat-items [data-kind=artifacts] > button").length === 1 && document.querySelector(".chat-items [data-kind=artifacts] small")?.textContent.includes("v2")',
      'one grouped document',
    )
    await next.click('.chat-items [data-kind=artifacts] > button')
    await next.waitFor(
      'document.querySelector(".document-preview iframe")?.srcdoc.includes("Edition 2")',
      'chat items opens the latest version',
    )
  })
}, 120_000)

const importedLibrary = async () => {
  const w = await World.create(dir => {
    const folder = join(dir, 'home', 'profiles', 'work', 'cache', 'generated')
    return [
      {
        text: ['Work output.', 'MEDIA:' + join(folder, 'brief.md'), 'MEDIA:' + join(folder, 'logo.svg')].join(
          '\n',
        ),
      },
    ]
  })
  world = w
  w.seed('Summarize my research')
  const env = { HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home }
  const created = spawnSync(HERMES, ['profile', 'create', 'work'], {
    env: { ...process.env, ...env },
    cwd: w.dir,
    timeout: 60_000,
  })
  expect(created.status).toBe(0)
  const peer = join(w.home, 'profiles', 'work')
  const outputs = join(peer, 'cache', 'generated')
  mkdirSync(outputs, { recursive: true })
  writeFileSync(join(outputs, 'brief.md'), 'A **private brief**.')
  writeFileSync(
    join(outputs, 'logo.svg'),
    '<svg xmlns="http://www.w3.org/2000/svg" width="53" height="22"><circle r="6"/></svg>',
  )
  for (const name of ['config.yaml', '.env']) copyFileSync(join(w.home, name), join(peer, name))
  // Normal siblings join the gateway at boot. A standalone profile can
  // stay offline until a client explicitly opens its chat.
  appendFileSync(join(peer, 'config.yaml'), '\ngateway:\n  standalone: true\n')
  renameSync(join(w.home, 'state.db'), join(peer, 'state.db'))
  return { w, peer, env }
}

test('portal: an in-progress passive download stops when its original agent disappears', async () => {
  const { w, peer, env } = await importedLibrary()
  const app = await w.launch({ env, entry: join(import.meta.dir, 'fixture', 'session-picker.mjs') })
  await guard(w, app, 'retired-library', async () => {
    const target = join(w.userData, 'brief.md')
    const held = () =>
      readdirSync(w.userData).some(file => file.startsWith('.hermes-') && file.endsWith('.tmp'))
    writeFileSync(target, 'keep me')
    await library(app)
    await app.click('.library-table button[title="brief.md"]')
    await app.waitFor(
      'document.querySelector(".library-detail [data-streamdown=strong]")?.textContent === "private brief"',
      'the work preview',
    )
    await app.eval(`(() => {
      const send=WebSocket.prototype.send
      WebSocket.prototype.send=function(raw){
        const frame=JSON.parse(raw)
        if(frame.method==='sessions.download_artifact'){
          window.reader=frame.params.delivery.profile
          return
        }
        return send.call(this,raw)
      }
    })()`)
    await app.click('.library-actions button:has(.codicon-desktop-download)')
    await app.waitFor('window.reader === "work"', 'download pending from the serving gateway')
    expect(held()).toBe(true)
    const retired = join(w.dir, 'retired')
    expect(existsSync(join(peer, 'rpc', 'endpoint.json'))).toBe(false)
    renameSync(peer, retired)
    await app.eval('location.hash = "#/profiles"')
    await app.waitFor(
      "document.querySelectorAll('.agent-directory-card').length===1",
      'work removed from the roster',
    )
    await until(() => !held() || null, 5000, 'retirement cancels the partial download')
    expect(readFileSync(target, 'utf8')).toBe('keep me')
    expect(existsSync(join(retired, 'rpc', 'endpoint.json'))).toBe(false)
  })
}, 120_000)

test('portal: artifact library previews an imported profile without starting its gateway', async () => {
  const { w, peer, env } = await importedLibrary()
  const before = readFileSync(join(peer, 'state.db'))
  const app = await w.launch({ env })
  try {
    await guard(w, app, 'dormant-library', async () => {
      await library(app)
      await app.waitFor(
        'document.querySelector(".library-tile img")?.naturalWidth === 53',
        'work image from the primary reader',
      )
      await app.click('.library-table button[title="brief.md"]')
      await app.waitFor(
        'document.querySelector(".library-detail [data-streamdown=strong]")?.textContent === "private brief"',
        'work preview',
      )
      expect(existsSync(join(peer, 'rpc', 'endpoint.json'))).toBe(false)
      expect(readFileSync(join(peer, 'state.db')).equals(before)).toBe(true)
      await app.click('.library-detail button[aria-label="Open chat"]')
      await app.waitFor(
        "location.hash.includes('profile=work') && document.querySelector('.thread-scroll')?.innerText.includes('Work output.')",
        'only opening the chat routes to the work agent',
      )
      expect(existsSync(join(peer, 'rpc', 'endpoint.json'))).toBe(true)
    })
  } finally {
    if (existsSync(join(peer, 'rpc', 'endpoint.json')))
      spawnSync(HERMES, ['--profile', 'work', 'gateway', 'stop'], {
        env: { ...process.env, ...env },
        cwd: w.dir,
        timeout: 30_000,
      })
  }
}, 120_000)

test('portal: artifact library pages and zooms without losing the active collection', async () => {
  const w = await World.create(
    dir => {
      const files = Array.from({ length: 26 }, (_, i) => {
        const file = join(dir, 'drawing-' + i + '.svg')
        writeFileSync(
          file,
          i === 23
            ? '<malformed>'
            : '<svg xmlns="http://www.w3.org/2000/svg" width="30" height="30"><text x="1" y="16">' +
                i +
                '</text></svg>',
        )
        return 'MEDIA:' + file
      })
      return [{ text: ['All drawings ready.', ...files, 'MEDIA:' + join(dir, 'brief.md')].join('\n') }]
    },
    { aux: 'Drawings' },
  )
  world = w
  const app = await w.launch()
  await guard(w, app, 'artifact-paging', async () => {
    await sendPrompt(app, 'Draw a numbered set')
    await app.waitFor(
      'document.body.innerText.includes("All drawings ready.") && !document.querySelector(\'[aria-label="Stop"]\')',
      'saved drawings',
    )
    await library(app)
    const selected = '.portal-page-tabs [role=tab][aria-selected=true]'
    await app.eval(`document.querySelector('${selected}').focus()`)
    const move = async (key: string, label: string) => {
      await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', key, code: key })
      await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', key, code: key })
      await app.waitFor(
        `document.activeElement.matches('${selected}[aria-label="${label}"]')`,
        'focus on ' + label,
      )
      expect(
        await app.eval(
          'Array.from(document.querySelectorAll(".portal-page-tabs [role=tab]")).filter(tab=>tab.tabIndex===0).length',
        ),
      ).toBe(1)
    }
    await move('ArrowRight', 'Images, 26')
    await move('End', 'Links, 0')
    await move('ArrowRight', 'All, 27')
    await move('ArrowLeft', 'Links, 0')
    await move('Home', 'All, 27')
    await app.eval('document.querySelector(".portal-page-tabs").dir = "rtl"')
    await move('ArrowRight', 'Links, 0')
    await move('ArrowLeft', 'All, 27')
    await app.eval('document.querySelector(".portal-page-tabs").removeAttribute("dir")')
    await app.eval('document.querySelector(".library-search input").focus()')
    await app.type('brief.md')
    await app.waitFor('!document.querySelector(".library-tile")', 'all tab filtered')
    await app.click('.portal-page-tabs [aria-label="Images, 26"]')
    await app.waitFor(
      'document.querySelectorAll(".library-tile").length===24',
      '24 drawings on the first page',
    )
    await app.click('.library-page button[aria-label="Page 2"]')
    await app.waitFor('document.querySelectorAll(".library-tile").length===2', 'last page')
    await app.eval('document.querySelector(".library-tile").focus()')
    await app.click('.library-tile')
    await app.waitFor('!!document.querySelector(".library-preview")', 'preview opened')
    await app.waitFor(
      'document.querySelector(".library-tools")?.innerText.includes("25 of 26")',
      'global image index',
    )
    const arrow = { key: 'ArrowRight', code: 'ArrowRight', windowsVirtualKeyCode: 39 }
    await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...arrow })
    await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...arrow })
    await app.waitFor(
      'document.querySelector(".library-tools")?.innerText.includes("26 of 26")',
      'next image',
    )
    await app.waitFor(
      'document.querySelector(".library-strip [aria-current]")?.getAttribute("aria-label")==="drawing-25.svg" && document.querySelector(".library-meta dl > div:last-child dd")?.textContent.endsWith("drawing-25.svg")',
      'current image, metadata and thumbnail agree',
    )
    await app.screenshot(w.dir + '/library-image-portal.png')
    await app.click('button[aria-label="Open full size"]')
    await app.waitFor('!!document.querySelector("[role=dialog] .library-image-view img")', 'enlarged drawing')
    await app.press('Escape')
    await app.waitFor(
      '!document.querySelector("[role=dialog]") && document.activeElement?.getAttribute("aria-label")==="Open full size"',
      'focus restored to drawing',
    )
    await app.click('.library-strip [aria-label="drawing-23.svg"]')
    await app.waitFor(
      `document.querySelector(".library-image-view")?.innerText.includes("Image unavailable") && !document.querySelector('[aria-label="Open full size"]')`,
      'a failed drawing cannot open full size',
    )
    await app.click('.library-strip [aria-label="drawing-25.svg"]')
    await app.waitFor(
      `document.querySelector('[aria-label="Open full size"] img')?.naturalWidth === 30`,
      'moving to a working image enables enlargement again',
    )
    await app.press('Escape')
    await app.waitFor(
      '!document.querySelector(".library-preview") && document.querySelectorAll(".library-tile").length===2',
      'last page restored',
    )
    await app.waitFor(
      'document.activeElement?.matches(".library-tile")',
      'focus restored to the selected tile',
    )
    await app.click('.portal-page-tabs [aria-label="All, 27"]')
    await app.waitFor(
      'document.querySelector(".library-search input")?.value==="brief.md" && !document.querySelector(".library-tile")',
      'all tab search restored',
    )
    await app.click('.portal-page-tabs [aria-label="Images, 26"]')
    await app.waitFor(
      'document.querySelectorAll(".library-tile").length===2',
      'image page restored across tabs',
    )
  })
}, 120_000)

test('portal: inline widget requires confirmation, updates after the turn and discloses its source on restart', async () => {
  const file = 'weekly chart.html'
  const html = [
    '<section style="height:186px">This week</section>',
    '<script>',
    'addEventListener("DOMContentLoaded", async () => {',
    '  let access=false; try { access=!!parent.document } catch {}',
    '  const rejected = await window.hermes.send("a".repeat(501))',
    '  parent.postMessage({probe: {access, origin:self.origin, rejected,',
    '    themed:!!getComputedStyle(document.body).getPropertyValue("--foreground")}}, "*")',
    '  const ack = await window.hermes.send("Plot next week")',
    '  parent.postMessage({widgetReceipt:ack}, "*")',
    '})',
    '</script>',
  ].join('\n')
  const w = await World.create(
    dir => {
      const target = join(dir, 'home', 'artifacts', file)
      return [
        { text: 'The chart is ready.\n::preview{file="' + target + '" height=400}' },
        { text: 'I updated the plot.' },
      ]
    },
    { aux: 'Dashboard' },
  )
  world = w
  mkdirSync(join(w.home, 'artifacts'), { recursive: true })
  const target = join(w.home, 'artifacts', file)
  writeFileSync(target, html)
  let route = ''
  const app = await w.launch()
  await guard(w, app, 'inline-widget', async () => {
    await app.eval(
      'window.addEventListener("message",({data})=>{if(data?.probe) window.probe=data.probe; if(data?.widgetReceipt) window.receipt=data.widgetReceipt})',
    )
    await sendPrompt(app, 'Show a chart')
    const probe = await app.waitFor('window.probe', 'an isolated, themed interactive widget')
    expect(probe).toEqual({
      access: false,
      origin: 'null',
      themed: true,
      rejected: { ok: false, error: 'too_long', maxLength: 500 },
    })
    await app.waitFor(
      'document.querySelector(".widget iframe")?.offsetHeight===186 && document.querySelector(".widget-confirm")?.textContent.includes("Plot next week")',
      'a measured frame awaiting approval',
    )
    expect(
      await app.eval(
        '!!document.querySelector(".widget-receipt") || document.body.innerText.includes("I updated the plot.")',
      ),
    ).toBe(false)
    await app.screenshot(w.dir + '/inline-widget.png')
    route = await app.eval<string>('location.hash')
    writeFileSync(target, '<section style="height:222px">Next week</section>')
    await app.click('.widget-confirm button:last-child')
    await app.waitFor(
      'window.receipt?.ok && document.body.innerText.includes("I updated the plot.")',
      'widget receipt and answer',
    )
    await app.waitFor(
      'document.querySelector(".widget iframe")?.offsetHeight===222 && !document.querySelector(".widget-confirm")',
      'the refreshed widget',
    )
    await app.waitFor(
      'document.querySelector(".widget-receipt summary")?.textContent.includes("weekly chart.html")',
      'collapsed source',
    )
    expect(await app.eval('document.body.innerText.includes("Plot next week")')).toBe(false)
  })
  const next = await w.launch()
  await guard(w, next, 'inline-widget-resumed', async () => {
    await next.eval('location.hash=' + JSON.stringify(route))
    await next.waitFor(
      'document.querySelector(".widget-receipt summary")?.textContent.includes("weekly chart.html")',
      'the durable widget request',
    )
    await next.click('.widget-receipt summary')
    expect(await next.text('.widget-receipt p')).toBe('Plot next week')
    expect(await next.text('.widget-receipt small')).toBe(target)
  })
}, 120_000)

const fence = (type: string, body: string) => ['```' + type, body, '```'].join('\n')

test('portal: rich fences show a sanitized SVG, a Mermaid equation and a browsable listing gallery', async () => {
  const svg =
    '<svg width="96" height="64" xmlns="http://www.w3.org/2000/svg"><title>Blue sun</title><circle r="24" cx="48" cy="32" fill="#38f"/><script>parent.postMessage("bad-svg", "*")</script></svg>'
  const asked: string[] = []
  const server = Bun.serve({
    hostname: '127.0.0.1',
    port: 0,
    fetch: request => {
      asked.push(new URL(request.url).pathname)
      return new Response(svg, { headers: { 'content-type': 'image/svg+xml' } })
    },
  })
  const origin = 'http://127.0.0.1:' + server.port
  // Inline, a drawing's <style> would restyle the app and a linked <image> would fetch at once: both go.
  const hostile = svg.replace(
    '</svg>',
    `<style>body{display:none}</style><image href="${origin}/tracker" width="4" height="4"/></svg>`,
  )
  try {
    const listing = {
      address: '7 Brook Lane',
      price: '$1800/mo',
      beds: 3,
      baths: 2.5,
      note: 'Near transit',
      facts: ['Yard'],
      catches: 'No pets',
      images: [1, 2, 3, 4].map(index => origin + '/photo-' + index),
      links: ['javascript:alert(1)', origin + '/details'],
    }
    const text = [
      fence('svg', hostile),
      fence('mermaid', 'flowchart LR\n  A["$$x^2$$"] --> B[Done]'),
      fence('listing', JSON.stringify(listing)),
      fence('listing', 'bad JSON'),
      '> [!TIP]\n> Read the **terms** first.',
      '3. Three\n2. Two\n1. One',
    ].join('\n\n')
    const w = await World.create([{ text }], { aux: 'Listing gallery' })
    world = w
    const app = await w.launch({ entry: join(import.meta.dir, 'fixture', 'artifact-browser.mjs') })
    await guard(w, app, 'rich-fences', async () => {
      await app.eval('window.addEventListener("message",e=>{if(e.data==="bad-svg")window.svgEscaped=true})')
      await sendPrompt(app, 'Show a diagram and listing')
      await app.waitFor(
        'document.querySelector(".listing-card")?.innerText.includes("3 bd · 2.5 ba · Yard") && document.querySelectorAll(".listing-photos img").length===3',
        'listing facts and photo mosaic',
      )
      await app.eval('document.querySelector(".chat-illustration")?.scrollIntoView()')
      // The svg fence is drawn inline with its script stripped (main's DOMPurify svg profile); the
      // Mermaid chart is an image document.
      await app.waitFor(
        'document.querySelector(\'[data-slot="svg-fence"] svg circle[fill="#38f"]\') && document.querySelector(".chat-illustration img")?.naturalWidth>10',
        'sanitized inline svg and Mermaid chart',
      )
      expect(
        await app.eval(
          'document.querySelectorAll(\'[data-slot="svg-fence"] :is(script, style), [data-slot="svg-fence"] [href]\').length',
        ),
      ).toBe(0)
      expect(await app.eval('getComputedStyle(document.body).display')).not.toBe('none')
      expect(asked).not.toContain('/tracker')
      expect(await app.eval('document.querySelector(\'[data-slot="svg-fence"] title\')?.textContent')).toBe(
        'Blue sun',
      )
      expect(
        await app.eval(
          'decodeURIComponent(document.querySelector(".chat-illustration img").src).includes("<math")',
        ),
      ).toBe(true)
      expect(await app.eval('!!window.svgEscaped')).toBe(false)
      expect(await app.eval('document.querySelectorAll(".listing-card a").length')).toBe(1)
      expect(await app.text('[data-slot="code-card"]')).toContain('bad JSON')
      expect(await app.text('[data-alert="Tip"] [data-streamdown="strong"]')).toBe('terms')
      expect(
        await app.eval('[...document.querySelectorAll(".response-text ol li")].map(li=>li.value)'),
      ).toEqual([3, 2, 1])
      await app.click('.chat-illustration')
      await app.waitFor('document.querySelector(".library-preview img")?.naturalWidth>10', 'image overlay')
      await app.click('.library-preview [aria-label="Zoom in"]')
      expect(await app.text('.library-preview [aria-label="Fit"]')).toBe('125%')
      await app.press('Escape')
      await app.waitFor('!document.querySelector(".library-preview")', 'closed image')
      await app.eval('document.querySelector(".listing-card").scrollIntoView()')
      await app.waitFor('document.querySelector(".listing-photos img")?.naturalWidth===96', 'loaded photo')
      await app.screenshot(w.dir + '/rich-fences.png')
      await app.click('.listing-photos button:last-child')
      await app.waitFor(
        'document.querySelector(".library-preview img")?.src.endsWith("photo-3")',
        'third photo',
      )
      const arrow = { key: 'ArrowRight', code: 'ArrowRight', windowsVirtualKeyCode: 39 }
      await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...arrow })
      await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...arrow })
      await app.waitFor(
        'document.querySelector(".library-preview img")?.src.endsWith("photo-4")',
        'remaining photo',
      )
      const destination = join(w.home, 'photo-4.svg')
      expect(existsSync(destination)).toBe(false)
      await app.waitFor(
        `document.querySelector('.library-preview [aria-label="Download"]')?.disabled===false && !!document.querySelector('.library-preview [aria-label="Open in browser"]')`,
        'loaded photo offers both actions',
      )
      await app.click('.library-preview [aria-label="Download"]')
      await until(
        async () => (existsSync(destination) && readFileSync(destination, 'utf8') === svg) || null,
        10_000,
        'save the selected photo with its MIME extension',
      )
      expect(await app.eval('!!window.svgEscaped')).toBe(false)
    })
  } finally {
    await server.stop(true)
  }
}, 120_000)

test('portal: save original attachment bytes after the source changes and a local delivery larger than a preview', async () => {
  const name = 'result.bin'
  const w = await World.create(dir => [{ text: 'Result ready.\nMEDIA:' + join(dir, name) }])
  world = w
  const original = Buffer.alloc(16 * 1024 * 1024 + 17, 95)
  writeFileSync(join(w.dir, name), original)
  const source = join(w.dir, 'notes.txt')
  writeFileSync(source, 'staged')
  const app = await w.launch({ entry: join(import.meta.dir, 'fixture', 'session-picker.mjs') })
  await guard(w, app, 'staged-export', async () => {
    await app.waitFor("!!document.querySelector('[data-composer-input]')", 'active chat')
    await dropFile(app, source)
    writeFileSync(source, 'replaced')
    await sendPrompt(app, 'Send the result')
    const download = '.inline-delivery button:has(.codicon-desktop-download)'
    await app.waitFor(`!!document.querySelector('${download}')`, 'download action')
    await app.click(download)
    const target = join(w.userData, name)
    await until(async () => existsSync(target) || null, 10000, 'local export')
    expect(readFileSync(target).equals(original)).toBe(true)
    await app.click('button.prompt-attachment')
    await app.click('.library-actions button:has(.codicon-desktop-download)')
    const staged = join(w.userData, 'notes.txt')
    await until(async () => existsSync(staged) || null, 10000, 'attachment export')
    expect(readFileSync(staged, 'utf8')).toBe('staged')
  })
})

test('portal: draft attachment preview reads only staged bytes and discards a closed preview', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch({ entry: join(import.meta.dir, 'fixture', 'session-picker.mjs') })
  await guard(w, app, 'draft-preview', async () => {
    const tile = 'button.composer-attachment-tile'
    const preview = '.composer-attachment-preview'
    const text = join(w.dir, 'notes.txt')
    const photo = join(w.dir, 'tile.png')
    writeFileSync(text, 'staged notes')
    const bytes = readFileSync(join(import.meta.dir, '../../../../../tests/differential/fixtures/red.png'))
    writeFileSync(photo, bytes)
    await app.waitFor("!!document.querySelector('[data-composer-input]')", 'active chat')
    await app.eval(`(() => {
      const send = WebSocket.prototype.send
      window.previews = []
      WebSocket.prototype.send = function(raw) {
        const frame = JSON.parse(raw)
        if (frame.method === 'attachments.preview') {
          window.previews.push(frame.params)
          if (window.hold) {
            window.hold = false
            window.resumePreview = () => send.call(this, raw)
            this.addEventListener('message', event => {
              if (JSON.parse(event.data).id === frame.id) window.replied = true
            })
            return
          }
        }
        return send.call(this, raw)
      }
    })()`)
    await dropFile(app, text)
    writeFileSync(text, 'device replacement')
    expect(await app.eval<number>('window.previews.length')).toBe(0)
    await app.click(tile)
    const notes = `document.querySelector('${preview} pre')?.textContent === 'staged notes'`
    await app.waitFor(notes, 'staged notes', 4000)
    await app.click(preview + ' button:has(.codicon-desktop-download)')
    const saved = join(w.userData, 'notes.txt')
    await until(async () => existsSync(saved) || null, 10000, 'draft attachment export')
    expect(readFileSync(saved, 'utf8')).toBe('staged notes')
    await app.press('Escape')
    const closed = `!document.querySelector('${preview}')`
    await app.waitFor(closed, 'closed preview')
    await app.eval('window.hold=true')
    await app.click(tile)
    await app.waitFor('!!window.resumePreview', 'held second read')
    await app.press('Escape')
    await app.waitFor(closed, 'cancelled second read')
    await app.click('.composer-attachment-remove')
    await dropFile(app, photo)
    writeFileSync(photo, 'replaced')
    await app.waitFor(`document.querySelector('${tile} img')?.naturalWidth > 0`, 'staged thumbnail')
    expect(await app.eval<boolean>('window.previews.slice(2).every(p => p.thumbnail === true)')).toBe(true)
    await app.click(tile)
    const image = `document.querySelector('${preview} img')?.src === 'data:image/png;base64,${bytes.toString('base64')}'`
    await app.waitFor(image, 'full staged image')
    await app.eval('window.resumePreview()')
    await app.waitFor('window.replied === true', 'cancelled reply')
    await app.screenshot(join(w.dir, 'draft-image.png'))
    expect(await app.eval<boolean>(image)).toBe(true)
    await app.press('Escape')
    await app.waitFor(closed, 'closed image')
    const id = await app.eval<string>('window.previews.at(-1).attachment.id')
    renameSync(join(w.home, 'attachments', id, 'tile.png'), join(w.dir, 'moved.png'))
    await app.click(tile)
    await app.waitFor(`!!document.querySelector('${preview} [role=alert]')`, 'missing staged file')
    expect(await app.eval<boolean>(image)).toBe(false)
    await app.press('Escape')
    await app.waitFor(closed, 'closed missing attachment')
    expect(await app.eval<boolean>(`!!document.querySelector('${tile} img')`)).toBe(false)
    expect(w.requests().length).toBe(0)
  })
})

test('portal: transcript image zoom survives a redraw and Escape returns to the chosen duplicate', async () => {
  const chart = fence('mermaid', 'flowchart LR\n  A[Sketch] --> B[Build]')
  const w = await World.create([{ text: chart + '\n\n' + chart }], { aux: 'Sketches' })
  world = w
  const app = await w.launch()
  await guard(w, app, 'redrawn-image', async () => {
    await sendPrompt(app, 'Draw the same chart twice')
    const image = 'document.querySelectorAll(".chat-illustration img")[1]'
    await app.waitFor(image + '?.naturalWidth>10', 'second copy of the diagram')
    await app.eval('window.savedDrawing=' + image + ';window.savedDrawing.closest("button").focus()')
    await app.press('Enter')
    const overlay = 'document.querySelector(".library-preview img")'
    await app.waitFor(overlay + '?.naturalWidth>10', 'a single enlarged diagram')
    expect(await app.eval('document.querySelectorAll(".library-preview").length')).toBe(1)
    await app.click('.library-preview [aria-label="Zoom in"]')
    const fit = '.library-preview [aria-label="Fit"]'
    expect(await app.text(fit)).toBe('125%')
    await app.eval('document.documentElement.style.setProperty("--dt-primary","rgb(30 130 200)")')
    await app.waitFor(
      '!window.savedDrawing.isConnected && ' + image + '?.naturalWidth>10',
      'replacement thumbnail',
    )
    expect(await app.eval('document.querySelectorAll(".library-preview").length')).toBe(1)
    expect(await app.text(fit)).toBe('125%')
    await app.screenshot(w.dir + '/image-redraw-portal.png')
    await app.press('Escape')
    await app.waitFor(
      '!document.querySelector(".library-preview") && document.activeElement===' +
        image +
        '.closest("button")',
      'focus on the chosen copy',
    )
    await app.eval('document.documentElement.style.removeProperty("--dt-primary")')
    await app.waitFor(image + '?.src===window.savedDrawing.src', 'initial palette')
    expect(await app.eval('!!document.querySelector(".library-preview")')).toBe(false)
  })
}, 120_000)

test('portal: image gestures zoom at the pointer, pan, reset and step once per swipe', async () => {
  const svg =
    '<svg width="160" height="90" xmlns="http://www.w3.org/2000/svg"><circle fill="#57e" cx="80" cy="45" r="35"/></svg>'
  const server = Bun.serve({
    hostname: '127.0.0.1',
    port: 0,
    fetch: () => new Response(svg, { headers: { 'content-type': 'image/svg+xml' } }),
  })
  try {
    const images = [1, 2, 3].map(n => 'http://127.0.0.1:' + server.port + '/image-' + n)
    const w = await World.create(
      [{ text: fence('listing', JSON.stringify({ address: 'Sunnyside', images })) }],
      { aux: 'Photos' },
    )
    world = w
    const app = await w.launch()
    await guard(w, app, 'photo-gestures', async () => {
      await sendPrompt(app, 'Show me a few photos')
      await app.waitFor('document.querySelector(".listing-photos img")?.naturalWidth===160', 'thumbnail')
      await app.click('.listing-photos button')
      const picture = 'document.querySelector(".library-preview img")'
      const fit = '.library-preview [aria-label="Fit"]'
      const scale = (value: number) =>
        app.waitFor(
          'document.querySelector(\'.library-preview [aria-label="Fit"]\')?.textContent==="' + value + '%"',
          'scale ' + value,
        )
      await app.waitFor(
        picture +
          '?.naturalWidth===160 && document.querySelector("[role=dialog]").getAnimations().length===0',
        'first photo',
      )
      const rect = () =>
        app.eval<{ x: number; y: number; width: number }>(picture + '.getBoundingClientRect().toJSON()')
      const first = await rect()
      const x = first.x + first.width / 4
      const y = first.y + 80
      const wheel = (deltaX: number, deltaY: number, ctrlKey = false) =>
        app.eval<boolean>(
          '!' +
            picture +
            '.dispatchEvent(new WheelEvent("wheel",' +
            JSON.stringify({
              deltaX,
              deltaY,
              ctrlKey,
              clientX: x,
              clientY: y,
              bubbles: true,
              cancelable: true,
            }) +
            '))',
        )
      expect(await wheel(0, -100)).toBe(true)
      await scale(110)
      const zoom = await rect()
      expect(Math.abs(zoom.x + zoom.width / 4 - x)).toBeLessThan(2)
      const mouse = (type: string, dx: number) =>
        app.page.call('Input.dispatchMouseEvent', {
          type,
          x: x + dx,
          y,
          button: 'left',
          buttons: type === 'mouseReleased' ? 0 : 1,
          clickCount: 1,
        })
      await mouse('mousePressed', 0)
      await mouse('mouseMoved', 48)
      await mouse('mouseReleased', 48)
      await app.waitFor(picture + '?.getBoundingClientRect().x > ' + (zoom.x + 42), 'drag without closing')
      await wheel(0, 0, true)
      await scale(100)
      expect(Math.abs((await rect()).x - first.x)).toBeLessThan(1)
      await app.click('.library-preview [aria-label="Zoom out"]')
      expect(await app.text(fit)).toBe('80%')
      await app.click(fit)
      const finger = (event: string, id: number, dx: number) =>
        app.eval(
          picture +
            '.dispatchEvent(new PointerEvent(' +
            JSON.stringify(event) +
            ',' +
            JSON.stringify({
              pointerId: id,
              pointerType: 'touch',
              clientX: x + dx,
              clientY: y,
              bubbles: true,
            }) +
            '))',
        )
      await finger('pointerdown', 7, 0)
      await finger('pointerdown', 8, 40)
      await finger('pointermove', 8, 80)
      await scale(200)
      await finger('pointercancel', 8, 80)
      await finger('pointerup', 7, 0)
      await mouse('mousePressed', 0)
      await mouse('mouseMoved', 30)
      await mouse('mouseReleased', 30)
      await scale(200)
      await wheel(125, 2)
      await wheel(125, 2)
      await app.waitFor(picture + '?.src.endsWith("image-2")', 'one image per swipe')
      await scale(100)
      await app.screenshot(join(w.dir, 'swiped-image-portal.png'))
      expect(await app.eval(picture + '?.src.endsWith("image-2")')).toBe(true)
      await app.click('.library-preview img')
      await app.waitFor('!document.querySelector(".library-preview")', 'click to close')
    })
  } finally {
    await server.stop(true)
  }
}, 120_000)
