/** Selection, switches and the final call to the model all use the same profile. */
import { afterEach, expect, test } from 'bun:test'
import { appendFileSync, copyFileSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const addSkill = (home: string, note: string) => {
  const dir = join(home, 'skills', 'writing', 'trip-log')
  mkdirSync(dir, { recursive: true })
  writeFileSync(
    join(dir, 'SKILL.md'),
    `---\nname: trip-log\ndescription: Keep a travel log\n---\n\n${note}\n`,
  )
}

const switchState = async (app: AppWindow, name: string, enabled: boolean) => {
  const selector = `[role="switch"][aria-label="${name}"]`
  await app.waitFor(`!!document.querySelector('${selector}[aria-checked="${enabled}"]:enabled')`, selector)
  return selector
}

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: capabilities launch a skill in the selected agent and persist tool switches`, async () => {
    const w = await World.create([{ text: 'Trip saved.' }], { aux: 'Trip log' })
    world = w
    const other = join(w.home, 'profiles', 'scout')
    addSkill(w.home, 'Home agent instructions')
    addSkill(other, 'Scout skill instructions')
    for (const file of ['.env', 'config.yaml']) copyFileSync(join(w.home, file), join(other, file))
    // The gateway records the first secondary connection. Seed that flag to isolate capability writes.
    appendFileSync(join(w.home, 'config.yaml'), 'gateway:\n  multiplex_profiles: true\n')
    const own = readFileSync(join(w.home, 'config.yaml'), 'utf8')
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    let route = ''
    await guard(w, app, 'capabilities-' + shell, async () => {
      await app.eval('location.hash="#/capabilities?tab=skills"')
      await switchState(app, 'trip-log', true)
      await app.eval(
        `const select = document.querySelector('.cap-header select'); select.value = 'scout'; select.dispatchEvent(new Event('change', { bubbles: true }))`,
      )
      await app.waitFor("location.hash.includes('agentProfile=scout')", 'agent switch')
      await app.click(await switchState(app, 'trip-log', true))
      await switchState(app, 'trip-log', false)
      expect(readFileSync(join(other, 'config.yaml'), 'utf8')).toContain('trip-log')
      await app.eval(`document.querySelector('[role="tab"][aria-controls$="toolsets"]').focus()`)
      await app.press('Enter')
      await app.click(await switchState(app, 'terminal', true))
      await switchState(app, 'terminal', false)
      await app.eval(`document.querySelector('[role="tab"][aria-controls$="skills"]').focus()`)
      await app.press('Enter')
      await app.click(await switchState(app, 'trip-log', false))
      await switchState(app, 'trip-log', true)
      await app.eval("document.querySelector('.cap-search input').focus()")
      await app.type('travel log')
      await app.click('[data-skill="trip-log"] .cap-open')
      await app.waitFor(
        `document.querySelector('.cap-doc')?.innerText.includes('Scout skill instructions')`,
        'scoped preview',
      )
      await app.click('[role="dialog"] button:has(.codicon-comment-discussion)')
      await app.waitFor(
        `document.querySelector('[data-composer-input]')?.textContent === '/trip-log '`,
        'editable command',
      )
      expect(w.requests()).toHaveLength(0)
      await app.type('The long way home')
      await app.press('Enter')
      await app.waitFor(
        `document.querySelector('.response-text')?.innerText.includes('Trip saved.')`,
        'skill reply',
      )
      route = await app.eval<string>('location.hash')
      expect(route).toContain('profile=scout')
      const request = w.requests().find(item => item.body['tools'])?.body
      expect(JSON.stringify(request?.['messages'])).toContain('Scout skill instructions')
      expect(JSON.stringify(request?.['messages'])).not.toContain('Home agent instructions')
      expect(JSON.stringify(request?.['tools'])).not.toContain('"name":"terminal"')
      expect(readFileSync(join(w.home, 'config.yaml'), 'utf8')).toBe(own)
    })
    const next = await w.launch()
    await guard(w, next, 'skill-reopen-' + shell, async () => {
      await next.eval(`location.hash=${JSON.stringify(route)}`)
      await next.waitFor(
        `document.querySelector('.prompt-row')?.innerText.includes('/trip-log The long way home')`,
        'typed command restored',
      )
      expect(await next.text('.prompt-row')).not.toContain('Scout skill instructions')
      await next.eval('location.hash="#/capabilities?tab=toolsets"')
      await switchState(next, 'terminal', false)
      await next.eval('location.hash="#/capabilities?tab=toolsets&agentProfile=default"')
      await switchState(next, 'terminal', true)
      await next.eval('location.hash="#/capabilities?tab=skills&agentProfile=missing"')
      await next.waitFor(
        "!!document.querySelector('.cap-page [role=alert]') && !document.querySelector('.cap-grid')",
        'removed owner refused',
      )
    })
  }, 120_000)
}

const dialogButton = async (app: AppWindow, text: string) => {
  const match = `[...document.querySelectorAll('[role=dialog] button:enabled')].find(b=>b.innerText.trim()===${JSON.stringify(text)})`
  await app.waitFor(`!!(${match})`, text)
  await app.eval(`(${match}).click()`)
}

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: capabilities lock a skill, save a user edit and recover from a conflict`, async () => {
    const w = await World.create([])
    world = w
    addSkill(w.home, 'Original log.')
    const path = join(w.home, 'skills', 'writing', 'trip-log', 'SKILL.md')
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    const append = async (line: string) => {
      await dialogButton(app, 'Edit')
      await app.waitFor("document.activeElement?.classList.contains('cm-content')", 'editor focus')
      for (const type of ['rawKeyDown', 'keyUp']) {
        await app.page.call('Input.dispatchKeyEvent', {
          type,
          key: 'End',
          code: 'End',
          modifiers: 2,
          windowsVirtualKeyCode: 35,
        })
      }
      await app.type(line)
    }
    await guard(w, app, 'skill-edit-' + shell, async () => {
      await app.eval('location.hash="#/capabilities?tab=skills"')
      await switchState(app, 'trip-log', true)
      await app.click('[data-skill="trip-log"] .cap-open')
      await dialogButton(app, 'Lock')
      await app.waitFor("!!document.querySelector('[role=dialog] [aria-pressed=true]')", 'lock')
      await append('User edit.')
      await dialogButton(app, 'Save')
      await app.waitFor(
        "document.querySelector('.cap-doc')?.innerText.includes('User edit.')",
        'saved preview',
      )
      const own = readFileSync(path, 'utf8')
      expect(own).toContain('Original log.\nUser edit.')
      await append('My second edit.')
      writeFileSync(path, own + '\nIndependent change.')
      await dialogButton(app, 'Save')
      await app.waitFor("!!document.querySelector('[role=dialog] [role=alert]')", 'conflict')
      expect(await app.text('.cm-content')).toContain('My second edit.')
      expect(readFileSync(path, 'utf8')).toBe(own + '\nIndependent change.')
      await dialogButton(app, 'Discard changes')
      await app.waitFor(
        "document.querySelector('.cap-doc')?.innerText.includes('Independent change.')",
        'updated preview',
      )
      await dialogButton(app, 'Locked')
      await app.waitFor("!!document.querySelector('[role=dialog] [aria-pressed=false]')", 'unlock')
    })
  }, 120_000)
}

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: optional skill preview covers scripts, rejects changes and survives restart`, async () => {
    const w = await World.create([])
    world = w
    const optional = join(w.dir, 'optional')
    const folder = join(optional, 'writing', 'river-walk')
    const script = join(folder, 'scripts', 'notes.py')
    mkdirSync(join(folder, 'scripts'), { recursive: true })
    writeFileSync(
      join(folder, 'SKILL.md'),
      '---\nname: river-walk\ndescription: Record a hike\n---\nWrite down the weather.\n',
    )
    writeFileSync(script, "print('sunny')\n")
    appendFileSync(join(w.home, '.env'), `HERMES_OPTIONAL_SKILLS=${optional}\n`)
    const installed = join(w.home, 'skills', 'writing', 'river-walk', 'scripts', 'notes.py')
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    const offer = '[data-offer="official/writing/river-walk"] .cap-open'
    await guard(w, app, 'skill-hub-' + shell, async () => {
      await app.eval('location.hash="#/capabilities?tab=hub"')
      await app.waitFor(`!!document.querySelector('${offer}')`, 'available skill')
      await app.click(offer)
      await app.waitFor(
        "document.querySelector('.cap-doc')?.innerText.includes('Write down the weather.')",
        'preview',
      )
      expect(await app.eval("document.querySelector('[role=dialog]')?.textContent")).toContain(
        'scripts/notes.py',
      )
      writeFileSync(script, "print('rain')\n")
      await dialogButton(app, 'Install')
      await app.waitFor(
        "document.querySelector('[role=dialog] [role=alert]')?.innerText.includes('changed')",
        'stale skill preview',
      )
      await dialogButton(app, 'Retry')
      await app.waitFor("!document.querySelector('[role=dialog] [role=alert]')", 'refreshed')
      await dialogButton(app, 'Install')
      await switchState(app, 'river-walk', true)
      expect(readFileSync(installed, 'utf8')).toContain('rain')
    })
    const next = await w.launch()
    await guard(w, next, 'skill-hub-reopen-' + shell, async () => {
      await next.eval('location.hash="#/capabilities?tab=skills"')
      await switchState(next, 'river-walk', true)
      await next.click('[data-skill="river-walk"] .cap-open')
      await dialogButton(next, 'Uninstall')
      await dialogButton(next, 'Confirm')
      await next.waitFor(
        `!!document.querySelector('${offer}') && !document.querySelector('[data-skill="river-walk"]')`,
        'offer restored',
      )
      expect(readFileSync(join(w.home, 'skills', '.hub', 'lock.json'), 'utf8')).not.toContain('river-walk')
    })
  }, 120_000)
}
