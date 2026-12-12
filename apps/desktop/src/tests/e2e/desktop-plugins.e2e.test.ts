/** A real ES module in a disposable local desktop home. Its contributions
 * and its private preference survive a restart, and an edit revokes consent. */
import { afterEach, expect, test } from 'bun:test'
import { mkdirSync, writeFileSync } from 'node:fs'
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
      id:'preferences',title:'Trail settings',render:function Settings(){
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
const inventory = async (app: AppWindow) => {
  await app.eval('location.hash="#/capabilities?tab=plugins"')
  await app.waitFor(`!!document.querySelector('${row}')`, 'local plugin')
  await app.eval(`document.querySelector('${row}').closest('details').open=true`)
}
let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: desktop plugin registers isolated live views only after review, restores and disables on edit`, async () => {
    const w = await World.create([])
    world = w
    const folder = join(w.home, 'desktop-plugins', 'trail')
    mkdirSync(folder, { recursive: true })
    const file = join(folder, 'plugin.js')
    writeFileSync(file, code)
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, app, 'desktop-plugin-' + shell, async () => {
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
    await guard(w, next, 'desktop-plugin-restart-' + shell, async () => {
      await inventory(next)
      await next.waitFor(`${saved}.then(value=>value?.starts===2)`, 'persisted consent')
      await action(next, 'Record walk')
      await next.waitFor(`${saved}.then(value=>value?.lastChip===2)`, 'saved state')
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
    })
  }, 120_000)
}
