/**
 * The menus a user reaches from the chat screen, in the real app against the real backend, in Portal.
 * rename a chat from its row's menu (the list shows the name the server stored), and pick
 * a reasoning effort from the composer's pill (saved to the agent's config.yaml, shown on the pill).
 */

import { Database } from 'bun:sqlite'
import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { once } from 'node:events'
import { copyFileSync, mkdirSync, readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

import { pressKeys } from '../../../tests/e2e/harness'
import { guard, sendPrompt } from './conversation.e2e.test'
import { HERMES, until, World, type AppWindow } from './world'
import { candidateKeys } from './fixture/candidates'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`

/** Radix opens a menu from the keyboard (or a pointer press), not from a synthetic click. */
const openMenu = async (window: AppWindow, trigger: string, what: string): Promise<void> => {
  await window.waitFor(`!!(${trigger})`, what)
  await window.eval(`(${trigger}).focus()`)
  await window.press('Enter')
  await window.waitFor(`!!document.querySelector('[role="menu"]')`, `the menu of ${what}`)
}

const pick = async (window: AppWindow, role: string, text: string): Promise<void> => {
  const item = `[...document.querySelectorAll('[role="${role}"]')].find(e => e.innerText.trim() === ${JSON.stringify(text)})`
  await window.waitFor(`!!(${item})`, `the item ${text}`)
  await window.eval(`(${item}).click()`)
}

const projectHeading = (name: string) =>
  `document.querySelector('.portal-project[aria-label="${name}"] .portal-project-heading button:first-child')`
const dragProject = (name: string, event: string) =>
  `${projectHeading(name)}.dispatchEvent(new DragEvent('${event}',{bubbles:true,cancelable:true,dataTransfer:window.transfer}))`

test('portal: identify a messaging chat by keyboard and hide only messaging sources', async () => {
  const w = await World.create([{ text: 'The train leaves at noon.' }])
  world = w
  w.seed('Northbound trains')
  const db = new Database(join(w.home, 'state.db'))
  try {
    db.run("UPDATE sessions SET source='telegram'")
    const insert = db.prepare('INSERT INTO sessions(id,title,source,started_at) VALUES (?,?,?,?)')
    const when = Math.floor(Date.now() / 1000) - 300
    insert.run('local-note', 'Local notes', 'local', when)
    insert.run('custom', 'Imported notes', 'plugin:notes', when + 1)
    insert.run('webhook', 'Signal report', 'webhook', when + 2)
  } finally {
    db.close()
  }
  const app = await w.launch()
  const filter = "document.querySelector('button[aria-label=Filters]')"
  const badge = "document.querySelector('[data-messaging-source=telegram]')"
  const row = `${badge}?.closest('.portal-session-item')`
  const count = "document.querySelector('.portal-agent-subtitle')?.innerText"
  await guard(w, app, 'messaging-filter', async () => {
    await app.waitFor(`${count}==='4 chats'`, 'all sources loaded')
    expect(await app.eval("document.querySelectorAll('[data-messaging-source]').length")).toBe(2)
    await app.waitFor(
      `${badge}?.nextElementSibling?.matches('time') && ${row}?.querySelector('.portal-session-open')?.ariaLabel.includes('Telegram')`,
      'messaging source before time and in the chat label',
    )
    await app.eval(`${badge}.focus()`)
    await app.waitFor(
      "document.querySelector('[role=tooltip]')?.textContent==='Telegram'",
      'keyboard source tooltip',
    )
    await app.screenshot(join(w.dir, 'source-tooltip.png'))
    await app.press('Enter')
    await app.waitFor(
      "document.querySelector('.thread-scroll')?.innerText.includes('The train leaves at noon.')",
      'open from the source icon',
    )
    await openMenu(app, filter, 'filters')
    await pick(app, 'menuitemcheckbox', 'Hide messaging chats')
    await app.press('Escape')
    await app.waitFor(
      `${count}==='2 chats' && ${has('Local notes')} && ${has('Imported notes')} && !document.querySelector('[data-messaging-source]') && ${has('Messaging chats hidden')}`,
      'keep local and plugin notes available',
    )
    await app.click('.portal-sidebar-filter-bar button')
    await app.waitFor(`${count}==='4 chats' && !!${badge}`, 'show messaging chats again')
  })
}, 120_000)

test('portal: archived history pages and search stay distinct from active chats and routine runs', async () => {
  const w = await World.create([{ text: 'Current work.' }])
  world = w
  w.seed('Campaign active')
  const db = new Database(join(w.home, 'state.db'))
  try {
    const insert = db.prepare(
      'INSERT INTO sessions(id,title,source,started_at,archived,pinned) VALUES (?,?,?,?,?,?)',
    )
    const when = Math.floor(Date.now() / 1000) - 3600
    for (let i = 0; i < 51; i++) insert.run('saved-' + i, 'Campaign archive ' + i, 'desktop', when + i, 1, 0)
    insert.run('routine', 'Campaign schedule', 'cron', when + 65, 0, 0)
    insert.run('starred', 'Campaign pinned', 'cron', when + 66, 0, 1)
    insert.run('delegate', 'Campaign helper', 'subagent', when + 67, 0, 0)
  } finally {
    db.close()
  }
  const app = await w.launch()
  const filter = "document.querySelector('button[aria-label=Filters]')"
  const rows = "Array.from(document.querySelectorAll('.portal-session-open')).map(row=>row.innerText)"
  const archive = rows + ".filter(title=>title.includes('Campaign archive'))"
  const more = '.portal-agent-group .session-search-more'
  const search = async () => {
    await app.click('[data-open-chat-search]')
    await app.waitFor("document.activeElement?.matches('.portal-chat-search input')", 'chat search')
    await app.type('Campaign')
  }
  await guard(w, app, 'archive-mixed', async () => {
    await app.waitFor(`${has('Campaign active')} && ${has('Campaign pinned')}`, 'normal and pinned chats')
    expect(await app.eval(`${has('Campaign schedule')} || ${has('Campaign archive')}`)).toBe(false)
    await search()
    await app.waitFor(
      `${has('Campaign schedule')} && ${archive}.length>0 && !!document.querySelector('${more}')`,
      'search spans active, archived and routine results',
    )
    await app.click(more)
    await app.waitFor(
      `${archive}.length===51 && !document.querySelector('${more}')`,
      'all archived search hits',
    )
    expect(await app.eval(has('Campaign helper'))).toBe(false)
    await app.click('[data-open-chat-search]')
    await openMenu(app, filter, 'filters')
    await pick(app, 'menuitemcheckbox', 'Archived')
    await app.press('Escape')
    const show = '.portal-session-more'
    const expand = async (steps: number): Promise<void> => {
      const before = await app.eval<number>(`${archive}.length`)
      expect(steps).toBeGreaterThan(0)
      expect(await app.text(show)).toBe('Show more')
      await app.click(show)
      await app.waitFor(`${archive}.length > ${before}`, 'next group of archived chats')
      if (!(await app.eval(`!!document.querySelector('${more}')`))) await expand(steps - 1)
    }
    await app.waitFor(`${archive}.length > 0 && !!document.querySelector('${show}')`, 'folded archive')
    await expand(5)
    await app.waitFor(`${archive}.length===50 && ${rows}.length===50`, 'only archived chats')
    await app.click(more)
    await app.waitFor(`${archive}.length===51 && ${rows}.length===51`, 'the last archived chat')
    await app.click('.portal-session-less')
    await app.waitFor(`${archive}.length < 50 && !!document.querySelector('${show}')`, 'Show less')
    await search()
    await app.waitFor(`!!document.querySelector('${more}')`, 'paged archive search')
    await app.click(more)
    await app.waitFor(
      `!document.querySelector('${more}') && ${archive}.length===51 && ${rows}.length===51`,
      'archive selection also applies to search results',
    )
    await app.screenshot(join(w.dir, 'archive-search.png'))
  })
}, 120_000)

test('portal: active status filters count matching chats and leave an empty view recoverable', async () => {
  const w = await World.create([{ text: 'First reply.' }, { text: 'Second reply.' }])
  world = w
  w.seed('Read report')
  w.seed('Unseen report')
  const app = await w.launch()
  const count = "document.querySelector('.portal-agent-subtitle')?.innerText"
  const current = `[...document.querySelectorAll('.portal-session-item')].find(row=>row.innerText.includes('Unseen report'))`
  const filter = "document.querySelector('button[aria-label=Filters]')"
  await guard(w, app, 'filtered-agent', async () => {
    await app.waitFor(`${count}==='2 chats'`, 'two available chats')
    await openMenu(app, `${current}.querySelector('.portal-row-action')`, 'one chat')
    await pick(app, 'menuitem', 'Mark as unread')
    await app.waitFor(`${current}?.dataset.unread==='true'`, 'one unread chat')
    await openMenu(app, filter, 'filter chats')
    // main's portal filter menu lists the live states in its own group, no submenu.
    await pick(app, 'menuitemcheckbox', 'Unread')
    await app.press('Escape')
    await app.waitFor("!document.querySelector('[role=menu]')", 'filter menu closed')
    await app.waitFor(
      `${count}==='1 chat' && ${current} && !${has('Read report')}`,
      'only the matching chat counts',
    )
    // main offers Mark all read in the Chats header while a chat is unread (portal-sidebar-head.tsx).
    await app.waitFor(
      `!!document.querySelector('[data-slot=portal-sidebar-head-actions] [aria-label="Mark all as read"]')`,
      'Mark all read in the header',
    )
    await app.click('[data-slot=portal-sidebar-head-actions] [aria-label="Mark all as read"]')
    await app.waitFor(
      `${has('No chats match these filters')} && !document.querySelector('.portal-agent-group') && !!document.querySelector('[data-slot=gateway-heading]')`,
      'empty filtered view keeps the machine available',
    )
    await app.screenshot(join(w.dir, 'status-filter-empty.png'))
    await app.click('.portal-sidebar-filter-bar button')
    await app.waitFor(`${count}==='2 chats' && ${has('Read report')}`, 'all chats available again')
    await app.click('[aria-label^="Collapse agents for"]')
    await app.waitFor(has('1 agent'), 'the folded machine counts agents, not chats')
  })
}, 120_000)

test('portal: count collapsed project chats and page an older project independently', async () => {
  const w = await World.create([{ text: 'The archived design.' }])
  world = w
  w.seed('Original prototype')
  const first = await w.launch()
  const heading = projectHeading('Prototype')
  await guard(w, first, 'project-setup', async () => {
    await openMenu(first, `document.querySelector('.portal-agent-menu-trigger')`, 'the agent')
    await pick(first, 'menuitem', 'New project')
    await first.waitFor("document.activeElement?.matches('.project-create input')", 'naming a project')
    await first.type('Prototype')
    await first.press('Enter')
    await first.waitFor(`${heading}?.ariaExpanded==='true'`, 'expanded project')
    await first.click('.portal-project-heading button:first-child')
    await first.waitFor(`${heading}?.ariaExpanded==='false'`, 'collapsed project')
    if (!first.process) throw new Error('Missing Electron process')
    const exited = once(first.process, 'exit')
    first.requestQuit()
    expect((await exited)[0]).toBe(0)
  })
  const db = new Database(join(w.home, 'state.db'))
  try {
    db.run('ATTACH DATABASE ? AS linked', [join(w.home, 'projects.db')])
    db.run('UPDATE sessions SET project_id=(SELECT id FROM linked.projects LIMIT 1)')
    const insert = db.prepare(`INSERT INTO sessions(id, title, source, started_at, project_id)
      VALUES (?, ?, 'desktop', ?, CASE WHEN ? THEN (SELECT id FROM linked.projects LIMIT 1) END)`)
    const now = Math.floor(Date.now() / 1000)
    for (let i = 1; i <= 100; i++) insert.run('chat-' + i, 'Notes ' + String(i), now + i, Number(i <= 50))
  } finally {
    db.close()
  }
  const again = await w.launch()
  const rows = "Array.from(document.querySelectorAll('.portal-project-chats .portal-session-open'))"
  const more = '.portal-project-chats .session-search-more'
  await guard(w, again, 'project-paging', async () => {
    await again.waitFor(
      `${heading}?.ariaExpanded==='false' && ${heading}.querySelector('.portal-project-count')?.textContent==='51'`,
      'all 51 chats counted while collapsed',
    )
    await again.click('.portal-project-heading button:first-child')
    await again.waitFor(
      `${rows}.length===25 && ${rows}[0].innerText.includes('Notes 50') && document.querySelector('${more}')?.innerText==='Load older'`,
      'first project page',
    )
    expect(await again.eval("document.querySelector('.portal-agent-subtitle').innerText")).toBe('50+ chats')
    expect(await again.eval("document.querySelector('.portal-new-session').offsetHeight")).toBe(40)
    await again.screenshot(join(w.dir, 'project-first-page.png'))
    await again.click(more)
    await again.waitFor(`${rows}.length===50 && !document.querySelector('${more}').disabled`, 'next 25 chats')
    await again.click(more)
    await again.waitFor(
      `new Set(${rows}.map(row=>row.innerText)).size===51 && !document.querySelector('${more}')`,
      'last chat without duplicates',
    )
    await again.eval(`${rows}.find(row=>row.innerText.includes('Original prototype')).click()`)
    await again.waitFor(
      "document.querySelector('.thread-scroll')?.innerText.includes('The archived design.')",
      'the oldest chat opens',
    )
    await again.click('[data-open-chat-search]')
    await again.waitFor("document.activeElement?.matches('.portal-chat-search input')", 'chat search')
    await again.type('Original prototype')
    await again.waitFor(
      `${rows}.length===1 && ${rows}[0].innerText.includes('Original prototype')`,
      'search excludes unrelated loaded pages',
    )
  })
}, 120_000)

test('portal: a project with the largest stored history mounts only the chats near the sidebar viewport', async () => {
  // The operator's largest profile holds 1,955 chats. Past 60 rows only the rows near the viewport mount
  // (main's windowed-rows.tsx, 7db187d634); crossing that line keeps the sidebar where it was
  // (1e78fb8e4c) and the end of the list stays still (21d41abf87).
  const w = await World.create([])
  world = w
  w.seed('Seed chat')
  const first = await w.launch()
  const heading = projectHeading('Archive')
  await guard(w, first, 'window-setup', async () => {
    await openMenu(first, `document.querySelector('.portal-agent-menu-trigger')`, 'the agent')
    await pick(first, 'menuitem', 'New project')
    await first.waitFor("document.activeElement?.matches('.project-create input')", 'naming a project')
    await first.type('Archive')
    await first.press('Enter')
    await first.waitFor(`${heading}?.ariaExpanded==='true'`, 'expanded project')
    if (!first.process) throw new Error('Missing Electron process')
    const exited = once(first.process, 'exit')
    first.requestQuit()
    expect((await exited)[0]).toBe(0)
  })
  const db = new Database(join(w.home, 'state.db'))
  try {
    db.run('ATTACH DATABASE ? AS linked', [join(w.home, 'projects.db')])
    const insert = db.prepare(`INSERT INTO sessions(id, title, source, started_at, project_id)
      VALUES (?, ?, 'desktop', ?, (SELECT id FROM linked.projects LIMIT 1))`)
    const now = Math.floor(Date.now() / 1000)
    db.transaction(() => {
      for (let i = 1; i <= 1955; i++) insert.run('chat-' + i, 'Entry ' + String(i), now - i)
    })()
  } finally {
    db.close()
  }
  const app = await w.launch()
  const loaded = 4 * 25
  const mounted = "document.querySelectorAll('.portal-project-chats .portal-session-open').length"
  const scroller = "document.querySelector('[data-slot=sidebar-scroll]')"
  const more = '.portal-project-chats .session-search-more'
  await guard(w, app, 'window-rows', async () => {
    await app.waitFor(`${mounted}===25`, 'first project page')
    expect(await app.eval("!!document.querySelector('[data-slot=windowed-rows]')")).toBe(false)
    await app.eval(`document.querySelector('${more}').click()`)
    await app.waitFor(
      `${mounted}===50 && !document.querySelector('${more}').disabled`,
      'second page, every row',
    )
    // Scroll the sidebar down to the Load older control, then cross the threshold from there: the sidebar
    // stays down where the reader was (the new page lands above the control, which the browser keeps in
    // view), never back at the top.
    await app.eval(`document.querySelector('${more}').scrollIntoView({block:'end'})`)
    const before = await app.eval<number>(`${scroller}.scrollTop`)
    expect(before).toBeGreaterThan(0)
    await app.eval(`document.querySelector('${more}').click()`)
    await app.waitFor("!!document.querySelector('[data-slot=windowed-rows]')", 'windowed past 60 rows')
    expect(await app.eval<number>(`${scroller}.scrollTop`)).toBeGreaterThanOrEqual(before - 1)
    await app.waitFor(`!document.querySelector('${more}').disabled`, 'third page')
    await app.eval(`document.querySelector('${more}').click()`)
    await app.waitFor(
      `document.querySelector('[data-slot=windowed-rows]').querySelectorAll('[data-index]').length < ${loaded}`,
      'only the rows near the viewport mount',
    )
    expect(await app.eval(mounted)).toBeLessThan(60)
    // To the end: the last loaded chat mounts and the scroll position holds still frame after frame. Rows
    // measure as they mount, so keep moving to the end until the last one is there.
    await app.waitFor(
      `(${scroller}.scrollTop = ${scroller}.scrollHeight, [...document.querySelectorAll('.portal-project-chats .portal-session-open')].some(row=>row.innerText.includes('Entry ${loaded}')))`,
      'the last loaded chat at the end',
    )
    const settled = (await app.eval(
      `new Promise(done => { const at = []; const step = n => { at.push(${scroller}.scrollTop); n ? requestAnimationFrame(() => step(n - 1)) : done(at) }; step(30) })`,
    )) as number[]
    expect(new Set(settled.slice(5)).size).toBe(1)
    // A person's wheel (not a script setting scrollTop) moves the long list back up.
    const end = await app.eval<number>(`${scroller}.scrollTop`)
    const box = await app.eval<{ x: number; y: number }>(
      `(() => { const r = ${scroller}.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 } })()`,
    )
    // The heading and New chat stay put over the scrolled list (main scrolls the agents section only).
    const fixed = `['.portal-sidebar-head', '.portal-new-session-main'].map(s => Math.round(document.querySelector(s).getBoundingClientRect().top))`
    const top = await app.eval<number[]>(fixed)
    expect(await app.eval<number>("document.querySelector('[data-slot=sidebar-content]').scrollTop")).toBe(0)
    await app.page.call('Input.dispatchMouseEvent', { type: 'mouseWheel', ...box, deltaX: 0, deltaY: -1200 })
    await app.waitFor(`${scroller}.scrollTop < ${end - 200}`, 'the wheel scrolls the chat list')
    expect(await app.eval<number[]>(fixed)).toEqual(top)
    expect(await app.eval<number>("document.querySelector('[data-slot=sidebar-content]').scrollTop")).toBe(0)
  })
}, 180_000)

test('portal: reorder projects by dragging, menu and keyboard across restart', async () => {
  const w = await World.create([])
  world = w
  const first = await w.launch()
  const names = "[...document.querySelectorAll('.portal-project-name')].map(e=>e.innerText).join(',')"
  await guard(w, first, 'project-order', async () => {
    for (const name of ['Alpha', 'Beta', 'Gamma']) {
      await openMenu(first, `document.querySelector('.portal-agent-menu-trigger')`, 'the agent')
      await pick(first, 'menuitem', 'New project')
      await first.waitFor("document.activeElement?.matches('.project-create input')", 'naming a project')
      await first.type(name)
      await first.press('Enter')
      await first.waitFor(`!!${projectHeading(name)}`, 'new project ' + name)
    }
    await first.waitFor(`${names}==='Alpha,Beta,Gamma'`, 'backend order')
    await first.eval('window.transfer = new DataTransfer(); true')
    await first.eval(dragProject('Alpha', 'dragstart'))
    await first.eval(dragProject('Gamma', 'dragover'))
    await first.waitFor(`${projectHeading('Gamma')}.dataset.orderTarget==='after'`, 'project insertion point')
    await first.eval(dragProject('Gamma', 'drop'))
    await first.waitFor(`${names}==='Beta,Gamma,Alpha'`, 'dragged project order')
    await first.eval(
      `${projectHeading('Beta')}.dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true}))`,
    )
    await first.waitFor(
      "[...document.querySelectorAll('[role=menuitem][aria-disabled=true]')].some(e=>e.innerText.trim()==='Move up')",
      'the first project cannot move up',
    )
    await pick(first, 'menuitem', 'Move down')
    await first.waitFor(`${names}==='Gamma,Beta,Alpha'`, 'project order after moving down')
    await first.eval(
      `${projectHeading('Alpha')}.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowUp',altKey:true,bubbles:true,cancelable:true}))`,
    )
    await first.waitFor(`${names}==='Gamma,Alpha,Beta'`, 'keyboard adjustment')
    if (!first.process) throw new Error('Missing Electron process')
    const exited = once(first.process, 'exit')
    first.requestQuit()
    expect((await exited)[0]).toBe(0)
  })
  const again = await w.launch()
  await guard(w, again, 'project-order-restored', async () => {
    await again.waitFor(`${names}==='Gamma,Alpha,Beta'`, 'project order after relaunch')
    await openMenu(
      again,
      `document.querySelector('.portal-project[aria-label="Alpha"] [aria-haspopup="menu"]')`,
      'the middle project',
    )
    await pick(again, 'menuitem', 'Move up')
    await again.waitFor(`${names}==='Alpha,Gamma,Beta'`, 'moving the middle project up')
  })
}, 120_000)

