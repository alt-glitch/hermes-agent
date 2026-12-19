/** A real ES module in a disposable local desktop home. Its contributions
 * and its private preference survive a restart, and an edit revokes consent. */
import { afterEach, expect, test } from 'bun:test'
import { copyFileSync, mkdirSync, renameSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

const code = `
import { atom, host, useValue, ListRow } from '@hermes/plugin-sdk'
import { useEffect } from 'react'
import { jsx } from 'react/jsx-runtime'
if ('hermes' in window) throw new Error('Preload visible in frame')
export default {
  id: 'trail', name:'Trail Notes',
  register(ctx) {
    const count=atom(ctx.storage.get('count',0))
    ctx.storage.set('starts',ctx.storage.get('starts',0)+1)
    ctx.registerMany([
      {area:'routes',id:'track',data:{path:'/track',label:'Show trail'},render: function Page(){
        const n=useValue(count)
        useEffect(()=>{ctx.storage.set('lastPage','trail '+n)},[n])
        return jsx('h1',{children:'Trail '+n})
      }},
      {area:'palette',id:'increment',data:{label:'Record walk',run(){
        count.set(count.get()+1)
        ctx.storage.set('count',count.get())
      }}},
      {area:'statusBar.right',id:'visits',render:function Chip(){
        const n=useValue(count)
        useEffect(()=>{ctx.storage.set('lastChip',n)},[n])
        return jsx('span',{children:'Walks '+n})
      }}
    ])
    ctx.registerSettingsPage({
      id:'visits',title:'Trail settings',render:function Settings(){
        useEffect(()=>{ctx.storage.set('opened',true)},[])
        return jsx(ListRow,{title:'Gateway',description:useValue(host.state.gateway)})
      }
    })
  }
}
`

const saved = `window.hermes.invoke("prefs.read").then(({values})=>JSON.parse(values["hermes.desktop.plugin.values.v1/trail"]??"null"))`
const row = '[data-desktop-plugin="trail"]'
const action = async (app: AppWindow, name: string) => {
  const find = `[...document.querySelectorAll('button:enabled')].find(button=>button.innerText.trim()===${JSON.stringify(name)}&&button.offsetWidth)`
  await app.waitFor(`!!(${find})`, name)
  await app.eval(`(${find}).click()`)
}
const palette = async (app: AppWindow, name: string) => {
  const chord = { key: 'k', code: 'KeyK', windowsVirtualKeyCode: 75, modifiers: 2 }
  await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...chord })
  await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...chord })
  await app.waitFor(
    `document.activeElement===document.querySelector('[role=dialog] [role=combobox]')`,
    'palette focused',
  )
  await app.type(name)
  await app.waitFor(
    `document.querySelector('[role=option][aria-selected=true]')?.innerText.startsWith(${JSON.stringify(name)})`,
    'plugin palette row',
  )
  await app.press('Enter')
}
/** Close a desktop plugin's detail (the palette and the Market's cards sit under it). */
const closeDetail = async (app: AppWindow) => {
  if (await app.eval<boolean>("!!document.querySelector('[role=dialog]')")) await app.press('Escape')
  await app.waitFor("!document.querySelector('[role=dialog]')", 'detail closed')
}
/** Open a desktop plugin's card on the Market page (its detail holds the review and the actions). */
const detail = async (app: AppWindow, target = row) => {
  await closeDetail(app)
  await app.waitFor(`!!document.querySelector('${target}')`, 'local plugin')
  await app.click(`${target} button[aria-haspopup=dialog]`)
  await app.waitFor("!!document.querySelector('[role=dialog]')", 'plugin detail')
}
/** The Market's Plugins tab under its Installed filter (every desktop plugin is a card there), then the detail. */
const inventory = async (app: AppWindow, target = row) => {
  await closeDetail(app)
  await app.eval('location.hash="#/capabilities?tab=plugins"')
  const item = `[...document.querySelectorAll('[data-catalog-toolbar] [data-slot="segmented-control"] button')].find(b=>b.innerText.trim().startsWith('Installed'))`
  await app.waitFor(`!!(${item})`, 'Installed filter')
  await app.eval(`(${item}).getAttribute('aria-pressed')==='true' || (${item}).click()`)
  await detail(app, target)
}
let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

