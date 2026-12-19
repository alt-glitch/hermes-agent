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

/** The Market's agent picker (main's "Configuring:" select on the H1 row). */
const chooseAgent = async (app: AppWindow, name: string) => {
  await app.click('[aria-label="Configuring:"]')
  const option = `[...document.querySelectorAll('[role=option]')].find(o=>o.innerText.trim()===${JSON.stringify(name)})`
  await app.waitFor(`!!(${option})`, `agent option ${name}`)
  await app.eval(`(${option}).click()`)
}

/** The search in the Market's tools row (the bar's second row). */
const SEARCH = '[data-catalog-toolbar] input'

/** A skill's card (main's catalogue card: an installed skill is `installed:<name>`, an offer its identifier). */
const skillCard = (name: string) => `[data-entry-id="installed:${name}"]`
const openCard = (selector: string) => `${selector} button[aria-haspopup=dialog]`

/** The Skills tab as main's Installed quick filter shows it: every installed skill as a plain grid
 *  (the discovery page features and shelves only some of them). */
const installedSkills = async (app: AppWindow) => {
  const item = `[...document.querySelectorAll('[data-catalog-toolbar] [data-slot="segmented-control"] button')].find(b=>b.innerText.trim().startsWith('Installed'))`
  await app.waitFor(`!!(${item})`, 'Installed filter')
  await app.eval(`(${item}).getAttribute('aria-pressed')==='true' || (${item}).click()`)
  await app.waitFor(`(${item}).getAttribute('aria-pressed')==='true'`, 'Installed filter on')
}

/** An item of the Skills tab's bulk menu (main ListStripMenu: All, Disable unused). */
const bulk = async (app: AppWindow, label: string) => {
  await app.eval(`document.querySelector('[data-skills-bulk-menu]').focus()`)
  await app.press('Enter')
  const item = `[...document.querySelectorAll('[role=menuitem]')].find(i=>i.innerText.trim()===${JSON.stringify(label)})`
  await app.waitFor(`!!(${item}) && (${item}).getAttribute('aria-disabled')!=='true'`, label)
  await app.eval(`(${item}).click()`)
}

const switchState = async (app: AppWindow, name: string, enabled: boolean) => {
  const selector = `[role="switch"][aria-label="${name}"]`
  await app.waitFor(`!!document.querySelector('${selector}[aria-checked="${enabled}"]:enabled')`, selector)
  return selector
}