test('portal: edit a project, attach a folder, restore its appearance and remove it safely', async () => {
  const w = await World.create([])
  world = w
  const folder = join(w.dir, 'drafts')
  mkdirSync(folder)
  const entry = join(import.meta.dir, 'fixture', 'session-picker.mjs')
  const first = await w.launch({ entry, env: { HERMES_TEST_PROJECT_FOLDER: folder } })
  const trigger = `document.querySelector('.portal-project-heading [aria-haspopup="menu"]')`
  const middle = "document.querySelector('.portal-project-name')"
  const input = "document.querySelector('.portal-project-rename')"
  const focused = `${input} && document.activeElement===${input}`
  const appearance = `document.querySelector('.portal-project-heading .codicon-book')`
  const active =
    "[...document.querySelectorAll('[role=menuitem]')].find(e=>e.innerText.trim()==='Set active')"
  await guard(w, first, 'edit-project', async () => {
    await openMenu(first, `document.querySelector('.portal-agent-menu-trigger')`, 'the agent')
    await pick(first, 'menuitem', 'New project')
    await first.waitFor("document.activeElement?.matches('.project-create input')", 'naming a project')
    await first.type('Draft')
    await first.press('Enter')
    await first.waitFor(`!!${middle}`, 'the created project')
    await first.eval(`${middle}.dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true}))`)
    await pick(first, 'menuitem', 'Rename…')
    await first.waitFor(focused, 'the inline project name')
    await first.eval(`${input}.dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true}))`)
    await first.waitFor(has('Select all'), 'the input editing menu')
    await first.press('Escape')
    await first.waitFor(focused, 'focus restored after dismissing the editing menu')
    await first.eval(`${input}.select()`)
    await first.type('New project name')
    await first.eval(`${input}.blur()`)
    await first.waitFor(`${middle}?.innerText==='New project name'`, 'project rename committed on blur')
    await openMenu(first, trigger, 'the renamed project')
    await pick(first, 'menuitem', 'Rename…')
    await first.waitFor(focused, 'second rename')
    await first.type('Cancelled')
    await first.press('Escape')
    await first.waitFor(`${middle}?.innerText==='New project name'`, 'rename cancelled')
    await openMenu(first, trigger, 'the renamed project')
    await pick(first, 'menuitem', 'Attach folder…')
    await first.waitFor(
      `${projectHeading('New project name')}.title===${JSON.stringify(folder)}`,
      'first folder',
    )
    await openMenu(first, trigger, 'the folder project')
    await pick(first, 'menuitem', 'Appearance')
    const icon = `document.querySelector('[role=menuitemcheckbox][aria-label=book]')`
    await first.waitFor(`!!${icon}`, 'the project icons')
    await first.eval(`${icon}.click()`)
    await first.waitFor(`!!${appearance}`, 'new project icon')
    await openMenu(first, trigger, 'the book project')
    await pick(first, 'menuitem', 'Appearance')
    await first.waitFor("!!document.querySelector('.session-swatch')", 'the project colors')
    await first.click('.session-swatch')
    await first.waitFor(`!!${appearance}?.parentElement.style.color`, 'new project color')
    await openMenu(first, trigger, 'the colored project')
    await pick(first, 'menuitem', 'Set active')
    await first.waitFor(
      "!!document.querySelector('.portal-project-heading [data-project-active=true]')",
      'active project',
    )
  })
  const again = await w.launch()
  await guard(w, again, 'remove-edited-project', async () => {
    await again.waitFor(
      `!!${appearance}?.parentElement.style.color && ${middle}?.innerText==='New project name'`,
      'restored project',
    )
    await openMenu(again, trigger, 'the active project')
    await again.waitFor(`(${active})?.ariaDisabled==='true'`, 'active action disabled')
    await pick(again, 'menuitem', 'Delete project')
    await again.waitFor(has('Delete “New project name”?'), 'confirmation for this project')
    await again.click('.app-dialog-footer [data-variant=danger]')
    await again.waitFor(`!${middle}`, 'removed project')
    expect(readdirSync(folder)).toEqual([])
  })
}, 120_000)