test(`portal: desktop plugin registers isolated live views only after review, restores and disables on edit`, async () => {
  const w = await World.create([])
  world = w
  const folder = join(w.home, 'desktop-plugins', 'trail')
  mkdirSync(folder, { recursive: true })
  const file = join(folder, 'plugin.js')
  writeFileSync(file, code)
  const app = await w.launch()
  await guard(w, app, 'desktop-plugin-portal', async () => {
    await inventory(app)
    expect(await app.eval(saved)).toBe(null)
    await action(app, 'Review code')
    expect(await app.text('[role=dialog] pre')).toContain('Show trail')
    writeFileSync(file, code + '\n// updated')
    await action(app, 'Enable this version')
    await app.waitFor(
      `document.querySelector('[role=dialog] [role=alert]')?.innerText.includes('changed')`,
      'stale consent',
    )
    expect(await app.eval(saved)).toBe(null)
    await app.press('Escape')
    await app.waitFor(`!document.querySelector('[role=dialog]')`, 'close review')
    await detail(app)
    await action(app, 'Review code')
    await action(app, 'Enable this version')
    await app.waitFor(`${saved}.then(value=>value?.lastChip===0)`, 'live status contribution')
    expect(await app.eval(`document.querySelector('iframe[title=trail]').getAttribute('sandbox')`)).toBe(
      'allow-scripts',
    )
    await action(app, 'Record walk')
    await app.waitFor(`${saved}.then(value=>value?.lastChip===1)`, 'status updated from command')
    await action(app, 'Show trail')
    await app.waitFor(`${saved}.then(value=>value?.lastPage==='trail 1')`, 'page mounted')
    expect(await app.eval('location.hash')).toBe('#/plugins/trail/track')
    await action(app, 'Trail settings')
    await app.waitFor(`${saved}.then(value=>value?.opened)`, 'settings contribution')
    expect(await app.eval(`${saved}.then(value=>value?.starts)`)).toBe(1)
    await inventory(app)
    await app.waitFor(`!!document.querySelector('[data-view=visits] iframe')`, 'chip restored')
  })
  const next = await w.launch()
  await guard(w, next, 'desktop-plugin-restart-portal', async () => {
    await inventory(next)
    await next.waitFor(`${saved}.then(value=>value?.starts===2)`, 'persisted consent')
    await action(next, 'Record walk')
    await next.waitFor(`${saved}.then(value=>value?.lastChip===2)`, 'saved state')
    await closeDetail(next)
    await palette(next, 'Show trail')
    await next.waitFor(`${saved}.then(value=>value?.lastPage==='trail 2')`, 'page launched via palette')
    await inventory(next)
    writeFileSync(file, code + '\n// edited again')
    await action(next, 'Reload desktop plugins')
    await next.waitFor(
      `document.querySelector('${row}').innerText.includes('changed') && !document.querySelector('iframe[title=trail]')`,
      'revoked',
    )
    expect(await next.eval(`${saved}.then(value=>value?.starts)`)).toBe(2)
    await action(next, 'Disable')
    await next.waitFor(
      `document.querySelector('${row}').innerText.includes('disabled')`,
      'explicitly disabled',
    )
    writeFileSync(
      file,
      `export default {id:'trail',name:'Trail Notes',async register(ctx){
        ctx.register({area:'statusBar.right',id:'pending',render:()=>null})
        ctx.storage.set('count', 999)
        ctx.onDispose(()=>{throw new Error('Bad cleanup')})
        await new Promise(resolve=>{
          ctx.addEventListener(window,ctx.source,resolve,{once:true})
          ctx.setTimeout(()=>window.dispatchEvent(new Event('plugin:trail')),0)
        })
        throw new Error('Failed after registration')
      }}`,
    )
    await closeDetail(next)
    await palette(next, 'Reload desktop plugins')
    await next.waitFor(`document.body.innerText.includes('Desktop plugins reloaded')`, 'reloaded')
    await detail(next)
    await action(next, 'Review code')
    await next.waitFor(
      `document.querySelector('[role=dialog] pre')?.textContent.includes('Failed after registration')`,
      'reviewed broken module',
    )
    await action(next, 'Enable this version')
    await next.waitFor(
      `document.querySelector('${row}').innerText.includes('Failed after registration') && !document.querySelector('iframe[title=trail]')`,
      'failed registration rolled back',
    )
    expect(await next.eval(`${saved}.then(value=>value?.count)`)).toBe(2)
  })
}, 120_000)

