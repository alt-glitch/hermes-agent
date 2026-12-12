/** Same stored ID on two profiles. A detached chat must start on the selected one. */
import { Database } from 'bun:sqlite'
import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { copyFileSync } from 'node:fs'
import { join } from 'node:path'
import { guard } from './conversation.e2e.test'
import { AppWindow, HERMES, Page, until, World } from './world'

let world: World | undefined
afterEach(() => world?.close())

test('portal: modifier clicks preserve the active draft and open a window on the selected owner', async () => {
  const w = await World.create([{ text: 'Primary answer.' }])
  world = w
  w.seed('Primary notes')
  const env = { HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home }
  expect(
    spawnSync(HERMES, ['profile', 'create', 'work'], {
      env: { ...process.env, ...env },
      cwd: w.dir,
      timeout: 60_000,
    }).status,
  ).toBe(0)
  const work = join(w.home, 'profiles', 'work')
  for (const file of ['state.db', 'config.yaml', '.env']) copyFileSync(join(w.home, file), join(work, file))
  const db = new Database(join(work, 'state.db'))
  try {
    db.run("UPDATE sessions SET title='Other notes'")
    db.run("UPDATE messages SET content='Other answer.' WHERE role='assistant'")
  } finally {
    db.close()
  }
  const app = await w.launch({ env })
  const tab = '[data-pane-active] [role=tab]'
  const count = `document.querySelectorAll('${tab}').length`
  const row =
    "[...document.querySelectorAll('.portal-chat-row-main')].find(button=>button.innerText.includes('Other notes'))"
  const click = (mods: string) =>
    app.eval(`${row}.dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true,${mods}}))`)
  const answer = "document.querySelector('.thread-scroll')?.innerText.includes('Other answer.')"
  await guard(w, app, 'chat-popout', async () => {
    await app.waitFor(`!!${row} && ${count}===1`, 'both profiles')
    await app.eval("document.querySelector('[data-composer-input]').focus()")
    await app.type('My unsent text')
    await click('ctrlKey:true')
    await app.waitFor(`${count}===2 && ${answer}`, 'Ctrl click opens a tab for the selected owner')
    await app.eval(
      "[...document.querySelectorAll('.portal-chat-row-main')].find(button=>button.innerText.includes('Primary notes')).focus()",
    )
    await app.press('Enter', 2)
    await app.waitFor(
      `${count}===3 && document.querySelector('.thread-scroll')?.innerText.includes('Primary answer.')`,
      'Ctrl+Enter retains both same-id chats in separate tabs',
    )
    await app.click('[role="tab"][aria-label="My unsent text"]')
    const draft = "document.querySelector('[data-composer-input]')?.textContent==='My unsent text'"
    await app.waitFor(draft, 'unsent draft still available')
    const existing = new Set((await AppWindow.targets(app.port)).map(page => page.webSocketDebuggerUrl))
    await click('metaKey:true,shiftKey:true')
    const target = await until(
      async () =>
        (await AppWindow.targets(app.port)).find(
          page => page.type === 'page' && !existing.has(page.webSocketDebuggerUrl),
        ),
      15000,
      'modified click opens a session window',
    )
    const other = new AppWindow(await Page.open(target.webSocketDebuggerUrl, target.url), app.port)
    try {
      await other.waitFor(
        `window.hermes?.boot.window.profile==='work' && ${answer}`,
        'detached window shows the work transcript',
      )
      expect(await other.eval("!!document.querySelector('.portal-rail,.portal-chats-panel')")).toBe(false)
      expect(await app.eval(draft)).toBe(true)
      await other.waitFor(
        "document.querySelector('.thread-scroll')?.clientWidth>240 && document.querySelector('.thread-scroll')?.clientHeight>120",
        'detached transcript has a visible viewport',
      )
      await other.screenshot(join(w.dir, 'owner-window.png'))
      expect(
        await app.eval(
          `window.hermes.invoke('window.openSession',{sessionId:'other',profile:'work',target:{gateway:'local',generation:99999999}}).then(()=>false,reason=>String(reason).includes('gateway'))`,
        ),
      ).toBe(true)
      await click('ctrlKey:true,shiftKey:true')
      expect(
        (await AppWindow.targets(app.port)).filter(
          page => page.type === 'page' && !existing.has(page.webSocketDebuggerUrl),
        ),
      ).toHaveLength(1)
    } finally {
      other.page.close()
    }
  })
}, 120_000)