test('portal: only a confirmed project deletion detaches its unsent draft', async () => {
  const w = await World.create([{ text: 'Ready outside the project.' }], { aux: 'Retained notes' })
  world = w
  const first = await w.launch()
  const trigger = `document.querySelector('.portal-project-heading [aria-haspopup="menu"]')`
  const box = '[data-pane-active=true] [data-composer-input]'
  const pending = `document.querySelector('${box}')?.textContent==='Keep this outline'`
  const confirm = '.app-dialog-footer [data-variant=danger]'
  await guard(w, first, 'project-detach', async () => {
    await openMenu(first, `document.querySelector('.portal-agent-menu-trigger')`, 'agent')
    await pick(first, 'menuitem', 'New project')
    await first.waitFor("document.activeElement?.matches('.project-create input')", 'project name')
    await first.type('Outline')
    await first.press('Enter')
    const start = '[aria-label="New chat in Outline"]'
    await first.waitFor(`!!document.querySelector('${start}')`, 'project chat')
    await first.click(start)
    await first.waitFor(
      "!!document.querySelector('.portal-project .portal-chat-row-draft')",
      'draft in project',
    )
    await first.eval(`document.querySelector('${box}').focus()`)
    await first.type('Keep this outline')
    await first.waitFor(pending, 'unsent draft')
    await openMenu(first, trigger, 'the current project')
    await pick(first, 'menuitem', 'Delete project')
    await first.waitFor(has('Delete “Outline”?'), 'confirmation for the original name')
    const db = new Database(join(w.home, 'projects.db'))
    try {
      db.run("UPDATE projects SET name='Revised' WHERE name='Outline'")
    } finally {
      db.close()
    }
    await first.click(confirm)
    await first.waitFor(has('The project changed in another window.'), 'stale deletion refused')
    await first.press('Escape')
    await first.waitFor(
      `!!document.querySelector('.portal-project[aria-label=Revised] .portal-chat-row-draft') && ${pending}`,
      'a refusal keeps the draft in its project',
    )
    await openMenu(first, trigger, 'the revised project')
    await pick(first, 'menuitem', 'Delete project')
    await first.waitFor(has('Delete “Revised”?'), 'confirmation for the revised name')
    await first.click(confirm)
    await first.waitFor(`!document.querySelector('.portal-project') && ${pending}`, 'draft survives deletion')
    if (!first.process) throw new Error('Missing Electron process')
    const exited = once(first.process, 'exit')
    first.requestQuit()
    expect((await exited)[0]).toBe(0)
  })
  const next = await w.launch()
  await guard(w, next, 'project-detach-restart', async () => {
    await next.waitFor(pending, 'draft restored')
    await next.eval(`document.querySelector('${box}').focus()`)
    await next.press('Enter')
    await next.waitFor(has('Ready outside the project.'), 'draft can be sent after deleting the project')
    const db = new Database(join(w.home, 'state.db'), { readonly: true })
    try {
      expect(db.query("SELECT project_id FROM sessions WHERE source='desktop'").values()).toEqual([[null]])
    } finally {
      db.close()
    }
  })
}, 120_000)

test('portal: start a folderless project chat, restore the draft and send into that project', async () => {
  const w = await World.create([{ text: 'A project answer.' }], { aux: 'Planning in the project' })
  world = w
  const first = await w.launch()
  const group = `document.querySelector('.portal-project[aria-label="Undated notes"]')`
  const expanded = `${group}?.querySelector('[aria-expanded]')?.ariaExpanded`
  await guard(w, first, 'project-draft', async () => {
    await openMenu(first, `document.querySelector('.portal-agent-menu-trigger')`, 'the agent')
    await pick(first, 'menuitem', 'New project')
    await first.waitFor("document.activeElement?.matches('.project-create input')", 'naming a project')
    await first.type('Undated notes')
    await first.press('Enter')
    await first.waitFor(`${expanded}==='true'`, 'an empty project row')
    await first.click('.portal-project-heading [aria-expanded]')
    await first.waitFor(`${expanded}==='false'`, 'a collapsed project row')
    await first.click('[aria-label="New chat in Undated notes"]')
    await first.waitFor(`!!${group}?.querySelector('.portal-chat-row-draft')`, 'a draft in this project')
    // This is a draft, still only in Chromium's local storage. Let the app flush it to disk.
    if (!first.process) throw new Error('Missing Electron process')
    const exited = once(first.process, 'exit')
    first.requestQuit()
    expect((await exited)[0]).toBe(0)
  })
  const again = await w.launch()
  await guard(w, again, 'project-send', async () => {
    await again.waitFor(`!!${group}?.querySelector('.portal-chat-row-draft')`, 'the restored project draft')
    await sendPrompt(again, 'Plan the agenda')
    await again.waitFor(has('A project answer.'), 'the project reply')
    await again.waitFor(`${group}?.innerText.includes('Planning in the project')`, 'the stored project chat')
    const db = new Database(join(w.home, 'state.db'), { readonly: true })
    try {
      db.run('PRAGMA busy_timeout = 3000')
      db.run('ATTACH DATABASE ? AS linked', [join(w.home, 'projects.db')])
      const match = db
        .query('SELECT p.name, s.cwd FROM sessions s JOIN linked.projects p ON p.id=s.project_id')
        .values()
      expect(match).toEqual([['Undated notes', null]])
    } finally {
      db.close()
    }
  })
}, 120000)

