import { Database } from 'bun:sqlite'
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

const group = (name: string) => `document.querySelector('.portal-agent-group[aria-label^="${name} "]')`
const add = (name: string) => `${group(name)}.querySelector('.portal-agent-card-action:has(.codicon-add)')`

test('portal: agent controls appear on hover or focus and reveal the new tab owner below the fold', async () => {
  const w = await World.create([])
  world = w
  w.seed('First notes')
  const db = new Database(join(w.home, 'state.db'))
  try {
    for (let index = 0; index < 8; index++)
      db.run("INSERT INTO sessions(id,title,source,started_at) VALUES (?,?,'desktop',?)", [
        'chat' + index,
        'Chat ' + index,
        Math.floor(Date.now() / 1000) - 200 - index,
      ])
  } finally {
    db.close()
  }
  const env = { HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home }
  expect(
    spawnSync(HERMES, ['profile', 'create', 'work'], {
      cwd: w.dir,
      env: { ...process.env, ...env },
      timeout: 60000,
    }).status,
  ).toBe(0)
  const app = await w.launch({ env })
  const row = "document.querySelector('.portal-chat-row:not([data-active])')"
  const count = "document.querySelectorAll('[data-pane-active=true] [role=tab]').length"
  const panel = "document.querySelector('.portal-chats-panel')"
  const within = `${group('Work')}.querySelector('.portal-agent-card').getBoundingClientRect().bottom<=${panel}.getBoundingClientRect().bottom`
  await guard(w, app, 'agent-controls', async () => {
    await app.waitFor(`!!${group('Work')} && !!${row}`, 'agents and chats')
    const point = await app.eval<{ x: number; y: number }>(
      `(() => { const r=${group('Hermes')}.querySelector('.portal-agent-card').getBoundingClientRect(); return {x:r.x+10,y:r.y+10} })()`,
    )
    await app.page.call('Input.dispatchMouseEvent', { type: 'mouseMoved', ...point })
    await app.waitFor(`getComputedStyle(${add('Hermes')}).opacity==='1'`, 'card actions visible on hover')
    await app.eval(`${row}.querySelector('.portal-chat-row-main').focus()`)
    await app.waitFor(
      `getComputedStyle(${row}.querySelector('.portal-chat-row-actions')).opacity==='1'`,
      'row menu visible with keyboard',
    )
    await app.press('Enter')
    await app.waitFor(`${row}.dataset.selected==='true' && ${count}===1`, 'one stored chat')
    await app.page.call('Emulation.setDeviceMetricsOverride', {
      width: 1280,
      height: 460,
      deviceScaleFactor: 1,
      mobile: false,
    })
    await app.waitFor(`!(${within})`, 'Work below the fold')
    await app.eval(`${add('Work')}.click()`)
    await app.waitFor(
      `${count}===2 && ${group('Work')}.getAttribute('aria-current')==='true' && ${within}`,
      'Work draft alongside the stored chat',
    )
    await app.waitFor("document.activeElement?.matches('[data-composer-input]')", 'new composer focused')
    await app.waitFor(
      `${group('Work')}.querySelector('.portal-agent-card-count').innerText==='No chats yet'`,
      'a provisional draft does not count as stored history',
    )
    await app.screenshot(join(w.dir, 'revealed-agent.png'))
    await app.eval(
      `${add('Hermes')}.dispatchEvent(new MouseEvent('click',{ctrlKey:true,bubbles:true,cancelable:true}))`,
    )
    await app.waitFor(
      `${count}===3 && ${group('Hermes')}.getAttribute('aria-current')==='true'`,
      'Ctrl click stacks even on a blank draft',
    )
    await app.eval(
      `${add('Work')}.dispatchEvent(new MouseEvent('click',{metaKey:true,bubbles:true,cancelable:true}))`,
    )
    await app.waitFor(
      `${count}===4 && ${group('Work')}.getAttribute('aria-current')==='true'`,
      'Cmd click stacks under its owner',
    )
    await app.eval(`${panel}.dispatchEvent(new WheelEvent('wheel',{deltaY:-100})); ${panel}.scrollTop=0`)
    await app.page.call('Emulation.setDeviceMetricsOverride', {
      width: 1280,
      height: 450,
      deviceScaleFactor: 1,
      mobile: false,
    })
    await app.eval(
      'new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))',
    )
    expect(await app.eval(`${panel}.scrollTop`)).toBe(0)
    await app.page.call('Emulation.setTouchEmulationEnabled', { enabled: true })
    await app.waitFor(`getComputedStyle(${add('Hermes')}).display==='none'`, 'touch controls')
    await app.eval(
      `${group('Hermes')}.querySelector('.portal-agent-card-action[aria-haspopup=menu]').focus()`,
    )
    await app.press('Enter')
    const item =
      "[...document.querySelectorAll('[role=menuitem]')].find(item=>item.innerText.trim()==='New chat with this agent')"
    await app.waitFor(`!!${item}`, 'agent new chat in the touch menu')
    await app.eval(`${item}.click()`)
    await app.waitFor(
      `${count}===4 && ${group('Hermes')}.getAttribute('aria-current')==='true'`,
      'plain action reuses a blank tab',
    )
  })
}, 120000)
