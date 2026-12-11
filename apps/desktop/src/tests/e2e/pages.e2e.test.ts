/**
 * The overlay pages that write to the backend, in the real app against the real backend, in both
 * shells. Scheduled jobs: create one, see it listed, pause it, run it (the backend's answer is
 * shown in main's words), restart the app and find what the backend has, delete it. Profiles:
 * create one, rename it, make it the default, delete it; each step checked on disk.
 */

import { afterEach, test } from 'bun:test'
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { until, World, type AppWindow } from './world'

const SHELL_KEY = 'hermes.desktop.agentShell.v1'
const SHELLS = ['portal', 'classic'] as const

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const prefs = (shell: string) => (shell === 'classic' ? { [SHELL_KEY]: 'false' } : {})
const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`
const json = (value: string): string => JSON.stringify(value)
/** A row or card of the page names `text` (the outcome line may still quote it). */
const listed = (text: string): string =>
  `[...document.querySelectorAll('.panel-row-title, .routines-card h2, .agent-directory-name')].some(e => e.textContent === ${JSON.stringify(text)})`

/** The first element matching `selector` whose text is `text` (a JS expression). */
const byText = (selector: string, text: string): string =>
  `[...document.querySelectorAll(${json(selector)})].find(e => e.textContent.trim() === ${json(text)})`

const clickText = async (window: AppWindow, selector: string, text: string): Promise<void> => {
  await window.waitFor(`!!(${byText(selector, text)})`, `${text}`)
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
const openMenu = async (window: AppWindow, trigger: string, what: string, context = false): Promise<void> => {
  await window.waitFor(`!!(${trigger})`, what)
  if (context) {
    await window.eval(
      `(() => { const el = ${trigger}; const r = el.getBoundingClientRect(); el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, clientX: r.x + 10, clientY: r.y + 10, button: 2 })) })()`,
    )
  } else {
    await window.eval(`(${trigger}).focus()`)
    await window.press('Enter')
  }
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

for (const shell of SHELLS) {
  test(`pages: ${shell}: a scheduled job is created, paused, run, kept across a restart and deleted`, async () => {
    const w = await World.create([{ text: 'unused' }])
    world = w
    const name = `Nightly digest ${shell}`
    const first = await w.launch({ prefs: prefs(shell) })
    await guard(w, first, `cron-${shell}`, async () => {
      await first.eval('location.hash = "#/cron"')
      // Create: classic's "+" at the list's end, portal's New routine.
      if (shell === 'classic') {
        await first.waitFor(`!!document.querySelector('.panel-add[aria-label="New cron"]')`, 'New cron')
        await first.click('.panel-add[aria-label="New cron"]')
      } else await clickText(first, '.routines-new', 'New routine')
      await fill(first, `document.querySelector('.cron-form input')`, name, 'the name field')
      await fill(first, `document.querySelector('.cron-form textarea')`, 'Summarize the day.', 'the prompt')
      await first.click('.cron-form .app-dialog-button[data-variant="primary"]')
      await first.waitFor(`!document.querySelector('.cron-form')`, 'the editor to close')
      await first.waitFor(has(name), 'the new job in the list')
      await until(async () => jobsFile(w).includes(name) || null, 15_000, 'the job in cron/jobs.json')

      // Pause: the pill says paused once the server has it.
      await clickText(first, '.panel-action', 'Pause')
      await first.waitFor(`!!${byText('.panel-pill', 'paused')}`, 'the paused pill')
      await outcome(first, shell === 'classic' ? 'Cron paused' : 'Routine paused')

      // A paused job is refused by the backend, in its words, under main's title.
      await clickText(first, '.panel-action', 'Trigger now')
      await outcome(first, shell === 'classic' ? 'Failed to trigger cron job' : 'Failed to trigger routine')
      await outcome(first, 'resume it before running')
    })

    const second = await w.launch({ prefs: prefs(shell) })
    await guard(w, second, `cron-restart-${shell}`, async () => {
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
      console.log(`${shell} run now (resumed): ${said}`)
      // Delete from the row's menu (classic) or the card's Delete (portal), then confirm.
      if (shell === 'classic') {
        const kebab = `[...document.querySelectorAll('.panel-row')].find(r => r.querySelector('.panel-row-title')?.textContent === ${json(name)})?.querySelector('.panel-row-kebab')`
        await openMenu(second, kebab, 'the job row')
        await pickItem(second, 'Delete')
      } else {
        await second.waitFor(`!!document.querySelector('.routines-card [aria-label="Delete"]')`, 'Delete')
        await second.click('.routines-card [aria-label="Delete"]')
      }
      await clickText(second, '.app-dialog-button[data-variant="danger"]', 'Delete')
      await second.waitFor(`!(${listed(name)})`, 'the job gone from the page')
      await until(
        async () => (!jobsFile(w).includes(name) ? true : null),
        15_000,
        'the job gone from jobs.json',
      )
    })
  }, 240_000)

  test(`pages: ${shell}: a profile is created, renamed, made the default and deleted`, async () => {
    const w = await World.create([{ text: 'unused' }])
    world = w
    const window = await w.launch({ prefs: prefs(shell) })
    const profiles = join(w.home, 'profiles')
    await guard(w, window, `profiles-${shell}`, async () => {
      await window.eval('location.hash = "#/profiles"')
      if (shell === 'classic') {
        await window.waitFor(
          `!!document.querySelector('.panel-add[aria-label="New profile"]')`,
          'New profile',
        )
        await window.click('.panel-add[aria-label="New profile"]')
      } else await clickText(window, '.agent-directory-button', 'Create agent')
      await fill(window, `document.querySelector('.profile-form input')`, 'scout', 'the name field')
      await window.click('.profile-form .app-dialog-button[data-variant="primary"]')
      await window.waitFor(`!document.querySelector('.profile-form')`, 'the dialog to close')
      await window.waitFor(has('scout'), 'the new profile listed')
      await until(async () => existsSync(join(profiles, 'scout')) || null, 15_000, 'profiles/scout on disk')

      const menuOf = (label: string): string =>
        shell === 'classic'
          ? `[...document.querySelectorAll('.panel-row')].find(r => r.querySelector('.panel-row-title')?.textContent === ${json(label)})?.querySelector('.panel-row-kebab')`
          : `[...document.querySelectorAll('.agent-directory-agent')].find(c => c.innerText.includes(${json(label)}))`

      await openMenu(window, menuOf('scout'), 'the scout profile', shell === 'portal')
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

      await openMenu(window, menuOf('ranger'), 'the ranger profile', shell === 'portal')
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

      await openMenu(window, menuOf('ranger'), 'the ranger profile', shell === 'portal')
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
}