test('portal: create projects from an agent and a chat, then undo creation and detachment', async () => {
  const w = await World.create([{ text: 'Here are the notes.' }])
  world = w
  w.seed('Plan the launch')
  const folder = join(w.dir, 'work')
  mkdirSync(folder)
  const entry = join(import.meta.dir, 'fixture', 'session-picker.mjs')
  const first = await w.launch({ entry, env: { HERMES_TEST_PROJECT_FOLDER: folder } })
  const trigger = `document.querySelector('.portal-row-action')`
  const menu = async (window: AppWindow) => {
    await openMenu(window, trigger, 'the launch chat')
    await pick(window, 'menuitem', 'Move to project')
    await window.waitFor(has('New project…'), 'project choices')
  }
  const rows = (file: string, sql: string) => {
    const db = new Database(join(w.home, file), { readonly: true })
    try {
      db.run('PRAGMA busy_timeout = 3000')
      return db.query(sql).values()
    } finally {
      db.close()
    }
  }
  const membership = () => rows('state.db', 'SELECT project_id, cwd FROM sessions ORDER BY rowid LIMIT 1')[0]
  const cwd = membership()?.[1] ?? null
  const projects = () => rows('projects.db', 'SELECT id, name, primary_path FROM projects ORDER BY rowid')
  const id = (index: number) => {
    const key = projects()[index]?.[0]
    if (typeof key !== 'string') throw new Error('Missing project id')
    return key
  }
  const input = "document.querySelector('.project-create input')"
  const focused = `${input} && document.activeElement===${input}`
  await guard(w, first, 'create-project', async () => {
    await openMenu(first, `document.querySelector('.portal-agent-menu-trigger')`, 'the agent')
    await pick(first, 'menuitem', 'New project')
    await first.waitFor(focused, 'the new project name')
    await first.type('ABCDEFGHIJKLMNOPQRSTUVWXYZ')
    await first.waitFor(has('Use 25 characters or fewer'), 'visible name limit')
    await first.eval(`${input}.select()`)
    await first.type('Launch prep')
    await first.click('.project-folder button')
    await first.waitFor(has(folder), 'the chosen folder')
    await first.click('.project-create button[type=submit]')
    await first.waitFor(has('Launch prep created.'), 'the project')
    const launch = id(0)
    expect(projects()).toEqual([[launch, 'Launch prep', folder]])
    expect(membership()).toEqual([null, cwd])

    await menu(first)
    await pick(first, 'menuitem', 'New project…')
    await first.waitFor(focused, 'the name for create and move')
    await first.type('  launch PREP ')
    await first.waitFor(has('already exists'), 'duplicate project refused')
    await first.eval(`${input}.select()`)
    await first.type('Reading')
    await first.press('Enter')
    await first.waitFor(has('Reading created.'), 'chat moved')
    expect(projects()[1]?.slice(1)).toEqual(['Reading', null])
    expect(membership()).toEqual([id(1), cwd])
    await first.click('.toast-action')
    await until(async () => (projects().length === 1 ? true : null), 10000, 'undo creation')
    expect(membership()).toEqual([null, cwd])
    await menu(first)
    await pick(first, 'menuitem', 'Launch prep')
    await first.waitFor(has('Moved to Launch prep'), 'filing under an existing project')
    expect(membership()).toEqual([launch, cwd])
  })
  const again = await w.launch()
  await guard(w, again, 'remove-project', async () => {
    await menu(again)
    await pick(again, 'menuitem', 'Remove from project')
    await again.waitFor(has('Removed from project.'), 'detachment')
    expect(membership()).toEqual(['', cwd])
    await again.click('.toast-action')
    await until(async () => (membership()?.[0] === id(0) ? true : null), 10000, 'undo detachment')
    expect(membership()).toEqual([id(0), cwd])
  })
}, 120000)

test(`portal: rename a chat from its row menu`, async () => {
  const w = await World.create([{ text: 'The stored answer.' }])
  world = w
  w.seed('What was stored?')
  const window = await w.launch()
  await guard(w, window, `rename-portal`, async () => {
    const trigger = `[...document.querySelectorAll('.portal-row-action')].find(b => b.parentElement.innerText.includes('What was stored?'))`
    await openMenu(window, trigger, 'the row')
    await pick(window, 'menuitem', 'Rename…')
    await window.waitFor(
      `document.activeElement?.classList.contains('app-dialog-input') && document.activeElement.selectionEnd > 0`,
      'the name field, selected',
    )
    await window.type('Renamed from the menu')
    await window.press('Enter')
    await window.waitFor(`!document.querySelector('.app-dialog-input')`, 'the dialog to close')
    await window.waitFor(has('Renamed from the menu'), 'the new name in the list')
  })
}, 120_000)

test(`portal: pick a reasoning effort from the composer`, async () => {
  const w = await World.create([{ text: 'unused' }])
  world = w
  const window = await w.launch()
  await guard(w, window, `effort-portal`, async () => {
    await openMenu(window, `document.querySelector('[aria-label^="Effort: "]')`, 'the effort pill')
    await pick(window, 'menuitemradio', 'High')
    await until(
      async () => /reasoning_effort:\s*high/.test(readFileSync(join(w.home, 'config.yaml'), 'utf8')) || null,
      15_000,
      'agent.reasoning_effort: high in config.yaml',
    )
    await window.waitFor(`!!document.querySelector('[aria-label="Effort: High"]')`, 'the pill showing High')
  })
}, 120_000)

test(`portal: mark, color, export and restore a chat from its row menu`, async () => {
  const w = await World.create([{ text: 'Here are the handoff notes.' }])
  world = w
  w.seed('Where is the handoff?')
  const entry = join(import.meta.dir, 'fixture', 'session-picker.mjs')
  const first = await w.launch({ entry })
  const trigger = `[...document.querySelectorAll('.portal-row-action')].find(b => b.parentElement.innerText.includes('Where is the handoff?'))`
  const row = `(${trigger})?.parentElement`
  const color = `${row}?.querySelector('.portal-session-title')?.style.color`
  const filter = `document.querySelector('button[aria-label="Filters"]')`
  const closed = `!document.querySelector('[role="menu"]')`
  await guard(w, first, `row-actions-portal`, async () => {
    await openMenu(first, trigger, 'the stored chat')
    await pick(first, 'menuitem', 'Mark as unread')
    await first.waitFor(`${row}?.dataset.unread === 'true' && ${closed}`, 'unread flag')
    await openMenu(first, trigger, 'the unread chat')
    await pick(first, 'menuitem', 'Appearance')
    await first.waitFor(`!!document.querySelector('.session-swatch')`, 'the chat colors')
    await first.click('.session-swatch')
    await first.waitFor(`${color} && ${closed}`, 'saved color')
    await openMenu(first, trigger, 'the colored chat')
    await pick(first, 'menuitem', 'Export')
    const filename = await until(
      async () => readdirSync(w.userData).find(name => /^session-.*\.json$/.test(name)) ?? null,
      15000,
      'the native JSON export',
    )
    const payload: unknown = JSON.parse(readFileSync(join(w.userData, filename), 'utf8'))
    expect(payload).toMatchObject({
      message_count: 2,
      messages: [
        { role: 'user', content: 'Where is the handoff?' },
        { role: 'assistant', content: 'Here are the handoff notes.' },
      ],
    })
  })
  const reopened = await w.launch()
  await guard(w, reopened, `row-restore-portal`, async () => {
    await reopened.waitFor(`${color} && ${row}?.dataset.unread === 'true'`, 'unread chat with its color')
    await openMenu(reopened, trigger, 'the unread chat')
    await pick(reopened, 'menuitem', 'Open in new tab')
    await reopened.waitFor(
      `document.querySelector('.thread-scroll')?.innerText.includes('Here are the handoff notes.') && ${row}?.dataset.unread === 'false'`,
      'read on open',
    )
    await openMenu(reopened, trigger, 'the open chat')
    await pick(reopened, 'menuitem', 'Archive')
    await reopened.waitFor(`!${row} && ${closed}`, 'the chat to leave the active list')
    await openMenu(reopened, filter, 'filters')
    await pick(reopened, 'menuitemcheckbox', 'Archived')
    await reopened.press('Escape')
    await reopened.waitFor(closed, 'the filters to close')
    await openMenu(reopened, trigger, 'the archived chat')
    await pick(reopened, 'menuitem', 'Unarchive')
    await reopened.waitFor(closed, 'the actions to close')
    await openMenu(reopened, filter, 'filters')
    await pick(reopened, 'menuitemcheckbox', 'Archived')
    await reopened.press('Escape')
    await reopened.waitFor(`${closed} && !!${row}`, 'the restored active chat')
    await openMenu(reopened, trigger, 'the active chat')
    await pick(reopened, 'menuitem', 'Mark as unread')
    await reopened.waitFor(`${row}?.dataset.unread === 'true'`, 're-mark unread')
    await reopened.waitFor(
      `!!document.querySelector('[data-slot=portal-sidebar-head-actions] [aria-label="Mark all as read"]')`,
      'Mark all read in the header',
    )
    await reopened.click('[data-slot=portal-sidebar-head-actions] [aria-label="Mark all as read"]')
    await reopened.waitFor(`${row}?.dataset.unread === 'false'`, 'all chats marked read')
  })
}, 120_000)

const manageGroups = async (window: AppWindow, name: string) => {
  const trigger = `document.querySelector('.portal-agent-chat[aria-label="${name}"]')?.closest('.portal-agent-card')?.querySelector('[aria-haspopup=menu]')`
  await openMenu(window, trigger, 'agent menu for ' + name)
  await pick(window, 'menuitem', 'Manage groups…')
  await window.waitFor("!!document.querySelector('.agent-memberships:enabled')", 'group list ready')
}