test(`portal: capabilities launch a skill in the selected agent and persist tool switches`, async () => {
  const w = await World.create([{ text: 'Trip saved.' }], { aux: 'Trip log' })
  world = w
  const other = join(w.home, 'profiles', 'scout')
  addSkill(w.home, 'Home agent instructions')
  addSkill(other, 'Scout skill instructions')
  for (const file of ['.env', 'config.yaml']) copyFileSync(join(w.home, file), join(other, file))
  // The gateway records the first secondary connection. Seed that flag to isolate capability writes.
  appendFileSync(join(w.home, 'config.yaml'), 'gateway:\n  multiplex_profiles: true\n')
  const own = readFileSync(join(w.home, 'config.yaml'), 'utf8')
  const app = await w.launch()
  let route = ''
  await guard(w, app, 'capabilities-portal', async () => {
    await app.eval('location.hash="#/capabilities?tab=skills"')
    await installedSkills(app)
    await switchState(app, 'trip-log', true)
    await chooseAgent(app, 'scout')
    await app.waitFor("location.hash.includes('agentProfile=scout')", 'agent switch')
    await installedSkills(app)
    await app.click(await switchState(app, 'trip-log', true))
    await switchState(app, 'trip-log', false)
    expect(readFileSync(join(other, 'config.yaml'), 'utf8')).toContain('trip-log')
    // Tools moved to an agent's settings in main; the Market still opens the tab from a link.
    await app.eval('location.hash=location.hash.replace("tab=skills","tab=toolsets")')
    await app.click(await switchState(app, 'terminal', true))
    await switchState(app, 'terminal', false)
    await app.click('[role="tab"][data-tab-id="skills"]')
    await installedSkills(app)
    await app.click(await switchState(app, 'trip-log', false))
    await switchState(app, 'trip-log', true)
    await app.eval(`document.querySelector('${SEARCH}').focus()`)
    await app.type('travel log')
    await app.click(openCard(skillCard('trip-log')))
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
  await guard(w, next, 'skill-reopen-portal', async () => {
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
      "!!document.querySelector('.market-page [role=alert]') && !document.querySelector('[data-entry-id^=\"installed:\"]')",
      'removed owner refused',
    )
  })
}, 120_000)

const dialogButton = async (app: AppWindow, text: string) => {
  const match = `[...document.querySelectorAll('[role=dialog] button:enabled')].find(b=>b.innerText.trim()===${JSON.stringify(text)})`
  await app.waitFor(`!!(${match})`, text)
  await app.eval(`(${match}).click()`)
}

test(`portal: capabilities lock a skill, save a user edit and recover from a conflict`, async () => {
  const w = await World.create([])
  world = w
  addSkill(w.home, 'Original log.')
  const path = join(w.home, 'skills', 'writing', 'trip-log', 'SKILL.md')
  const app = await w.launch()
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
  await guard(w, app, 'skill-edit-portal', async () => {
    await app.eval('location.hash="#/capabilities?tab=skills"')
    await installedSkills(app)
    await switchState(app, 'trip-log', true)
    await app.click(openCard(skillCard('trip-log')))
    await dialogButton(app, 'Lock')
    await app.waitFor("!!document.querySelector('[role=dialog] [aria-pressed=true]')", 'lock')
    await append('User edit.')
    await dialogButton(app, 'Save')
    await app.waitFor("document.querySelector('.cap-doc')?.innerText.includes('User edit.')", 'saved preview')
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

test(`portal: optional skill preview covers scripts, rejects changes and survives restart`, async () => {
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
  const app = await w.launch()
  const offer = openCard('[data-entry-id="official/writing/river-walk"]')
  await guard(w, app, 'skill-hub-portal', async () => {
    await app.eval('location.hash="#/capabilities?tab=hub"')
    await app.waitFor(`!!document.querySelector('${SEARCH}')`, 'catalogue search')
    await app.eval(`document.querySelector('${SEARCH}').focus()`)
    await app.type('river')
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
  await guard(w, next, 'skill-hub-reopen-portal', async () => {
    await next.eval('location.hash="#/capabilities?tab=skills"')
    await installedSkills(next)
    await switchState(next, 'river-walk', true)
    await next.click(openCard(skillCard('river-walk')))
    await dialogButton(next, 'Uninstall')
    await dialogButton(next, 'Confirm')
    // The offer comes back in the full catalogue, not in the Installed view.
    await next.waitFor(`!document.querySelector('${skillCard('river-walk')}')`, 'skill removed')
    await next.eval(
      `[...document.querySelectorAll('[data-catalog-toolbar] [data-slot="segmented-control"] button')].find(b=>b.innerText.trim()==='All').click()`,
    )
    await next.eval(`document.querySelector('${SEARCH}').focus()`)
    await next.type('river')
    await next.waitFor(
      `!!document.querySelector('${offer}') && !document.querySelector('${skillCard('river-walk')}')`,
      'offer restored',
    )
    expect(readFileSync(join(w.home, 'skills', '.hub', 'lock.json'), 'utf8')).not.toContain('river-walk')
  })
}, 120_000)

test(`portal: skill bulk changes exclude used and essential skills and persist per profile`, async () => {
  const w = await World.create([])
  world = w
  addSkill(w.home, 'Notebook.')
  for (const name of ['unused-notes', 'hermes-agent']) {
    const folder = join(w.home, 'skills', 'autonomous-ai-agents', name)
    mkdirSync(folder, { recursive: true })
    writeFileSync(join(folder, 'SKILL.md'), `---\nname: ${name}\ndescription: travel\n---\nTake notes.\n`)
  }
  writeFileSync(join(w.home, 'skills', '.usage.json'), '{"trip-log":{"use_count":2,"view_count":1}}')
  const app = await w.launch()
  await guard(w, app, 'skill-bulk-portal', async () => {
    await app.eval('location.hash="#/capabilities?tab=skills"')
    await installedSkills(app)
    await switchState(app, 'trip-log', true)
    // main shows the use count in the skill's detail.
    await app.click(openCard(skillCard('trip-log')))
    await app.waitFor(
      `document.querySelector('[role=dialog] [data-skill-usage]')?.innerText.includes('used 3×')`,
      'usage count',
    )
    await app.press('Escape')
    await app.waitFor("!document.querySelector('[role=dialog]')", 'detail closed')
    await app.eval(`document.querySelector('${SEARCH}').focus()`)
    await app.type('travel')
    await app.waitFor(
      `!!document.querySelector('${skillCard('hermes-agent')} [role=switch][aria-checked=true]:disabled')`,
      'protected manual',
    )
    // Bulk means the whole agent (main skills-tab.tsx), never just the search result.
    await bulk(app, 'Disable unused')
    await switchState(app, 'unused-notes', false)
    await switchState(app, 'trip-log', true)
    expect(readFileSync(join(w.home, 'config.yaml'), 'utf8')).not.toContain('hermes-agent')
  })
  const next = await w.launch()
  await guard(w, next, 'skill-bulk-reopen-portal', async () => {
    await next.eval('location.hash="#/capabilities?tab=skills"')
    await installedSkills(next)
    await switchState(next, 'unused-notes', false)
    await switchState(next, 'trip-log', true)
    await bulk(next, 'All')
    await switchState(next, 'unused-notes', true)
    await next.eval('location.hash="#/capabilities?tab=toolsets"')
    await switchState(next, 'terminal', true)
    await next.click('[data-toolset="terminal"] .cap-open')
    await next.waitFor("!!document.querySelector('[role=dialog] code')", 'tool list')
    expect(await next.eval("!!document.querySelector('[data-toolset=discord]')")).toBe(false)
  })
}, 120_000)

test(`portal: Skill Hub search ranks the profile index, pages and previews official results`, async () => {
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
  // main's index rows carry their identifier and source (build_skills_index.py); the live official folders and
  // browse.sh's catalogue are fresh and empty, so the search never leaves the machine.
  const skills = Array.from({ length: 12 }, (_, i) => ({
    source: 'github',
    name: i === 11 ? 'notes' : `notes-${i}`,
    identifier: `example/repo/writing/notes-${i}`,
  }))
  writeFileSync(join(cache, 'hermes-index.json'), JSON.stringify({ skills }))
  writeFileSync(join(cache, 'browse_sh_catalog.json'), '{"skills":[]}')
  writeFileSync(join(cache, 'official_optional_dirs.json'), '{"zz-none/unrelated": true}')
  const app = await w.launch()
  await guard(w, app, 'skill-search-portal', async () => {
    await app.eval('location.hash="#/capabilities?tab=skills"')
    const hub = 'button[aria-label="Search the skill hub"]'
    await app.waitFor(`!!document.querySelector('${hub}:enabled')`, 'catalog')
    await app.click(hub)
    await app.waitFor("!!document.querySelector('[name=skill-query]')", 'Hub search')
    await app.eval("document.querySelector('[name=skill-query]').focus()")
    await app.type('notes')
    await dialogButton(app, 'Search')
    // main's unified search: the builtin optional skill first, then the index's exact name before its prefixes.
    await app.waitFor(
      "[...document.querySelectorAll('[data-hub-result]')].slice(0,2).map(e=>e.dataset.hubResult).join()==='official/writing/notes-walk,example/repo/writing/notes-11'",
      'optional skill, then exact match',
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

test(`portal: Hub updates protect local edits, reject changed proposals and preserve backups`, async () => {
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
  const app = await w.launch()
  const target = join(local, 'travel/stream/SKILL.md')
  const box = '[data-hub-update=stream] input'
  await guard(w, app, 'skill-updates-portal', async () => {
    await app.eval('location.hash="#/capabilities?tab=skills"')
    await installedSkills(app)
    await switchState(app, 'stream', true)
    await app.click('button[aria-label="Update installed"]')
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

test(`portal: trusted workspace skills are offered and invoked only in the chosen checkout`, async () => {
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
  const app = await w.launch()
  await guard(w, app, 'skill-workspace-portal', async () => {
    const composer = "document.querySelector('[data-composer-input]')"
    const button = "document.querySelector('[data-status-item=workspace-cwd] button')"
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

const travelKit = (instruction: string) =>
  `description: Travel notebook\nskills: [trip-log, writing/trip-log, absent-note]\ninstruction: ${instruction}\n`

test(`portal: skill bundle loads its newest instructions once and keeps the typed command`, async () => {
  const w = await World.create([{ text: 'Travel recorded.' }], { aux: 'Travel' })
  world = w
  addSkill(w.home, 'Record the starting point.')
  const dir = join(w.home, 'skill-bundles')
  mkdirSync(dir, { recursive: true })
  const path = join(dir, 'travel-kit.yaml')
  writeFileSync(path, travelKit('Meet at dawn.'))
  const app = await w.launch()
  await guard(w, app, 'skill-bundle-portal', async () => {
    const input = "document.querySelector('[data-composer-input]')"
    await app.waitFor(`!!${input}`, 'composer')
    await app.eval(`${input}.focus()`)
    await app.type('/travel-kit')
    await app.waitFor("document.querySelector('[role=listbox]')?.innerText.includes('/travel-kit')", 'bundle')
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