test('desktop plugin SDK template offers a working palette command and settings page', async () => {
  const w = await World.create([])
  world = w
  const folder = join(w.home, 'desktop-plugins', 'my-plugin')
  mkdirSync(folder, { recursive: true })
  copyFileSync(
    join(import.meta.dir, '../../../../../skills/autonomous-ai-agents/hermes-agent/templates/plugin.js'),
    join(folder, 'plugin.js'),
  )
  const app = await w.launch()
  await guard(w, app, 'desktop-plugin-template', async () => {
    const target = '[data-desktop-plugin="my-plugin"]'
    await inventory(app, target)
    await action(app, 'Review code')
    await action(app, 'Enable this version')
    await app.waitFor(
      `document.querySelector('${target}').innerText.includes('Walk journal')`,
      'loaded the actual author template',
    )
    await closeDetail(app)
    await palette(app, 'Record walk')
    await app.waitFor(
      `window.hermes.invoke("prefs.read").then(({values})=>JSON.parse(values["hermes.desktop.plugin.values.v1/my-plugin"]??"null")?.count===1)`,
      'saved a walk',
    )
    await detail(app, target)
    await action(app, 'Walk preferences')
    await app.waitFor(
      `location.hash==='#/plugins/my-plugin/settings' && !!document.querySelector('[data-extension=my-plugin][data-view=settings] iframe')`,
      'template settings',
    )
    expect(await app.eval(`document.querySelector('iframe[title="my-plugin"]').contentDocument===null`)).toBe(
      true,
    )
  })
}, 120_000)

test('desktop plugin folder changes retire stale views without restarting unaffected modules', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'desktop-plugin-watches', async () => {
    await app.eval('location.hash="#/capabilities?tab=plugins"')
    await app.waitFor(
      "!!document.querySelector('[data-catalog-toolbar]') && !document.querySelector('[data-desktop-plugin]')",
      'empty inventory',
    )
    const folder = join(w.home, 'desktop-plugins', 'trail')
    const file = join(folder, 'plugin.js')
    mkdirSync(folder, { recursive: true })
    writeFileSync(file, code)
    await inventory(app)
    await action(app, 'Review code')
    await action(app, 'Enable this version')
    await app.waitFor(`${saved}.then(value=>value?.lastChip===0)`, 'loaded first plugin')
    const other = join(w.home, 'desktop-plugins', 'companion')
    mkdirSync(other)
    writeFileSync(join(other, 'plugin.js'), "export default {id:'companion',register(){}}")
    await app.waitFor(
      `document.querySelector('[data-desktop-plugin=companion]')?.innerText.includes('disabled')`,
      'discovered new plugin without running its code',
    )
    await action(app, 'Record walk')
    await app.waitFor(`${saved}.then(value=>value?.lastChip===1)`, 'original instance remains active')
    expect(await app.eval(`${saved}.then(value=>value?.starts)`)).toBe(1)
    const replacement = join(folder, 'temp.js')
    writeFileSync(replacement, code + '\n// unreviewed')
    renameSync(replacement, file)
    await app.waitFor(
      `document.querySelector('${row}').innerText.includes('changed') && !document.querySelector('iframe[title=trail]')`,
      'replacement save revoked active code',
    )
    renameSync(folder, join(w.home, 'detached'))
    await app.waitFor(`!document.querySelector('${row}')`, 'removed folder disappeared')
    expect(await app.eval(`${saved}.then(value=>value?.starts)`)).toBe(1)
  })
}, 120_000)