test('portal: manage groups from an agent and confirm the same membership in the room', async () => {
  const w = await World.create([])
  world = w
  const env = { HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home }
  for (const profile of ['work', 'review']) {
    const created = spawnSync(HERMES, ['profile', 'create', profile], {
      env: { ...process.env, ...env },
      cwd: w.dir,
      timeout: 60_000,
    })
    expect(created.status).toBe(0)
  }
  const first = await w.launch({ env })
  const seat = "document.querySelector('.agent-memberships input')"
  await guard(w, first, 'agent-group', async () => {
    await manageGroups(first, 'Work')
    await first.click('.app-dialog-footer [data-variant=primary]')
    await first.waitFor(
      "document.querySelector('.group-choice input[value=work]')?.checked",
      'Work selected in new group',
    )
    await first.eval("document.querySelector('.group-editor input[name=name]').focus()")
    await first.type('Studio')
    await first.click('.group-choice input[value=default]')
    await first.click('.group-editor button[type=submit]')
    await first.waitFor(
      "document.querySelector('.group-members')?.innerText.includes('@work')",
      'Work joined',
    )
    await manageGroups(first, 'Review')
    await first.waitFor(`${seat}?.matches(':enabled:not(:checked)')`, 'agent can join')
    await first.click('.agent-memberships input')
    await first.waitFor(
      `${seat}?.matches(':enabled:checked') && document.querySelector('.group-members').innerText.includes('@review')`,
      'added through the agent menu',
    )
    await first.press('Escape')
    await manageGroups(first, 'Work')
    await first.waitFor(`${seat}?.matches(':enabled:checked')`, 'Work may leave a three-agent room')
    await first.click('.agent-memberships input')
    await first.waitFor(
      `${seat}?.matches(':enabled:not(:checked)') && !document.querySelector('.group-members').innerText.includes('@work')`,
      'Work no longer seated',
    )
    await first.press('Escape')
    await first.click('.group-manage')
    await first.waitFor(
      "document.querySelector('.group-choice input[value=review]')?.checked && !document.querySelector('.group-choice input[value=work]').checked",
      'room editor agrees',
    )
  })
  const again = await w.launch({ env })
  await guard(w, again, 'agent-group-restored', async () => {
    await manageGroups(again, 'Review')
    await again.waitFor(`${seat}?.checked && ${seat}?.disabled`, 'saved seat and minimum room size')
  })
}, 120_000)

test('portal: pin an agent, create a section, and return it to its unpinned place', async () => {
  const w = await World.create([])
  world = w
  const env = { HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home }
  const created = spawnSync(HERMES, ['profile', 'create', 'work'], {
    env: { ...process.env, ...env },
    cwd: w.dir,
    timeout: 60_000,
  })
  expect(created.status).toBe(0)
  const work = "document.querySelector('.portal-agent-chat[aria-label=Work]')"
  const menu = work + "?.closest('.portal-agent-card')?.querySelector('[aria-haspopup=menu]')"
  const names = "Array.from(document.querySelectorAll('.portal-agent-name'), el=>el.innerText).join(',')"
  const team = "document.querySelector('.portal-agent-section[aria-label=Team]')"
  const toggle = '.portal-agent-section[aria-label=Team] > .portal-section-toggle'
  const first = await w.launch({ env })
  await guard(w, first, 'pin-and-file', async () => {
    await first.waitFor(`${names}==='Hermes,Work'`, 'alphabetical order')
    await openMenu(first, menu, 'Work menu')
    await pick(first, 'menuitem', 'Pin to top')
    await first.waitFor(`${names}==='Work,Hermes'`, 'Work first')
    await openMenu(first, menu, 'pinned agent menu')
    await pick(first, 'menuitem', 'Move to section')
    await pick(first, 'menuitem', 'New section…')
    await first.waitFor("document.activeElement?.matches('.agent-section-form input')", 'section dialog')
    await first.type('Team')
    await first.press('Enter')
    await first.waitFor(`${team}?.contains(${work})`, 'Work filed in Team')
    await first.click(toggle)
    await first.waitFor(`${team} && !${work}`, 'folded section')
    if (!first.process) throw new Error('Missing Electron process')
    const exited = once(first.process, 'exit')
    first.requestQuit()
    expect((await exited)[0]).toBe(0)
  })
  const again = await w.launch({ env })
  await guard(w, again, 'restore-agent-section', async () => {
    await again.waitFor(`${team} && !${work}`, 'section remained folded')
    await again.click(toggle)
    await again.waitFor(`${team}?.contains(${work})`, 'restored membership')
    await again.screenshot(join(w.dir, 'portal-agent-sections.png'))
    await openMenu(again, menu, 'filed agent menu')
    await pick(again, 'menuitem', 'Move to section')
    await pick(again, 'menuitem', 'Remove from section')
    await again.waitFor(`!${team} && ${names}==='Work,Hermes'`, 'unfiled and still pinned')
    await openMenu(again, menu, 'pinned agent menu')
    await pick(again, 'menuitem', 'Unpin')
    await again.waitFor(`${names}==='Hermes,Work'`, 'returned to unpinned position')
  })
}, 120_000)

test('portal: reorder agents, hide one across restart and find its chats before restoring it', async () => {
  const w = await World.create([{ text: 'Still here.' }])
  world = w
  w.seed('Travel notes')
  const env = { HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home }
  const created = spawnSync(HERMES, ['profile', 'create', 'work'], {
    env: { ...process.env, ...env },
    cwd: w.dir,
    timeout: 60_000,
  })
  expect(created.status).toBe(0)
  const main = "document.querySelector('.portal-agent-chat[aria-label=Hermes]')"
  const names = "Array.from(document.querySelectorAll('.portal-agent-name'), el=>el.innerText).join(',')"
  const first = await w.launch({ env })
  await guard(w, first, 'order-agents', async () => {
    await first.waitFor(`${names}==='Hermes,Work'`, 'agent order')
    await first.eval(`${main}.dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true}))`)
    await pick(first, 'menuitem', 'Move down')
    await first.waitFor(`${names}==='Work,Hermes'`, 'move down')
    const actions = main + ".closest('.portal-agent-card').querySelector('[aria-haspopup=menu]')"
    await openMenu(first, actions, 'Hermes menu')
    await pick(first, 'menuitem', 'Open recent session')
    await first.waitFor(
      "document.querySelector('.thread-scroll')?.innerText.includes('Still here.')",
      'recent chat',
    )
    await openMenu(first, actions, 'Hermes menu')
    await pick(first, 'menuitem', 'Hide from chat list')
    await first.waitFor(`${names}==='Work' && ${has('Hidden agents')}`, 'unlisted agent')
    await first.click('.portal-hidden-agents .portal-section-toggle')
    await first.waitFor("!!document.querySelector('.portal-hidden-show')", 'recovery section')
    if (!first.process) throw new Error('Missing Electron process')
    const exited = once(first.process, 'exit')
    first.requestQuit()
    expect((await exited)[0]).toBe(0)
  })
  const second = await w.launch({ env })
  await guard(w, second, 'restore-agents', async () => {
    await second.waitFor(
      `${names}==='Work' && !!document.querySelector('.portal-hidden-show')`,
      'hidden after relaunch',
    )
    await second.click('[data-open-chat-search]')
    await second.waitFor("document.activeElement?.matches('.portal-chat-search input')", 'search focus')
    await second.type('Travel notes')
    await second.waitFor(
      "document.querySelector('.portal-agent-group .portal-session-open')?.innerText.includes('Travel notes')",
      'hidden chat still searchable',
    )
    await second.press('Escape')
    await second.waitFor("!!document.querySelector('.portal-hidden-show')", 'hidden agent section')
    await second.click('.portal-hidden-show')
    await second.waitFor(
      `${names}==='Work,Hermes' && !document.querySelector('.portal-hidden-agents')`,
      'restored in its own slot',
    )
  })
}, 120_000)

test('portal: show all profiles, group identical chat IDs and rename just the selected copy', async () => {
  const w = await World.create([{ text: 'Original notes.' }])
  world = w
  w.seed('Same identifier in both profiles')
  const env = { HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home }
  const created = spawnSync(HERMES, ['profile', 'create', 'work'], {
    env: { ...process.env, ...env },
    cwd: w.dir,
    timeout: 60_000,
  })
  expect(created.status).toBe(0)
  for (const file of ['state.db', 'config.yaml', '.env'])
    copyFileSync(join(w.home, file), join(w.home, 'profiles', 'work', file))
  const first = await w.launch({ env })
  const rows = "Array.from(document.querySelectorAll('.portal-session-open:not(.portal-chat-row-draft)'))"
  const work =
    rows +
    ".find(row=>row.closest('.portal-agent-group')?.querySelector('.portal-agent-name')?.textContent?.toLowerCase()==='work')"
  const filter = "document.querySelector('button[aria-label=Filters]')"
  await guard(w, first, 'all-profiles', async () => {
    await first.waitFor(
      `${rows}.filter(row=>row.innerText.includes('Same identifier')).length===2`,
      'both same-id rows',
    )
    await openMenu(
      first,
      work + ".closest('.portal-session-item').querySelector('.portal-row-action')",
      'work profile copy',
    )
    await pick(first, 'menuitem', 'Rename…')
    await first.waitFor("document.activeElement?.classList.contains('app-dialog-input')", 'selected name')
    await first.type('Only the work copy')
    await first.press('Enter')
    await first.waitFor(
      `${work}?.innerText.includes('Only the work copy') && ${rows}.filter(row=>row.innerText.includes('Same identifier')).length===1`,
      'only the work copy renamed',
    )
    // main's portal filter menu has no grouping or card rows (Classic's): it offers ordering, live
    // states, the archive and the messaging source only.
    await openMenu(first, filter, 'filters')
    expect(
      await first.eval<string>(
        "[...document.querySelectorAll('[role=menu] [data-slot=dropdown-menu-label]')].map(e=>e.textContent).join(',')",
      ),
    ).toBe('Ordering,Status')
    await first.press('Escape')
  })
  const second = await w.launch({ env })
  await guard(w, second, 'all-profiles-reopened', async () => {
    await second.waitFor(
      "document.querySelectorAll('.portal-agent-group').length===2",
      'both agents after restart',
    )
    await second.click('[data-open-chat-search]')
    await second.waitFor("document.activeElement?.matches('.portal-chat-search input')", 'search field')
    await second.type('Only the work copy')
    await second.waitFor(
      `${rows}.length===1 && ${rows}[0]?.innerText.includes('Only the work copy')`,
      'a result from another profile',
    )
    await second.click('.portal-session-open')
    await second.waitFor(
      "location.hash.includes('profile=work') && document.querySelector('.thread-scroll')?.innerText.includes('Original notes.')",
      'the result on its owning backend',
    )
  })
}, 120_000)

