/**
 * Portal pages that write to the backend, in the real app. Scheduled jobs:
 * create one, see it listed, pause it, run it (the backend's answer is
 * shown in main's words), restart the app and find what the backend has, delete it. Profiles:
 * create one, rename it, make it the default, delete it; each step checked on disk.
 */

import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { once } from 'node:events'
import { copyFileSync, existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { field as wireField, isJsonArray, parseJson } from '@hermes/wire'
import { guard, sendPrompt } from './conversation.e2e.test'
import { HERMES, until, World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`
const json = (value: string): string => JSON.stringify(value)
/** A row or card of the page names `text` (the outcome line may still quote it). */
const listed = (text: string): string =>
  `[...document.querySelectorAll('.panel-row-title, .routines-card h2, .agent-directory-card-name')].some(e => e.textContent === ${JSON.stringify(text)})`

/** The first element matching `selector` whose text is `text` (a JS expression). */
const byText = (selector: string, text: string): string =>
  `[...document.querySelectorAll(${json(selector)})].find(e => e.textContent.trim() === ${json(text)})`

const clickText = async (window: AppWindow, selector: string, text: string): Promise<void> => {
  await window.waitFor(`!!(${byText(selector, text)})`, text)
  await window.eval(`(${byText(selector, text)}).click()`)
}

/** Focus a field (a JS expression) and type into it as a person would. */
const fill = async (window: AppWindow, field: string, text: string, what: string): Promise<void> => {
  await window.waitFor(`!!(${field})`, what)
  await window.eval(`(${field}).focus()`)
  await window.eval(`(${field}).select?.()`)
  await window.type(text)
}

/** Radix opens a dropdown from the keyboard, a context menu from a right click. */
const menuOf = (label: string): string =>
  `[...document.querySelectorAll('.agent-directory-card')].find(c => c.innerText.includes(${json(label)}))`

const openMenu = async (window: AppWindow, trigger: string, what: string): Promise<void> => {
  await window.waitFor(`!!(${trigger})`, what)
  await window.eval(
    `(() => { const el = ${trigger}; const r = el.getBoundingClientRect(); el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, clientX: r.x + 10, clientY: r.y + 10, button: 2 })) })()`,
  )
  await window.waitFor(`!!document.querySelector('[role="menu"]')`, `the menu of ${what}`)
}

const pickItem = (window: AppWindow, text: string): Promise<void> =>
  clickText(window, '[role="menuitem"]', text)

/** The page's outcome line once it says `text`. */
const outcome = (window: AppWindow, text: string): Promise<string> =>
  window.waitFor<string>(
    `(t => t?.includes(${json(text)}) && t)(document.querySelector('.panel-outcome[role="status"]')?.textContent)`,
    `the outcome ${text}`,
  )

/** The scheduled jobs file the backend keeps (`cron/jobs.json`), as text. */
const jobsFile = (w: World): string => {
  const path = join(w.home, 'cron', 'jobs.json')
  return existsSync(path) ? readFileSync(path, 'utf8') : ''
}

test(`pages: portal: a scheduled job is created, paused, run, kept across a restart and deleted`, async () => {
  const w = await World.create([{ text: 'unused' }])
  world = w
  const name = `Nightly digest portal`
  const first = await w.launch()
  await guard(w, first, `cron-portal`, async () => {
    await first.eval('location.hash = "#/cron"')

    await clickText(first, '.routines-new', 'New routine')
    await fill(first, `document.querySelector('.cron-form input')`, name, 'the name field')
    await fill(first, `document.querySelector('.cron-form textarea')`, 'Summarize the day.', 'the prompt')
    await first.click('.cron-form .app-dialog-button[data-variant="primary"]')
    await first.waitFor(`!document.querySelector('.cron-form')`, 'the editor to close')
    await first.waitFor(has(name), 'the new job in the list')
    await until(async () => jobsFile(w).includes(name) || null, 15_000, 'the job in cron/jobs.json')

    // Pause: the pill says paused once the server has it.
    await clickText(first, '.panel-action', 'Pause')
    await first.waitFor(`!!${byText('.panel-pill', 'paused')}`, 'the paused pill')
    await outcome(first, 'Routine paused')

    // A paused job is refused by the backend, in its words, under main's title.
    await clickText(first, '.panel-action', 'Trigger now')
    await outcome(first, 'Failed to trigger routine')
    await outcome(first, 'resume it before running')
  })

  const second = await w.launch()
  await guard(w, second, `cron-restart-portal`, async () => {
    await second.eval('location.hash = "#/cron"')
    await second.waitFor(has(name), 'the job after a restart')
    await second.waitFor(`!!${byText('.panel-pill', 'paused')}`, 'still paused after a restart')
    // Resumed, a run now goes to the home's scheduler; the page shows what the backend answered.
    await clickText(second, '.panel-action', 'Resume')
    await second.waitFor(`!!${byText('.panel-pill', 'scheduled')}`, 'the scheduled pill')
    await clickText(second, '.panel-action', 'Trigger now')
    const said = await second.waitFor<string>(
      `(t => /Failed to trigger|triggered/.test(t ?? '') && !/resume it/.test(t ?? '') && t)(document.querySelector('.panel-outcome')?.textContent)`,
      'the run outcome',
    )
    expect(said).toContain('Routine triggered')

    await second.waitFor(`!!document.querySelector('.routines-card [aria-label="Delete"]')`, 'Delete')
    await second.click('.routines-card [aria-label="Delete"]')
    await clickText(second, '.app-dialog-button[data-variant="danger"]', 'Delete')
    await second.waitFor(`!(${listed(name)})`, 'the job gone from the page')
    await until(
      async () => (!jobsFile(w).includes(name) ? true : null),
      15_000,
      'the job gone from jobs.json',
    )
  })
}, 240_000)

const activeDraft = (name: string) =>
  `!!document.querySelector('.portal-agent-group[aria-label^=${name}] .portal-chat-row-draft')`

test('portal: reusing an agent name does not bring back a retired chat, project or gateway', async () => {
  const w = await World.create([{ text: 'Reply to a new owner.' }])
  world = w
  w.seed('Original private thread')
  const env = { HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home }
  for (const args of [
    ['profile', 'create', 'scout', '--clone'],
    ['--profile', 'scout', 'project', 'create', 'Private notes', join(w.home, 'profiles', 'scout')],
  ]) {
    const created = spawnSync(HERMES, args, {
      env: { ...process.env, ...env },
      cwd: w.dir,
      timeout: 60_000,
    })
    expect(created.status).toBe(0)
  }
  copyFileSync(join(w.home, 'state.db'), join(w.home, 'profiles', 'scout', 'state.db'))
  const app = await w.launch({ env })
  const scout = '.portal-agent-group[aria-label^=Scout]'
  const group = `document.querySelector('${scout}')`
  const oldThread = `${group}?.innerText.includes('Original private thread')`
  const oldProject = `${group}?.innerText.includes('Private notes')`
  await guard(w, app, 'retired-agent', async () => {
    await app.waitFor(`${oldThread} && ${oldProject}`, 'the original agent with a chat and project')
    await app.click(scout + ' .portal-session-open')
    await app.waitFor(`${group}?.querySelector('[aria-current=page]')!==null`, 'selected owner')
    await app.eval('location.hash = "#/profiles"')
    await openMenu(app, menuOf('scout'), 'the scout profile')
    await pickItem(app, 'Rename…')
    await fill(app, "document.querySelector('.profile-form input')", 'ranger', 'the new name field')
    await app.click('.profile-form .app-dialog-button[data-variant="primary"]')
    await app.waitFor(`!document.querySelector('.profile-form') && ${has('ranger')}`, 'renamed')
    await clickText(app, '.agent-directory-header button', 'Create agent')
    await fill(app, "document.querySelector('.profile-form input')", 'scout', 'new agent with former name')
    await app.click('.profile-form .app-dialog-button[data-variant="primary"]')
    await app.waitFor(`!document.querySelector('.profile-form') && ${has('scout')}`, 'new agent created')
    await app.press('Escape')
    await app.waitFor(`!!${group}`, 'new agent in the roster')
    expect(await app.eval(oldThread)).toBe(false)
    expect(await app.eval(oldProject)).toBe(false)
    await app.waitFor(
      "document.querySelector('.portal-agent-group[aria-label^=Ranger]')?.innerText.includes('Original private thread')",
      'original chat under its new name',
    )
  })
}, 120_000)

test('portal: an unsent draft follows a renamed agent across restart', async () => {
  const w = await World.create([])
  world = w
  const env = { HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home }
  const created = spawnSync(HERMES, ['profile', 'create', 'scout', '--clone'], {
    env: { ...process.env, ...env },
    cwd: w.dir,
    timeout: 60_000,
  })
  expect(created.status).toBe(0)
  const first = await w.launch({ env })
  const box = '[data-pane-active=true] [data-composer-input]'
  const pending = `document.querySelector('${box}')?.textContent==='Unsent for scout'`
  await guard(w, first, 'agent-rename-draft', async () => {
    const start = '.portal-agent-group[aria-label^=Scout] .portal-agent-new'
    await first.waitFor(`!!document.querySelector('${start}')`, 'agent new chat')
    await first.click(start)
    await first.waitFor(activeDraft('Scout'), 'scout draft')
    await first.eval(`document.querySelector('${box}').focus()`)
    await first.type('Unsent for scout')
    await first.waitFor(pending, 'unsent draft')
    await first.eval('location.hash = "#/profiles"')
    await openMenu(first, menuOf('scout'), 'the scout profile')
    await pickItem(first, 'Rename…')
    await fill(first, "document.querySelector('.profile-form input')", 'ranger', 'the new name field')
    await first.click('.profile-form .app-dialog-button[data-variant="primary"]')
    await first.waitFor(`!document.querySelector('.profile-form') && ${has('ranger')}`, 'renamed')
    await first.press('Escape')
    await first.waitFor(`${activeDraft('Ranger')} && ${pending}`, 'draft belongs to ranger')
    if (!first.process) throw new Error('Missing Electron process')
    const exited = once(first.process, 'exit')
    await first.eval("window.hermes.send('app.quit')")
    expect((await exited)[0]).toBe(0)
  })
  const second = await w.launch({ env })
  await guard(w, second, 'agent-rename-restored', async () => {
    await second.waitFor(`${activeDraft('Ranger')} && ${pending}`, 'restored draft belongs to ranger')
    await second.screenshot(join(w.dir, 'agent-rename-restored.png'))
  })
}, 120_000)

test(`pages: portal: a profile is created, renamed, made the default and deleted`, async () => {
  const w = await World.create([{ text: 'unused' }])
  world = w
  const window = await w.launch()
  const profiles = join(w.home, 'profiles')
  const hosted = (name: string) =>
    until(
      async () => {
        const endpoint = join(profiles, name, 'rpc', 'endpoint.json')
        if (!existsSync(endpoint)) return null
        const state = parseJson(readFileSync(join(w.home, 'gateway_state.json'), 'utf8'))
        const names = wireField(state, 'served_profiles')
        if (!isJsonArray(names) || !names.includes(name)) return null
        const peer = parseJson(readFileSync(endpoint, 'utf8'))
        return wireField(wireField(peer, 'process'), 'pid') === w.backendPid() || null
      },
      15_000,
      'the host serving ' + name,
    )
  await guard(w, window, `profiles-portal`, async () => {
    await window.eval('location.hash = "#/profiles"')
    await clickText(window, '.agent-directory-header button', 'Create agent')
    await fill(window, `document.querySelector('.profile-form input')`, 'scout', 'the name field')
    await window.click('.profile-form .app-dialog-button[data-variant="primary"]')
    await window.waitFor(`!document.querySelector('.profile-form')`, 'the dialog to close')
    await window.waitFor(has('scout'), 'the new profile listed')
    await until(async () => existsSync(join(profiles, 'scout')) || null, 15_000, 'profiles/scout on disk')

    await hosted('scout')
    await openMenu(window, menuOf('scout'), 'the scout profile')
    await pickItem(window, 'Rename…')
    await fill(window, `document.querySelector('.profile-form input')`, 'ranger', 'the new name field')
    await window.click('.profile-form .app-dialog-button[data-variant="primary"]')
    await window.waitFor(`!document.querySelector('.profile-form')`, 'the rename dialog to close')
    await window.waitFor(has('ranger'), 'the renamed profile listed')
    await until(
      async () => (existsSync(join(profiles, 'ranger')) && !existsSync(join(profiles, 'scout'))) || null,
      15_000,
      'profiles/ranger on disk, scout gone',
    )

    await hosted('ranger')
    await openMenu(window, menuOf('ranger'), 'the ranger profile')
    await pickItem(window, 'Set as default')
    await outcome(window, 'ranger is now the default')
    await until(
      async () => {
        const sticky = join(w.home, 'active_profile')
        return existsSync(sticky) && readFileSync(sticky, 'utf8').trim() === 'ranger' ? true : null
      },
      15_000,
      'active_profile naming ranger',
    )

    await openMenu(window, menuOf('ranger'), 'the ranger profile')
    await pickItem(window, 'Delete')
    await clickText(window, '.app-dialog-button[data-variant="danger"]', 'Delete')
    await window.waitFor(`!(${listed('ranger')})`, 'the profile gone from the page')
    await until(
      async () => (!existsSync(join(profiles, 'ranger')) ? true : null),
      15_000,
      'profiles/ranger gone',
    )
  })
}, 240_000)

test('pages: portal: account sharing resets on each create and keeps rotating logins with their owner', async () => {
  const w = await World.create([{ text: 'unused' }])
  world = w
  const auth = join(w.home, 'auth.json')
  const original = JSON.stringify({
    version: 1,
    providers: {},
    credential_pool: {
      openrouter: [{ id: 'static', auth_type: 'api_key', access_token: 'test-reusable', request_count: 7 }],
      anthropic: [{ id: 'subscription', auth_type: 'oauth', refresh_token: 'test-rotating' }],
    },
  })
  writeFileSync(auth, original)
  const window = await w.launch()
  await guard(w, window, 'profile-accounts-portal', async () => {
    await window.eval('location.hash = "#/profiles"')
    const checkbox = '.profile-form input[name="share_auth"]'
    const empty = '.profile-form input[name="no_skills"]'
    for (const name of ['snapshot', 'shared']) {
      await clickText(window, '.agent-directory-header button', 'Create agent')
      await fill(window, `document.querySelector('.profile-form input[name="name"]')`, name, 'the name field')
      await window.waitFor(`document.querySelector('${checkbox}')?.checked`, 'sharing on by default')
      await window.waitFor(
        `document.querySelector('${empty}')?.checked === false`,
        'bundled skills by default',
      )
      await window.waitFor(has('API keys are copied either way'), 'the credential scope')
      expect(await window.eval(`${has('test-reusable')} || ${has('test-rotating')}`)).toBe(false)
      if (name === 'snapshot') {
        await window.click(empty)
        await window.click(checkbox)
        await window.waitFor(`!document.querySelector('${checkbox}').checked`, 'sharing off')
        await window.screenshot(join(w.dir, 'profile-sharing-portal.png'))
      }
      await window.click('.profile-form .app-dialog-button[data-variant="primary"]')
      await window.waitFor(`!document.querySelector('.profile-form')`, 'the create dialog to close')
      await window.waitFor(listed(name), 'the agent in the directory')
      const profile = join(w.home, 'profiles', name)
      expect(existsSync(join(profile, '.no-bundled-skills'))).toBe(name === 'snapshot')
      expect(readFileSync(join(profile, '.env'), 'utf8')).toContain('sk-fake-key-for-tests')
      const destination = join(profile, 'auth.json')
      if (name === 'snapshot') {
        const copy = readFileSync(destination, 'utf8')
        expect(copy).toContain('test-reusable')
        expect(copy).not.toContain('test-rotating')
      } else expect(existsSync(destination)).toBe(false)
      expect(readFileSync(auth, 'utf8')).toBe(original)
    }
  })
}, 180_000)

test('portal: a plugin-owned profile keeps its roster and opens the selected chat after release', async () => {
  const w = await World.create([{ text: 'Only in the selected chat.' }])
  world = w
  w.seed('Inventory remains visible')
  const env = { HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home }
  const created = spawnSync(HERMES, ['profile', 'create', 'scout', '--clone'], {
    env: { ...process.env, ...env },
    cwd: w.dir,
    timeout: 60000,
  })
  expect(created.status).toBe(0)
  const home = join(w.home, 'profiles', 'scout')
  copyFileSync(join(w.home, 'state.db'), join(home, 'state.db'))
  const markers = join(w.home, 'profiles_run_elsewhere')
  mkdirSync(markers, { recursive: true })
  const marker = join(markers, 'scout.json')
  writeFileSync(marker, JSON.stringify({ plugin: 'Lab Sandbox' }))
  const app = await w.launch({ env })
  const agent = '.portal-agent-group[aria-label^=Scout]'
  const row = agent + ' .portal-session-open'
  const active = '[data-pane-active=true]'
  await guard(w, app, 'marked-agent', async () => {
    await app.waitFor(
      `document.querySelector('${agent}')?.innerText.includes('Inventory remains visible')`,
      'passive chat listing',
    )
    expect(existsSync(join(home, 'rpc'))).toBe(false)
    await app.click(row)
    await app.waitFor(
      `document.querySelector('${active}')?.innerText.includes('Lab Sandbox')`,
      'the plugin that owns this profile',
    )
    expect(await app.eval(`!!document.querySelector('${active} [data-composer-input]')`)).toBe(false)
    expect(await app.eval(`document.querySelectorAll('[data-status-item="context-usage"]').length`)).toBe(0)
    expect(existsSync(join(home, 'rpc'))).toBe(false)
    expect(await app.eval(has('profiles_run_elsewhere'))).toBe(false)
    expect(app.page.logs.filter(line => line.includes('uncaught: BackendUnavailable'))).toEqual([])
    expect(
      await app.eval(
        "[...document.querySelectorAll('[data-slot=portal-status-bar-chip]')].some(e=>e.innerText.includes('Retry'))",
      ),
    ).toBe(false)
    await app.screenshot(join(w.dir, 'marked-profile.png'))
    renameSync(marker, join(w.dir, 'released.json'))
    await clickText(app, active + ' button', 'Retry')
    await app.waitFor(
      `document.querySelector('${active}')?.innerText.includes('Only in the selected chat.')`,
      'the newly released profile',
      20000,
    )
    await app.waitFor(`!!document.querySelector('${active} [data-composer-input]')`, 'the active composer')
    expect(existsSync(join(home, 'rpc'))).toBe(true)
    expect(await app.eval(has('Lab Sandbox'))).toBe(false)
  })
}, 120000)

test('portal: Start blank chat follows the saved agent without sending a different draft', async () => {
  const w = await World.create([{ text: 'Research confirms.' }])
  world = w
  const made = spawnSync(HERMES, ['profile', 'create', 'research', '--clone'], {
    env: { ...process.env, HERMES_HOME: w.home },
    cwd: w.home,
    timeout: 60_000,
  })
  expect(made.status).toBe(0)
  writeFileSync(join(w.home, 'profiles', 'research', 'profile.yaml'), 'display_name: Research Analyst\n')
  const app = await w.launch()
  await guard(w, app, 'blank-chat-default', async () => {
    const input = "document.querySelector('[data-pane-active=true] [data-composer-input]')"
    await fill(app, input, 'Hold this draft', 'original composer')
    await app.eval('location.hash = "#/profiles"')
    await openMenu(app, menuOf('Research Analyst'), 'research agent')
    await pickItem(app, 'Set as default')
    await outcome(app, 'Research Analyst is now the default')
    await app.press('Escape')
    await app.waitFor(`${input}?.textContent === 'Hold this draft'`, 'original draft')
    const picker = "document.querySelector('.portal-new-session-picker')"
    await app.eval(`${picker}.focus()`)
    await app.press('Enter')
    const blank =
      "[...document.querySelectorAll('.new-chat-option')].find(item => item.innerText.includes('Start blank chat'))"
    await app.waitFor(`!!(${blank})`, 'blank chat action')
    await app.screenshot(join(w.dir, 'agent-picker.png'))
    await app.eval(`(${blank}).focus()`)
    await app.press('Enter')
    await app.waitFor("!document.querySelector('[role=listbox]')", 'the picker to close')
    await app.waitFor(activeDraft('Research'), 'saved default agent owns new draft')
    expect(await app.eval(`${input}.textContent`)).toBe('')
    expect(await app.eval(`${picker}.getAttribute('aria-label')`)).toContain('Research Analyst')
    await sendPrompt(app, 'Check the sources')
    await app.waitFor("location.hash.includes('profile=research')", 'research session')
    await app.waitFor(has('Research confirms.'), 'agent replies')
    expect(await app.eval("document.querySelector('.thread-agent-name')?.textContent")).toBe(
      'Research Analyst',
    )
    await app.click('.portal-tab')
    await app.waitFor(
      `${input}?.textContent === 'Hold this draft' && ${activeDraft('Hermes')}`,
      'original unsent draft',
    )
  })
}, 120_000)

test('portal: a saved Desktop default wins on upgrade and a newer choice leaves the existing draft alone', async () => {
  const w = await World.create([])
  world = w
  const env = { HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home }
  const created = spawnSync(HERMES, ['profile', 'create', 'scout', '--clone'], {
    env: { ...process.env, ...env },
    cwd: w.dir,
    timeout: 60000,
  })
  expect(created.status).toBe(0)
  mkdirSync(w.userData, { recursive: true })
  const file = join(w.userData, 'active-profile.json')
  const legacy = {
    profile: 'default',
    defaultRoute: { connectionId: null, profile: 'scout' },
    other: { kept: true },
  }
  writeFileSync(file, JSON.stringify(legacy))
  const app = await w.launch({ env })
  const input = "document.querySelector('[data-pane-active=true] [data-composer-input]')"
  await guard(w, app, 'desktop-default-upgrade', async () => {
    await app.waitFor("!!document.querySelector('.portal-agent-group[aria-label^=Scout]')", 'named agent')
    expect(await app.eval(activeDraft('Scout'))).toBe(true)
    await fill(app, input, 'Private to scout', 'initial agent draft')
    await app.eval('location.hash = "#/profiles"')
    await openMenu(app, menuOf('Hermes'), 'root agent')
    await pickItem(app, 'Set as default')
    await outcome(app, 'Hermes is now the default')
    expect(
      await app.eval(`window.hermes.invoke('profile.changeDefault',{
      target:{gateway:'local',generation:999999},change:{kind:'choose',profile:'scout'}
    }).then(()=>false,()=>true)`),
    ).toBe(true)
    expect(JSON.parse(readFileSync(file, 'utf8'))).toEqual({
      ...legacy,
      defaultRoute: { connectionId: 'local', profile: 'default' },
    })
    await app.press('Escape')
    await app.waitFor(
      `${activeDraft('Scout')} && ${input}?.textContent==='Private to scout'`,
      'current draft retained by scout',
    )
    if (!app.process) throw new Error('Missing Electron process')
    const exited = once(app.process, 'exit')
    // The window may close before it answers the evaluation that asked it to quit; the exit code is the result.
    void app.eval("window.hermes.send('app.quit')").catch(() => undefined)
    expect((await exited)[0]).toBe(0)
  })
  const next = await w.launch({ env })
  await guard(w, next, 'desktop-default-restart', async () => {
    await next.waitFor(
      `${activeDraft('Scout')} && ${input}?.textContent==='Private to scout'`,
      'restored draft retained by scout',
    )
    await next.eval("document.querySelector('.portal-new-session-picker').focus()")
    await next.press('Enter')
    const blank =
      "[...document.querySelectorAll('.new-chat-option')].find(item=>item.innerText.includes('Start blank chat'))"
    await next.waitFor(`!!(${blank})`, 'blank chat entry')
    await next.eval(`(${blank}).focus()`)
    await next.press('Enter')
    await next.waitFor(
      `${activeDraft('Hermes')} && ${input}?.textContent===''`,
      'newer default owns fresh draft',
    )
  })
}, 120_000)

test('portal: a deleted startup profile does not block launch or return on name reuse', async () => {
  const w = await World.create([])
  world = w
  mkdirSync(w.userData, { recursive: true })
  const file = join(w.userData, 'active-profile.json')
  writeFileSync(
    file,
    JSON.stringify({ profile: 'gone', defaultRoute: { connectionId: null, profile: 'gone' }, other: 12 }),
  )
  const app = await w.launch()
  await guard(w, app, 'deleted-default', async () => {
    await app.waitFor("!!document.querySelector('[data-composer-input],.boot-failure')", 'launch result')
    expect(await app.eval(activeDraft('Hermes'))).toBe(true)
    expect(JSON.parse(readFileSync(file, 'utf8'))).toEqual({
      profile: 'default',
      defaultRoute: null,
      other: 12,
    })
    await app.eval('location.hash = "#/profiles"')
    await clickText(app, '.agent-directory-header button', 'Create agent')
    await fill(app, "document.querySelector('.profile-form input')", 'gone', 'previous name')
    await app.click('.profile-form .app-dialog-button[data-variant="primary"]')
    await app.waitFor(
      `!document.querySelector('.profile-form') && ${has('gone')}`,
      'new agent with a reused name',
    )
    expect(await app.eval(`(${menuOf('gone')}).innerText.includes('Default')`)).toBe(false)
  })
}, 120_000)
