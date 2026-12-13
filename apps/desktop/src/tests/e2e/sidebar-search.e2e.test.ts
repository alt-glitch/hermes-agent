import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { HERMES, World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

test('portal: agent search includes names, chats and groups and reports only settled empty results', async () => {
  const w = await World.create([])
  world = w
  w.seed('Orange trees')
  // Search matches a chat's folder too (as on main), and the seeded chat's folder is this world's
  // home under DESKTOP_UI_TEST_TMP: the second agent's name must not occur in that path, or the
  // Hermes chat matches the agent search (as `work` does under /home/dev/workspaces).
  expect(w.home.toLowerCase()).not.toContain('studio')
  const env = { HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home }
  expect(
    spawnSync(HERMES, ['profile', 'create', 'studio'], {
      env: { ...process.env, ...env },
      cwd: w.dir,
      timeout: 60_000,
    }).status,
  ).toBe(0)
  const app = await w.launch({ env })
  const names = "Array.from(document.querySelectorAll('.portal-agent-card-name'), el=>el.innerText).join(',')"
  const input = "document.querySelector('.portal-chat-search input')"
  const empty = "document.querySelector('.portal-sidebar-empty[role=status]')"
  const machine = "document.querySelector('.portal-machine-group')"
  const search = async (text: string) => {
    await app.eval(`${input}.select()`)
    await app.type(text)
  }
  await guard(w, app, 'agent-search', async () => {
    await app.waitFor(`${names}==='Hermes,Studio'`, 'agents loaded')
    await app.click('[data-open-chat-search]')
    await app.waitFor(`${input}?.matches(':focus')`, 'search focused')
    await search('  sTuDiO ')
    await app.waitFor(
      `${names}==='Studio' && document.querySelector('.portal-agent-card-count')?.innerText==='No chats yet'`,
      'agent name without chats',
    )
    await search('HermEs')
    await app.waitFor(`${names}==='Hermes' && !${empty}`, 'display name')
    await search('default')
    await app.waitFor(
      `${names}==='Hermes' && document.querySelector('.portal-chat-row-title')?.innerText.includes('Orange trees')`,
      'chat by profile',
    )
    await app.eval(`(() => {
      const send = WebSocket.prototype.send
      WebSocket.prototype.send = function (raw) {
        const frame = JSON.parse(raw)
        if (frame.method === 'sessions.query' && frame.params.profile === 'studio' && frame.params.text === 'Orchids') {
          WebSocket.prototype.send = send
          frame.params.profile = 'absent'
          window.failStudio = () => send.call(this, JSON.stringify(frame))
          return
        }
        return send.call(this, raw)
      }
    })()`)
    await search('Orchids')
    await app.waitFor('!!window.failStudio', 'one outstanding profile')
    expect(await app.eval(`!!${empty}`)).toBe(false)
    await app.eval('window.failStudio()')
    await app.waitFor(
      "document.querySelector('.session-search-more')?.innerText === 'Retry'",
      'retry a failed search',
    )
    expect(await app.eval(`!!${empty}`)).toBe(false)
    await app.click('.session-search-more')
    await app.waitFor(`${empty}?.innerText==='No chats match “Orchids”.' && !${machine}`, 'empty after retry')
    await app.screenshot(join(w.dir, 'empty-search.png'))
    await search('Orange')
    await app.waitFor(`${names}==='Hermes' && !${empty}`, 'chat hit clears the note')
    await app.press('Escape')
    await app.waitFor(`${names}==='Hermes,Studio' && !${empty}`, 'clearing restores the agents')
    await app.press('Escape')
    await app.waitFor("!!document.querySelector('.group-create')", 'group creation shortcut')
    await app.click('.group-create')
    await app.waitFor("!!document.querySelector('.group-choice input[value=studio]')", 'choose members')
    await app.eval("document.querySelector('.group-editor input[name=name]').focus()")
    await app.type('Greenhouse')
    await app.click('.group-choice input[value=default]')
    await app.click('.group-choice input[value=studio]')
    await app.click('.group-editor button[type=submit]')
    const group = "document.querySelector('.group-row')?.innerText.includes('Greenhouse')"
    await app.waitFor(group, 'new room')
    await app.click('[data-open-chat-search]')
    await app.waitFor(`${input}?.matches(':focus')`, 'search group chats')
    await search('Greenh')
    await app.waitFor(
      `${group} && !${machine} && !!document.querySelector('.portal-chats-section[aria-busy=false]')`,
      'only the matching room remains',
    )
    expect(await app.eval(`!!${empty}`)).toBe(false)
    await search('Studio')
    await app.waitFor(`${group} && ${names}==='Studio' && !!${machine}`, 'group by member and matching agent')
  })
}, 120_000)