test(`portal: right-click a chat to branch and jump back to the parent`, async () => {
  const w = await World.create([{ text: 'One shared answer.' }])
  world = w
  w.seed('The original question')
  const window = await w.launch()
  await guard(w, window, `fork-portal`, async () => {
    const original =
      "[...document.querySelectorAll('.portal-session-open')].find(e=>e.innerText.trim()==='The original question')"
    await window.waitFor(`!!(${original})`, 'the original chat')
    await window.eval(`(${original}).click()`)
    await window.waitFor(has('One shared answer.'), 'the answer')
    const start = await window.eval<string>('location.hash')
    const branch = async () => {
      const previous = await window.eval<string>('location.hash')
      await window.eval(
        `(${original}).dispatchEvent(new MouseEvent('contextmenu', {bubbles:true, cancelable:true, button:2}))`,
      )
      await pick(window, 'menuitem', 'Branch')
      await window.waitFor(
        `location.hash !== ${JSON.stringify(previous)} && !!document.querySelector('[data-selected="true"] .session-branch') && ${has('One shared answer.')}`,
        'a selected fork with the same answer',
      )
    }
    await branch()
    await branch()
    await branch()
    await window.waitFor("!!document.querySelector('.portal-more-branches')", 'one more branch')
    await window.click('.portal-more-branches')
    await window.waitFor("document.querySelectorAll('.session-branch').length===3", 'all three forks')
    await window.click('.session-branch')
    await window.waitFor(
      `location.hash === ${JSON.stringify(start)} && (${original}).parentElement.dataset.selected === 'true'`,
      'the originating chat',
    )
    expect(await window.eval<string>("document.querySelector('.session-branch').ariaLabel")).toContain(
      'The original question',
    )
  })
}, 120_000)

test('portal: activity notifications survive restart and open a fresh CLI delivery', async () => {
  const w = await World.create([{ text: 'Already read.' }, { text: 'A parcel arrived.' }])
  world = w
  w.seed('Prior question')
  const trigger = "document.querySelector('.portal-agent-menu-trigger')"
  const check =
    "[...document.querySelectorAll('[role=menuitemcheckbox]')].find(el=>el.innerText.trim()==='Activity notifications')"
  const first = await w.launch()
  await guard(w, first, 'activity-opt-in', async () => {
    await openMenu(first, trigger, 'agent menu')
    await first.waitFor(`${check}?.ariaChecked==='false'`, 'notifications off by default')
    await pick(first, 'menuitemcheckbox', 'Activity notifications')
    await first.waitFor(`${check}?.ariaChecked==='true'`, 'notifications enabled')
    if (!first.process) throw new Error('Missing Electron process')
    const exited = once(first.process, 'exit')
    first.requestQuit()
    expect((await exited)[0]).toBe(0)
  })
  const again = await w.launch()
  await guard(w, again, 'activity-delivery', async () => {
    await openMenu(again, trigger, 'agent menu after restart')
    await again.waitFor(`${check}?.ariaChecked==='true'`, 'notifications still enabled')
    await again.press('Escape')
    expect(await again.eval(has('Hermes has new activity'))).toBe(false)
    w.seed('Delivery status')
    await again.waitFor(
      "document.querySelector('.toast-message')?.innerText==='A parcel arrived.'",
      'latest CLI reply',
    )
    expect(await again.text('.toast-title')).toBe('Hermes has new activity')
    await again.screenshot(join(w.dir, 'activity-notification.png'))
    await again.click('.toast-action')
    await again.waitFor(`!${has('Hermes has new activity')}`, 'the delivery notice closed')
    // An independent disk warning can be underneath the delivery. Dismiss
    // only that warning, leaving unexpected actions visible to the assertion.
    await again.eval(`(() => {
      const warning = document.querySelector('.toast[data-kind=warning]')
      if (warning?.querySelector('.toast-action')?.innerText === 'Review options' &&
          warning.querySelector('.toast-title')?.innerText === 'Low disk space · default')
        warning.querySelector('.toast-dismiss').click()
    })()`)
    await again.waitFor(
      `${has('Delivery status')} && ${has('A parcel arrived.')} && !document.querySelector('.toast-action')`,
      'opened the notified chat',
    )
    await openMenu(again, trigger, 'agent menu after delivery')
    await pick(again, 'menuitemcheckbox', 'Activity notifications')
    await again.waitFor(`${check}?.ariaChecked==='false'`, 'notifications disabled')
  })
}, 120_000)

test('portal: start a private agent Screen, take control and hand it back', async () => {
  const w = await World.create([])
  world = w
  const window = await w.launch()
  const trigger = "document.querySelector('.portal-agent-menu-trigger')"
  const auto =
    "[...document.querySelectorAll('[role=menuitemcheckbox]')].find(el=>el.innerText.trim()==='Auto-open Screen')"
  const picture = "document.querySelector('.screen-stage img')"
  const active = `${picture}?.naturalWidth>0`
  await guard(w, window, 'agent-screen', async () => {
    await openMenu(window, trigger, 'agent menu')
    await window.waitFor(`${auto}?.ariaChecked==='false'`, 'auto-open disabled by default')
    await window.eval(`${auto}.click()`)
    await window.waitFor(`${auto}?.ariaChecked==='true'`, 'enabled auto-open')
    await pick(window, 'menuitem', 'Open Screen')
    await window.waitFor(has('Screen is off'), 'screen starts only on request')
    expect(await window.eval(`!!${picture}`)).toBe(false)
    await window.click('.screen-panel .workspace-empty button')
    await window.waitFor(`${active} && ${has('Take over')}`, 'authenticated private frame')
    const preview = '.portal-agent-screen [aria-haspopup=dialog]'
    await window.waitFor(`!!document.querySelector('${preview}')`, 'a live Screen under the agent')
    await window.eval(`document.querySelector('${preview}').focus()`)
    expect(await window.eval("!!document.querySelector('.portal-screen-preview')")).toBe(false)
    await window.press('Enter')
    await window.waitFor(
      "document.querySelector('.portal-screen-preview img')?.naturalWidth===320",
      'private thumbnail on request',
    )
    await window.screenshot(join(w.dir, 'agent-screen-preview.png'))
    await window.press('Escape')
    await window.waitFor("!document.querySelector('.portal-screen-preview')", 'preview dismissed')
    await window.click('.screen-toolbar button:first-child')
    await window.waitFor(`${active} && ${has('Hand back')}`, 'took control')
    await window.waitFor(
      `!document.querySelector('${preview}') && document.querySelector('.portal-agent-screen')?.innerText.includes('You')`,
      'private while held',
    )
    await window.eval(`${picture}.focus()`)
    await window.press('Enter')
    await window.eval("window.hermes.send('clipboard.writeText',{text:'synthetic-screen-text'})")
    await window.waitFor(
      `document.hasFocus() && document.activeElement===${picture}`,
      'controlled Screen keyboard focus',
    )
    expect(
      await window.eval(`(() => {
      const clipboardData = new DataTransfer()
      clipboardData.setData('text/plain', 'untrusted')
      return ${picture}.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData }))
    })()`),
    ).toBe(true)
    pressKeys('Control_L', 'v')
    await window.waitFor(has('Text sent to Hermes'), 'explicit private paste confirmed')
    expect(await window.eval(has('synthetic-screen-text'))).toBe(false)
    await window.screenshot(join(w.dir, 'agent-screen.png'))
    await window.click('.screen-toolbar button:first-child')
    await window.waitFor(`${active} && ${has('Take over')}`, 'handed back')
    await window.click('.screen-toolbar button:last-child')
    await window.waitFor(has('Screen is off'), 'screen stopped')
    expect(await window.eval("!!document.querySelector('.portal-agent-screen')")).toBe(false)
    await window.click('.screen-panel .workspace-heading button:last-child')
    await window.waitFor("!document.querySelector('.screen-panel')", 'viewer closed')
    await openMenu(window, trigger, 'agent after closing screen')
    await window.waitFor(`${auto}?.ariaChecked==='true'`, 'saved auto-open')
  })
}, 120_000)

test('portal: the first prompt after a fork names its row until explicitly renamed', async () => {
  // Leave the generated fork title intact. A distinct auxiliary model title would win.
  const w = await World.create([{ text: 'Shared answer.' }, { text: 'Branch answer.' }], { aux: '' })
  world = w
  w.seed('Compare file formats')
  const selected = "document.querySelector('.portal-session-item[data-selected=true] .portal-session-open')"
  const first = await w.launch()
  await guard(w, first, 'branch-name', async () => {
    const trigger = "document.querySelector('.portal-row-action')"
    await openMenu(first, trigger, 'the parent')
    await pick(first, 'menuitem', 'Branch')
    await first.waitFor(
      "!!document.querySelector('[data-selected=true] .session-branch') && " + has('Shared answer.'),
      'the inherited transcript',
    )
    await sendPrompt(first, 'Explore Parquet instead')
    await first.waitFor(has('Branch answer.'), 'the new reply')
    await first.waitFor(`${selected}?.innerText.trim()==='Explore Parquet instead'`, 'the first new prompt')
    await first.screenshot(join(w.dir, 'branch-prompt.png'))
    await openMenu(first, "document.querySelector('[data-selected=true] .portal-row-action')", 'the branch')
    await pick(first, 'menuitem', 'Rename…')
    await first.waitFor("document.activeElement?.classList.contains('app-dialog-input')", 'the name field')
    await first.type('Branch #42')
    await first.press('Enter')
    await first.waitFor(`${selected}?.innerText.trim()==='Branch #42'`, 'the chosen title')
  })
  const second = await w.launch()
  await guard(w, second, 'branch-after-restart', async () => {
    await second.waitFor(
      "document.querySelector('.session-branch + .portal-session-open')?.innerText.trim()==='Branch #42'",
      'the saved title on restart',
    )
  })
}, 120_000)

