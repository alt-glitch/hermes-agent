import { Database } from 'bun:sqlite'
import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { once } from 'node:events'
import { copyFileSync } from 'node:fs'
import { join } from 'node:path'
import { guard } from './conversation.e2e.test'
import { HERMES, World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const drag = (target: string, event: string) =>
  `${target}.dispatchEvent(new DragEvent('${event}',{bubbles:true,cancelable:true,dataTransfer:window.transfer}))`

const row = (name: string) =>
  `[...document.querySelectorAll('.portal-agent-group .portal-session-item')].find(row=>row.innerText.includes('${name}'))`

test('portal: pin a stored chat by its row or tab, then order pins across agents and restart', async () => {
  const w = await World.create([])
  world = w
  w.seed('Primary notes')
  const env = { HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home }
  expect(
    spawnSync(HERMES, ['profile', 'create', 'work'], {
      cwd: w.dir,
      env: { ...process.env, ...env },
      timeout: 60000,
    }).status,
  ).toBe(0)
  const work = join(w.home, 'profiles', 'work')
  for (const file of ['state.db', 'config.yaml', '.env']) copyFileSync(join(w.home, file), join(work, file))
  const db = new Database(join(work, 'state.db'))
  try {
    db.run("UPDATE sessions SET title='Other notes'")
  } finally {
    db.close()
  }
  const first = await w.launch({ env })
  const tab = "document.querySelector('[data-pane-active] [role=tab][aria-selected=true]')"
  const target = "document.querySelector('[data-session-pin-drop]')"
  const pinned = `[...document.querySelectorAll('[data-session-pin-drop] .portal-session-item')]`
  const titles = `${pinned}.map(row=>row.querySelector('.portal-session-title').innerText).join(',')`
  const start = async (source: string) => {
    await first.eval('window.transfer = new DataTransfer(); true')
    await first.eval(drag(source, 'dragstart'))
  }
  const drop = async () => {
    await first.eval(drag(target, 'dragover'))
    await first.eval(drag(target, 'drop'))
  }
  await guard(w, first, 'pin-drag', async () => {
    await first.waitFor(`!!${row('Primary notes')} && !!${row('Other notes')}`, 'both owner rows')
    await start(tab)
    expect(await first.eval(`!!${target}`)).toBe(false)
    await first.eval(drag(tab, 'dragend'))
    await start(row('Other notes'))
    await first.waitFor(`!!${target}`, 'empty pinned drop zone')
    await first.screenshot(join(w.dir, 'pin-drop.png'))
    await first.eval('window.transfer = new DataTransfer(); true')
    await drop()
    await first.eval(drag(row('Other notes'), 'dragend'))
    await first.waitFor(`!${target} && !!${row('Other notes')}`, 'unrelated drag refused')
    await start(row('Other notes'))
    await first.waitFor(`!!${target}`, 'pin the second profile')
    await drop()
    await first.waitFor(
      `${titles}==='Other notes' && !!${row('Primary notes')} && !${row('Other notes')}`,
      'only the other chat is pinned',
    )
    await first.eval(`${row('Primary notes')}.querySelector('.portal-session-open').click()`)
    await first.waitFor(`${tab}?.innerText.includes('Primary notes')`, 'stored tab')
    await start(tab)
    await drop()
    await first.waitFor(`${pinned}.length===2`, 'both pinned')
    const before = await first.eval<string>(titles)
    const reversed = before.split(',').toReversed().join(',')
    await first.eval(
      `${pinned}[1].querySelector('.portal-session-open').dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowUp',altKey:true,bubbles:true,cancelable:true}))`,
    )
    await first.waitFor(`${titles}===${JSON.stringify(reversed)}`, 'Alt up reorders pins')
    await start(`${pinned}[0]`)
    await first.eval(drag(`${pinned}[1]`, 'dragover'))
    await first.eval(drag(`${pinned}[1]`, 'drop'))
    await first.waitFor(`${titles}===${JSON.stringify(before)}`, 'drag reorder')
    await first.eval(
      `${pinned}[0].dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowDown',altKey:true,bubbles:true,cancelable:true}))`,
    )
    await first.waitFor(`${titles}===${JSON.stringify(reversed)}`, 'Alt down reorders pins')
    if (!first.process) throw new Error('missing Electron process')
    const exited = once(first.process, 'exit')
    await first.eval("window.hermes.send('app.quit')")
    expect((await exited)[0]).toBe(0)
    const again = await w.launch({ env })
    await guard(w, again, 'pin-restart', async () => {
      await again.waitFor(
        `${titles}===${JSON.stringify(reversed)}`,
        'the owner-specific order survives restart',
      )
      await again.screenshot(join(w.dir, 'pins.png'))
    })
  })
}, 120_000)
