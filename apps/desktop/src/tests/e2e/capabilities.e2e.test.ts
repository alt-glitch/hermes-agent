/** Selection, switches and the final call to the model all use the same profile. */
import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { appendFileSync, copyFileSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { HERMES, World, type AppWindow } from './world'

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

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: skill bulk changes exclude used and essential skills and persist per profile`, async () => {
    const w = await World.create([])
    world = w
    addSkill(w.home, 'Notebook.')
    for (const name of ['unused-notes', 'hermes-agent']) {
      const folder = join(w.home, 'skills', 'autonomous-ai-agents', name)
      mkdirSync(folder, { recursive: true })
      writeFileSync(join(folder, 'SKILL.md'), `---\nname: ${name}\ndescription: travel\n---\nTake notes.\n`)
    }
    writeFileSync(join(w.home, 'skills', '.usage.json'), '{"trip-log":{"use_count":2,"view_count":1}}')
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, app, 'skill-bulk-' + shell, async () => {
      await app.eval('location.hash="#/capabilities?tab=skills"')
      await switchState(app, 'trip-log', true)
      await app.waitFor(
        `document.querySelector('[data-skill="trip-log"]')?.innerText.includes('used 3×')`,
        'usage count',
      )
      await app.eval("document.querySelector('.cap-search input').focus()")
      await app.type('travel')
      await app.waitFor(
        `!!document.querySelector('[data-skill="hermes-agent"] [role=switch][aria-checked=true]:disabled')`,
        'protected manual',
      )
      await app.eval(
        `[...document.querySelectorAll('.cap-filters button')].find(b=>b.innerText.trim()==='Disable unused').click()`,
      )
      await switchState(app, 'unused-notes', false)
      await switchState(app, 'trip-log', true)
      expect(readFileSync(join(w.home, 'config.yaml'), 'utf8')).not.toContain('hermes-agent')
    })
    const next = await w.launch()
    await guard(w, next, 'skill-bulk-reopen-' + shell, async () => {
      await next.eval('location.hash="#/capabilities?tab=skills"')
      await switchState(next, 'unused-notes', false)
      await switchState(next, 'trip-log', true)
      await next.eval(
        `[...document.querySelectorAll('.cap-filters button')].find(b=>b.innerText.trim()==='Enable all').click()`,
      )
      await switchState(next, 'unused-notes', true)
      await next.eval('location.hash="#/capabilities?tab=toolsets"')
      await switchState(next, 'terminal', true)
      await next.click('[data-toolset="terminal"] .cap-open')
      await next.waitFor("!!document.querySelector('[role=dialog] code')", 'tool list')
      expect(await next.eval("!!document.querySelector('[data-toolset=discord]')")).toBe(false)
    })
  }, 120_000)
}

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: Skill Hub search ranks the profile index, pages and previews official results`, async () => {
    const w = await World.create([])
    world = w
    const optional = join(w.dir, 'optional')
    const folder = join(optional, 'writing', 'notes-walk')
    mkdirSync(folder, { recursive: true })
    writeFileSync(
      join(folder, 'SKILL.md'),
      '---\nname: notes-walk\ndescription: Outdoor notes\n---\nCheck the weather.\n',
    )
    appendFileSync(join(w.home, '.env'), `HERMES_OPTIONAL_SKILLS=${optional}\n`)
    const cache = join(w.home, 'skills', '.hub', 'index-cache')
    mkdirSync(cache, { recursive: true })
    const skills = Array.from({ length: 12 }, (_, i) => ({
      source: 'github',
      name: i === 11 ? 'notes' : `notes-${i}`,
      resolved_github_id: `example/repo/writing/notes-${i}`,
    }))
    writeFileSync(join(cache, 'hermes-index.json'), JSON.stringify({ skills }))
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, app, 'skill-search-' + shell, async () => {
      await app.eval('location.hash="#/capabilities?tab=skills"')
      await app.waitFor("!!document.querySelector('[data-offer]')", 'catalog')
      await app.click('.cap-filters button:has(.codicon-add)')
      await app.waitFor("!!document.querySelector('[name=skill-query]')", 'Hub search')
      await app.eval("document.querySelector('[name=skill-query]').focus()")
      await app.type('notes')
      await dialogButton(app, 'Search')
      await app.waitFor(
        "document.querySelector('[data-hub-result]')?.dataset.hubResult==='github/example/repo/writing/notes-11'",
        'exact match first',
      )
      expect(await app.eval("document.querySelectorAll('[data-hub-result]').length")).toBe(10)
      await dialogButton(app, 'Next')
      await app.waitFor("document.querySelectorAll('[data-hub-result]').length===3", 'second page')
      await app.eval(
        "const select = document.querySelector('[name=skill-source]'); select.value = 'official'; select.dispatchEvent(new Event('change', {bubbles:true}))",
      )
      await dialogButton(app, 'Search')
      const result = '[data-hub-result="official/writing/notes-walk"]'
      await app.waitFor(`!!document.querySelector('${result}')`, 'official result')
      expect(await app.eval("document.querySelectorAll('[data-hub-result]').length")).toBe(1)
      await app.click(result)
      await app.waitFor(
        "document.querySelector('.cap-doc')?.innerText.includes('Check the weather.')",
        'preview',
      )
      await dialogButton(app, 'Back')
      await app.waitFor(`document.querySelector('${result}')?.checkVisibility()`, 'search restored')
      expect(await app.eval("document.querySelector('[name=skill-query]').value")).toBe('notes')
    })
  }, 120_000)
}

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: Hub updates protect local edits, reject changed proposals and preserve backups`, async () => {
    const w = await World.create([])
    world = w
    const optional = join(w.dir, 'optional')
    const local = join(w.home, 'skills')
    const entries = {}
    for (const name of ['brook', 'stream']) {
      const path = `travel/${name}`
      const md = `---\nname: ${name}\ndescription: Field notes\n---\nOriginal.\n`
      mkdirSync(join(local, path), { recursive: true })
      mkdirSync(join(optional, path), { recursive: true })
      writeFileSync(join(local, path, 'SKILL.md'), name === 'stream' ? md + 'My edit.\n' : md)
      writeFileSync(join(optional, path, 'SKILL.md'), md + 'New edition.\n')
      Object.assign(entries, {
        [name]: {
          source: 'official',
          identifier: `official/${path}`,
          install_path: path,
          content_hash:
            'sha256:' +
            createHash('sha256')
              .update('SKILL.md\0' + md)
              .digest('hex')
              .slice(0, 16),
          files: ['SKILL.md'],
        },
      })
    }
    mkdirSync(join(local, '.hub'), { recursive: true })
    writeFileSync(join(local, '.hub', 'lock.json'), JSON.stringify({ version: 1, installed: entries }))
    appendFileSync(join(w.home, '.env'), `HERMES_OPTIONAL_SKILLS=${optional}\n`)
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    const target = join(local, 'travel/stream/SKILL.md')
    const box = '[data-hub-update=stream] input'
    await guard(w, app, 'skill-updates-' + shell, async () => {
      await app.eval('location.hash="#/capabilities?tab=skills"')
      await switchState(app, 'stream', true)
      await app.click('.cap-filters button:has(.codicon-cloud-download)')
      await app.waitFor(`!!document.querySelector('${box}')`, 'local edit warning')
      await dialogButton(app, 'Update installed (1)')
      await app.waitFor("!!document.querySelector('[data-hub-update=brook] [role=status]')", 'bulk update')
      expect(readFileSync(join(local, 'travel/brook/SKILL.md'), 'utf8')).toContain('New edition.')
      expect(readFileSync(target, 'utf8')).toContain('My edit.')
      await app.waitFor(`!!document.querySelector('${box}:enabled')`, 'review enabled')
      await app.click(box)
      appendFileSync(join(optional, 'travel/stream/SKILL.md'), 'One more change.\n')
      await dialogButton(app, 'Update')
      await app.waitFor(
        "document.querySelector('[role=dialog] [role=alert]')?.innerText.includes('changed')",
        'proposal conflict',
      )
      await dialogButton(app, 'Refresh')
      await app.waitFor(`!!document.querySelector('${box}:enabled:not(:checked)')`, 'new approval needed')
      await app.click(box)
      await dialogButton(app, 'Update')
      const saved = '[data-hub-update=stream] [role=status]'
      await app.waitFor(`!!document.querySelector('${saved}')`, 'updated')
      expect(readFileSync(target, 'utf8')).toContain('One more change.')
      const backup = ((await app.text(saved)) ?? '').replace('Updated. Backup at ', '')
      expect(readFileSync(join(backup, 'SKILL.md'), 'utf8')).toContain('My edit.')
    })
  }, 120_000)
}

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: trusted workspace skills are offered and invoked only in the chosen checkout`, async () => {
    const w = await World.create([{ text: 'Project notes saved.' }], { aux: 'Project check' })
    world = w
    const folder = join(w.dir, 'Field notes')
    mkdirSync(join(folder, '.git'), { recursive: true })
    addSkill(join(folder, '.agents'), 'Only use the project notebook.')
    for (const args of [
      ['project', 'create', 'Field notes', folder],
      ['skills', 'trust', folder],
    ]) {
      const done = spawnSync(HERMES, args, {
        cwd: folder,
        env: { ...process.env, HERMES_HOME: w.home },
      })
      expect(done.status).toBe(0)
    }
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, app, 'skill-workspace-' + shell, async () => {
      const composer = "document.querySelector('[data-composer-input]')"
      const button = "document.querySelector('button[aria-label=Workspace]')"
      const offered = "document.querySelector('[role=listbox]')?.innerText.includes('/trip-log')"
      await app.waitFor(`${button}?.title==='Home' && !!${composer}`, 'detached chat')
      await app.eval(`${composer}.focus()`)
      await app.type('/')
      await app.waitFor("document.querySelectorAll('[role=listbox] button').length>10", 'profile commands')
      await app.press('Escape')
      for (const type of ['rawKeyDown', 'keyUp']) {
        await app.page.call('Input.dispatchKeyEvent', {
          type,
          key: 'Backspace',
          code: 'Backspace',
          windowsVirtualKeyCode: 8,
        })
      }
      await app.eval(`${button}.focus()`)
      await app.press('Enter')
      const menuItem =
        "[...document.querySelectorAll('[role=menuitem]')].find(e => e.innerText.trim() === 'Field notes')"
      await app.waitFor(`!!(${menuItem})`, 'workspace menu')
      await app.eval(`(${menuItem}).click()`)
      await app.waitFor(`${button}?.title===${JSON.stringify(folder)}`, 'project selected')
      await app.eval(`${composer}.focus()`)
      await app.type('/trip-log')
      await app.waitFor(offered, 'project command')
      await app.press('Enter')
      await app.waitFor(`${composer}.textContent === '/trip-log '`, 'command picked')
      await app.type('Log the trail.')
      await app.press('Enter')
      await app.waitFor(
        "document.querySelector('.response-text')?.innerText.includes('Project notes saved.')",
        'project reply',
      )
      const request = w.requests().find(item => item.body['tools'])?.body
      expect(JSON.stringify(request?.['messages'])).toContain('Only use the project notebook.')
      expect(await app.text('.prompt-row')).not.toContain('Only use the project notebook.')
    })
  }, 120_000)
}