test('portal: collapsed projects and agents surface a waiting chat until it is answered', async () => {
  const w = await World.create([
    {
      tool_calls: [
        {
          name: 'clarify',
          arguments: { questions: [{ question: 'Which colour?', choices: ['Red', 'Blue'] }] },
        },
      ],
    },
    { text: 'Colour chosen.' },
  ])
  world = w
  const window = await w.launch()
  await guard(w, window, 'collapsed-activity', async () => {
    await openMenu(window, "document.querySelector('.portal-agent-menu-trigger')", 'the agent')
    await pick(window, 'menuitem', 'New project')
    await window.waitFor("document.activeElement?.matches('.project-create input')", 'project name')
    await window.type('Paint')
    await window.press('Enter')
    const project = '.portal-project-heading [aria-expanded]'
    await window.waitFor(`!!document.querySelector('${project}')`, 'the project')
    await window.click('[aria-label="New chat in Paint"]')
    await window.waitFor(
      "!!document.querySelector('.portal-project .portal-chat-row-draft')",
      'project draft',
    )
    await sendPrompt(window, 'Pick a colour')
    await window.waitFor("!!document.querySelector('.clarify-card')", 'a question')
    await window.waitFor(
      "!!document.querySelector('.portal-project [data-state=needs-input]')",
      'waiting row',
    )
    await window.click(project)
    const waiting = `document.querySelector('${project}')?.ariaLabel==='Paint, 1 needs you'`
    await window.waitFor(waiting, 'waiting count on the collapsed project')
    await window.screenshot(join(w.dir, 'project-attention.png'))
    await window.click('.portal-agent-collapse')
    const card = "document.querySelector('.portal-agent-chat')"
    await window.waitFor(`${card}?.ariaLabel==='Hermes, 1 needs you'`, 'waiting count on the collapsed agent')
    await window.screenshot(join(w.dir, 'agent-attention.png'))
    await window.eval("document.querySelector('.clarify-choice input').click()")
    await window.eval("document.querySelector('.clarify-card button[type=submit]').click()")
    await window.waitFor(has('Colour chosen.'), 'the reply after answering')
    await window.waitFor(
      `${card}?.ariaLabel==='Hermes' && !document.querySelector('.portal-live-summary')`,
      'idle agent',
    )
    await window.click('.portal-agent-collapse')
    await window.waitFor(
      `!!document.querySelector('${project}') && !document.querySelector('.portal-live-summary')`,
      'idle project',
    )
  })
}, 120_000)

const agentGroup = (agent: string) => `document.querySelector('.portal-agent-group[aria-label^="${agent} "]')`

test('portal: a worker link in an unfocused split keeps its own agent', async () => {
  const w = await World.create([
    { text: 'Original response.' },
    { tool_calls: [{ name: 'delegate_task', arguments: { goal: 'Confirm the date' } }] },
    { text: 'Scheduled for Friday.' },
    { text: 'Scheduled for Friday.' },
    { text: 'The date is confirmed.' },
  ])
  world = w
  w.seed('Shared original')
  const env = { HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home }
  const created = spawnSync(HERMES, ['profile', 'create', 'work'], {
    env: { ...process.env, ...env },
    cwd: w.dir,
    timeout: 60_000,
  })
  expect(created.status).toBe(0)
  for (const file of ['state.db', 'config.yaml', '.env'])
    copyFileSync(join(w.home, file), join(w.home, 'profiles', 'work', file))
  const app = await w.launch({ env })
  await guard(w, app, 'worker-split', async () => {
    const owner = "location.hash.includes('profile=work')"
    await app.waitFor(`!!${agentGroup('Work')}?.querySelector('.portal-session-open')`, 'copied chat')
    await app.eval(`${agentGroup('Work')}.querySelector('.portal-session-open').click()`)
    await app.waitFor(`${owner} && ${has('Original response.')}`, 'the work copy')
    await sendPrompt(app, 'Ask a helper for the date')
    const worker = "document.querySelector('[data-child-state=succeeded] button')"
    await app.waitFor(`!!${worker}`, 'the worker transcript link')
    await openMenu(app, agentGroup('Hermes') + ".querySelector('.portal-row-action')", 'default profile copy')
    await pick(app, 'menuitem', 'Open in split')
    await app.waitFor(`!${owner} && !!${worker}?.closest('[data-pane-active=false]')`, 'sibling focused')
    // Activate without pointerdown or focus. The keyboard owner still belongs to the sibling.
    await app.eval(`${worker}.click()`)
    await app.waitFor(`${owner} && ${has('Scheduled for Friday.')}`, 'worker in the correct profile')
    await app.waitFor(
      "document.querySelector('[data-pane-active=true] .thread-scroll')?.innerText.includes('Scheduled for Friday.')",
      'worker answer',
    )
    expect(
      await app.eval(
        "document.querySelector('[data-pane-active=false] .thread-scroll')?.innerText.includes('Original response.')",
      ),
    ).toBe(true)
  })
}, 120_000)

test('portal: focus or hover to inspect a running delegation without interrupting it', async () => {
  const w = await World.create([
    { tool_calls: [{ name: 'delegate_task', arguments: { goal: 'Check the shipping date' } }] },
    { text: 'Scheduled for Friday.', delay: 4 },
    { text: 'Scheduled for Friday.', delay: 4 },
    { text: 'The date is confirmed.' },
  ])
  world = w
  const app = await w.launch()
  await guard(w, app, 'worker-details', async () => {
    await sendPrompt(app, 'Check our shipping date')
    await app.waitFor("!!document.querySelector('[data-child-state=running]')", 'a running worker')
    const row = "document.querySelector('.portal-session-item[data-selected=true] .portal-session-open')"
    await app.waitFor(`!!${row}`, 'chat row')
    // The live mark spins inside its slot: at every phase of its turn the pointer over the row's title
    // reaches the row, not the mark.
    const reach = await app.eval<{ spins: number; missed: number }>(`(() => {
      const open = ${row}
      const box = open.getBoundingClientRect()
      const spins = document.getAnimations().filter(a => a.effect?.target?.closest?.('.portal-row-mark'))
      let missed = 0
      for (const phase of [0, 0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875]) {
        for (const spin of spins) {
          spin.pause()
          spin.currentTime = phase * Number(spin.effect.getTiming().duration)
        }
        for (const across of [0.25, 0.5, 0.75]) {
          if (!open.contains(document.elementFromPoint(box.x + box.width * across, box.y + box.height / 2))) missed++
        }
      }
      for (const spin of spins) spin.play()
      return { spins: spins.length, missed }
    })()`)
    expect(reach).toEqual({ spins: 1, missed: 0 })
    await app.eval(`${row}.focus()`)
    const tip = "document.querySelector('.portal-worker-details')"
    await app.waitFor(
      `${tip}?.innerText.includes('Check the shipping date')`,
      'worker details on keyboard focus',
      3200,
    )
    expect(await app.eval(`${row}.getAttribute('aria-describedby')===${tip}.id`)).toBe(true)
    await app.screenshot(join(w.dir, 'worker-details.png'))
    // A short viewport clips a task. Page keys belong to this list only while it overflows.
    const list = tip + ".querySelector('ul')"
    await app.eval(`${list}.style.maxHeight='24px'`)
    await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', key: 'PageDown' })
    await app.waitFor(`${list}.scrollTop>0`, 'page through worker details', 1200)
    await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', key: 'PageUp' })
    await app.waitFor(`${list}.scrollTop===0`, 'return to first worker', 1200)
    await app.press('Escape')
    await app.waitFor(`!${tip} && document.activeElement===${row}`, 'dismissed without leaving the chat row')
    const point = await app.eval<{ x: number; y: number }>(`(() => {
      const rect = ${row}.getBoundingClientRect()
      return {x:rect.x + rect.width/2, y:rect.y + rect.height/2}
    })()`)
    await app.page.call('Input.dispatchMouseEvent', { type: 'mouseMoved', ...point })
    await app.waitFor(`!!${tip}`, 'details on hover', 2400)
    await app.waitFor("!!document.querySelector('[data-child-state=succeeded]')", 'worker completed')
    await app.waitFor(`!${tip}`, 'no stale details after completion')
    expect(await app.eval(`document.activeElement===${row}`)).toBe(true)
  })
}, 120_000)

test('portal: retry a failed first archive page while the agent was folded', async () => {
  const w = await World.create([{ text: 'Current report.' }])
  world = w
  w.seed('Open report')
  const db = new Database(join(w.home, 'state.db'))
  try {
    db.run(
      "INSERT INTO sessions(id,title,source,started_at,archived) VALUES ('archived','Saved report','desktop',?,1)",
      [Math.floor(Date.now() / 1000) - 600],
    )
  } finally {
    db.close()
  }
  const app = await w.launch()
  const toggle = '.portal-agent-collapse'
  await guard(w, app, 'folded-archive', async () => {
    await app.waitFor(has('Open report'), 'open agent')
    await app.click(toggle)
    await app.waitFor('!' + has('Open report'), 'agent folded')
    await app.eval(`(() => {
      const send = WebSocket.prototype.send
      WebSocket.prototype.send = function (raw) {
        const frame = JSON.parse(raw)
        if (frame.method === 'sessions.list' && frame.params.archived) {
          WebSocket.prototype.send = send
          frame.params.profile = 'absent'
          window.archiveFailed = true
          return send.call(this, JSON.stringify(frame))
        }
        return send.call(this, raw)
      }
    })()`)
    await openMenu(app, "document.querySelector('button[aria-label=Filters]')", 'filters')
    await pick(app, 'menuitemcheckbox', 'Archived')
    await app.press('Escape')
    await app.waitFor(
      `window.archiveFailed && !!document.querySelector('${toggle}')`,
      'folded agent retains its disclosure',
    )
    await app.click(toggle)
    await app.waitFor(
      `document.querySelector('.session-search-more')?.innerText === 'Retry'`,
      'retry archive',
    )
    await app.click('.session-search-more')
    await app.waitFor(has('Saved report'), 'archived chat after retry')
  })
})