test('desktop plugin uninstall retires commands and requires a fresh review after restore', async () => {
  const w = await World.create([])
  world = w
  const folder = join(w.home, 'desktop-plugins', 'trail')
  mkdirSync(folder, { recursive: true })
  writeFileSync(join(folder, 'plugin.js'), code)
  const app = await w.launch({ entry: join(import.meta.dir, 'fixture', 'plugin-trash.mjs') })
  await guard(w, app, 'desktop-plugin-trash', async () => {
    await inventory(app)
    await action(app, 'Review code')
    await action(app, 'Enable this version')
    await app.waitFor(`${saved}.then(value=>value?.lastChip===0)`, 'plugin started')
    await action(app, 'Uninstall desktop plugin')
    await app.waitFor(
      `!document.querySelector('${row}') && !document.querySelector('iframe[title=trail]')`,
      'uninstalled and stopped',
    )
    await app.waitFor(
      `window.hermes.invoke('prefs.read').then(({values})=>!values["hermes.desktop.plugin.approved.v1/trail"])`,
      'consent retired',
    )
    renameSync(join(w.home, 'Trash'), folder)
    await app.waitFor(
      `document.querySelector('${row}')?.innerText.includes('disabled')`,
      'restored plugin requires a fresh review',
    )
    expect(await app.eval(`${saved}.then(value=>value?.starts)`)).toBe(1)
    expect(await app.eval(`!!document.querySelector('iframe[title=trail]')`)).toBe(false)
  })
}, 120_000)

/** main's published desktop half of an agent plugin (hermes-official-plugins@b108680 elevenlabs-sound-effects
 * `desktop/plugin.js`, MIT, built against main's SDK) in an upgraded home's desktop-plugins folder. It named-imports
 * TRANSCRIPT_DIRECTIVE_AREA, Button, Codicon and DropdownMenu* and calls ctx.onEvent: before this SDK had them the
 * module failed to link and the row showed as failed. Now it loads; its palette commands run and degrade the way
 * main's code does on a Desktop without the workspace and tool-media seams (a warning toast; the settings
 * command opens Settings). */
test(`portal: main's published elevenlabs-sound-effects desktop half loads and its commands run`, async () => {
  const w = await World.create([])
  world = w
  const folder = join(w.home, 'desktop-plugins', 'elevenlabs-sound-effects')
  mkdirSync(folder, { recursive: true })
  copyFileSync(
    join(import.meta.dir, 'fixture', 'elevenlabs-sound-effects.plugin.js.txt'),
    join(folder, 'plugin.js'),
  )
  const target = '[data-desktop-plugin="elevenlabs-sound-effects"]'
  const app = await w.launch()
  await guard(w, app, 'desktop-plugin-main-half', async () => {
    await inventory(app, target)
    await action(app, 'Review code')
    await action(app, 'Enable this version')
    await app.waitFor(
      `!!document.querySelector('iframe[title="elevenlabs-sound-effects"]') && !document.querySelector('${target}').innerText.includes('failed')`,
      'main plugin active',
    )
    await palette(app, 'ElevenLabs: open sound library')
    await app.waitFor(
      `document.body.innerText.includes('Update Hermes Desktop to open the sound library.')`,
      'degraded like an older Desktop',
    )
    await palette(app, 'ElevenLabs Sound Effects: settings')
    await app.waitFor(`location.hash.startsWith('#/settings')`, 'settings opened')
  })
})