const travelKit = (instruction: string) =>
  `description: Travel notebook\nskills: [trip-log, writing/trip-log, absent-note]\ninstruction: ${instruction}\n`

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: skill bundle loads its newest instructions once and keeps the typed command`, async () => {
    const w = await World.create([{ text: 'Travel recorded.' }], { aux: 'Travel' })
    world = w
    addSkill(w.home, 'Record the starting point.')
    const dir = join(w.home, 'skill-bundles')
    mkdirSync(dir, { recursive: true })
    const path = join(dir, 'travel-kit.yaml')
    writeFileSync(path, travelKit('Meet at dawn.'))
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, app, 'skill-bundle-' + shell, async () => {
      const input = "document.querySelector('[data-composer-input]')"
      await app.waitFor(`!!${input}`, 'composer')
      await app.eval(`${input}.focus()`)
      await app.type('/travel-kit')
      await app.waitFor(
        "document.querySelector('[role=listbox]')?.innerText.includes('/travel-kit')",
        'bundle',
      )
      await app.press('Enter')
      await app.waitFor(`${input}.textContent === '/travel-kit '`, 'bundle selected')
      expect(w.requests()).toHaveLength(0)
      writeFileSync(path, travelKit('Meet at dusk.'))
      await app.type('On the trail')
      await app.press('Enter')
      await app.waitFor(
        "document.querySelector('.response-text')?.innerText.includes('Travel recorded.')",
        'reply',
      )
      const request = w.requests().filter(item => item.body['tools'])
      expect(request).toHaveLength(1)
      const content = JSON.stringify(request[0]?.body['messages'])
      expect(content).toContain('Meet at dusk.')
      expect(content).not.toContain('Meet at dawn.')
      expect(content.split('Record the starting point.')).toHaveLength(2)
      expect(content).toContain('absent-note')
      expect(await app.text('.prompt-row')).toContain('/travel-kit On the trail')
      expect(await app.text('.prompt-row')).not.toContain('Meet at dusk.')
    })
  }, 120_000)
}