test('portal: Idle excludes unread chats and drafts, and Status puts them above newer idle chats', async () => {
  const w = await World.create([{ text: 'First reply.' }, { text: 'Second reply.' }, { text: 'Last reply.' }])
  world = w
  w.seed('Unread report')
  w.seed('Draft report')
  w.seed('Idle report')
  const app = await w.launch({ prefs: { 'hermes.desktop.sidebarSortKey': 'status' } })
  const reports = `[...document.querySelectorAll('.portal-session-item')]`
  const names = `${reports}.map(row=>row.querySelector('.portal-session-title')?.innerText).filter(text=>text?.endsWith(' report'))`
  const row = (title: string) => `${reports}.find(row=>row.innerText.includes('${title} report'))`
  await guard(w, app, 'single-status', async () => {
    await app.waitFor(`${names}.length===3`, 'three available chats')
    await openMenu(app, `${row('Unread')}.querySelector('.portal-row-action')`, 'one chat')
    await pick(app, 'menuitem', 'Mark as unread')
    await app.waitFor(`${row('Unread')}?.dataset.unread==='true'`, 'one unread chat')
    await app.eval(`${row('Draft')}.querySelector('.portal-session-open').click()`)
    await app.waitFor(has('Second reply.'), 'second chat')
    const editor = "document.querySelector('[data-pane-active=true] [data-composer-input]')"
    await app.eval(editor + '.focus()')
    await app.type('Later')
    await app.waitFor(editor + ".innerText.trim()==='Later'", 'saved draft')
    await app.waitFor(`${names}.join('/')==='Unread report/Draft report/Idle report'`, 'ranked statuses')
    await openMenu(app, "document.querySelector('button[aria-label=Filters]')", 'filter chats')
    // main's portal filter menu lists the live states in its own group, no submenu.
    await pick(app, 'menuitemcheckbox', 'Idle')
    await app.press('Escape')
    await app.waitFor(`${names}.join('/')==='Idle report'`, 'only idle chats')
  })
})

const chatCount = (group: string) =>
  `${group}?.querySelectorAll('.portal-session-item:not([data-active])').length`

test('portal: expanded agents share the available height and keep a selected chat past the fold', async () => {
  const w = await World.create([])
  world = w
  w.seed('An older note')
  const env = { HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home }
  expect(
    spawnSync(HERMES, ['profile', 'create', 'work'], {
      env: { ...process.env, ...env },
      cwd: w.dir,
      timeout: 60000,
    }).status,
  ).toBe(0)
  copyFileSync(join(w.home, 'state.db'), join(w.home, 'profiles', 'work', 'state.db'))
  for (const home of [w.home, join(w.home, 'profiles', 'work')]) {
    const db = new Database(join(home, 'state.db'))
    try {
      const insert = db.prepare("INSERT INTO sessions(id,title,source,started_at) VALUES (?,?,'desktop',?)")
      const now = Math.floor(Date.now() / 1000)
      for (let index = 0; index < 32; index++) insert.run('note-' + index, 'Letter ' + index, now - index - 1)
    } finally {
      db.close()
    }
  }
  const app = await w.launch({ env })
  await guard(w, app, 'agent-limits', async () => {
    const first = agentGroup('Hermes')
    const other = agentGroup('Work')
    const more = `${first}?.querySelector('.portal-session-more')`
    const less = `${first}?.querySelector('.portal-session-less')`
    const resize = (height: number) =>
      app.page.call('Emulation.setDeviceMetricsOverride', {
        width: 1280,
        height,
        deviceScaleFactor: 1,
        mobile: false,
      })
    await resize(650)
    await app.waitFor(
      `${chatCount(first)}===3 && ${chatCount(other)}===3 && !!${more}`,
      'baseline for both agents',
    )
    await resize(1320)
    await app.waitFor(`${chatCount(first)}>4 && ${chatCount(other)}>4`, 'both agents use the taller viewport')
    expect(await app.eval(`Math.abs(${chatCount(first)} - ${chatCount(other)})`)).toBeLessThanOrEqual(1)
    await app.screenshot(join(w.dir, 'two-agents.png'))
    await resize(650)
    await app.waitFor(`${chatCount(first)}===3 && ${chatCount(other)}===3`, 'back to three rows each')
    await app.eval(`${more}.click()`)
    await app.waitFor(`${chatCount(first)}===13 && ${less}?.innerText==='Show less'`, 'one step is ten chats')
    const note = `[...${first}.querySelectorAll('.portal-session-open')].find(button=>button.innerText==='Letter 8')`
    await app.eval(`${note}.click()`)
    await app.waitFor(`${note}?.closest('.portal-session-item')?.dataset.selected==='true'`, 'selected chat')
    await app.eval(`${less}.click()`)
    await app.waitFor(
      `${chatCount(first)}===4 && !!${note} && ${chatCount(other)}===3`,
      'selected chat kept under only its owner',
    )
    await app.eval(`${first}.querySelector('.portal-session-open').click()`)
    await app.waitFor(
      `${chatCount(first)}===3 && !${note}`,
      'Show less clears the previous selection after leaving it',
    )
  })
}, 120_000)

/** Hold only the chosen action and refuse it on demand. Other session reads go to the real profile. */
const holdAction = (method: 'sessions.delete' | 'sessions.update') => `(() => {
  const send = WebSocket.prototype.send
  window.pendingActions = []
  WebSocket.prototype.send = function(raw) {
    const frame = JSON.parse(raw)
    if (frame.method !== '${method}') return send.call(this, raw)
    window.pendingActions.push(() => this.dispatchEvent(new MessageEvent('message', {
      data: JSON.stringify({jsonrpc:'2.0', id:frame.id, error:{code:-32602,message:'Conflict',data:{kind:'conflict'}}})
    })))
  }
})()`

const pendingDialog = '!!document.querySelector(".app-dialog")'
const dialogTrigger = `[...document.querySelectorAll('.portal-row-action')].find(b => b.parentElement.innerText.includes('Review draft'))`

test('portal: delete confirmation honors focused Cancel and keeps one pending decision', async () => {
  const w = await World.create([{ text: 'A review draft.' }])
  world = w
  w.seed('Review draft')
  const app = await w.launch()
  await guard(w, app, 'confirm-focus', async () => {
    const ask = async () => {
      await openMenu(app, dialogTrigger, 'the stored review draft')
      await pick(app, 'menuitem', 'Delete')
      await app.waitFor('document.activeElement?.innerText.trim() === "Cancel"', 'focused Cancel')
    }
    await ask()
    await app.eval(holdAction('sessions.delete'))
    await app.press('Enter')
    await app.waitFor('!' + pendingDialog, 'cancel by keyboard')
    expect(await app.eval('window.pendingActions.length')).toBe(0)
    await ask()
    await app.press('Tab')
    await app.waitFor('document.activeElement?.innerText.trim() === "Delete"', 'focused Delete')
    await app.eval('(() => {const action=document.activeElement;action.click();action.click()})()')
    await app.waitFor('window.pendingActions.length > 0', 'delete request')
    await app.press('Escape')
    expect(await app.eval(pendingDialog)).toBe(true)
    expect(await app.eval('window.pendingActions.length')).toBe(1)
    await app.eval('window.pendingActions[0]()')
    await app.waitFor('!!document.querySelector(".app-dialog-error")', 'the refusal')
    await app.press('Escape')
    await app.waitFor('!' + pendingDialog, 'dismiss after refusal')
    await ask()
    expect(await app.eval('!!document.querySelector(".app-dialog-error")')).toBe(false)
    await app.press('Escape')
    expect(await app.eval('window.pendingActions.length')).toBe(1)
  })
}, 120_000)

test('portal: rename holds the draft through IME and Escape during submission', async () => {
  const w = await World.create([{ text: 'A review draft.' }])
  world = w
  w.seed('Review draft')
  const app = await w.launch()
  await guard(w, app, 'rename-ime', async () => {
    await openMenu(app, dialogTrigger, 'the stored review draft')
    await pick(app, 'menuitem', 'Rename…')
    await app.waitFor(
      'document.activeElement?.classList.contains("app-dialog-input") && document.activeElement.selectionEnd > 0',
      'the selected title',
    )
    await app.eval(holdAction('sessions.update'))
    await app.type('新しい名前')
    await app.eval(
      `document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',keyCode:229,bubbles:true,cancelable:true}))`,
    )
    expect(await app.eval('window.pendingActions.length')).toBe(0)
    await app.press('Enter')
    await app.waitFor('window.pendingActions.length > 0', 'rename request')
    await app.press('Escape')
    expect(await app.eval(pendingDialog)).toBe(true)
    await app.eval('window.pendingActions[0]()')
    await app.waitFor('!!document.querySelector(".app-dialog-error")', 'the rename refusal')
    expect(await app.eval('document.querySelector(".app-dialog-input").value')).toBe('新しい名前')
    expect(await app.eval('window.pendingActions.length')).toBe(1)
    await app.press('Escape')
    await app.waitFor('!' + pendingDialog, 'dismiss rename')
  })
}, 120_000)

test('portal: cancel a conversion in the rename field before dismissing its dialog', async () => {
  const w = await World.create([{ text: 'Stored.' }])
  world = w
  w.seed('Review draft')
  const app = await w.launch()
  await guard(w, app, 'candidate-cancel', async () => {
    await openMenu(app, dialogTrigger, 'the stored review draft')
    await pick(app, 'menuitem', 'Rename…')
    await app.waitFor(
      'document.activeElement?.classList.contains("app-dialog-input") && document.activeElement.selectionEnd > 0',
      'selected title',
    )
    await app.type('作業中')
    expect(await app.eval(candidateKeys('Escape'))).toEqual([true, true, true])
    expect(await app.eval(pendingDialog)).toBe(true)
    expect(await app.eval('document.activeElement.value')).toBe('作業中')
    await app.press('Escape')
    await app.waitFor('!' + pendingDialog, 'dismiss on ordinary Escape')
  })
}, 120_000)

test('portal: accepting a conversion leaves the message in the composer until ordinary Enter', async () => {
  const w = await World.create([{ text: 'Message received.' }], { aux: 'Key test' })
  world = w
  const app = await w.launch()
  await guard(w, app, 'candidate-enter', async () => {
    await app.waitFor('!!document.querySelector("[data-composer-input]")', 'the composer')
    await app.eval('document.querySelector("[data-composer-input]").focus()')
    await app.type('こんにちは')
    expect(await app.eval(candidateKeys('Enter'))).toEqual([true, true, true])
    expect(await app.eval('document.activeElement.textContent')).toBe('こんにちは')
    expect(w.requests()).toHaveLength(0)
    await app.press('Enter')
    await app.waitFor(has('Message received.'), 'one message')
    expect(w.requests().filter(r => r.body['stream'] === true)).toHaveLength(1)
  })
}, 120_000)
