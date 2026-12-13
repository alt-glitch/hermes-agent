/** Portable profile through the real renderer, main process and backend. */
import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard, sendPrompt } from './conversation.e2e.test'
import { HERMES, until, World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const draft =
  "document.querySelector('.portal-chat-row-draft')?.closest('.portal-agent-group')?.querySelector('.portal-agent-card-name')?.textContent.toLowerCase()"

test(`portal: a portable profile is exported, imported under a new name and edited after restart`, async () => {
  const w = await World.create([{ text: 'unused' }])
  world = w
  const env = { HOME: w.dir, USERPROFILE: w.dir }
  const entry = join(import.meta.dir, 'fixture', 'profile-picker.mjs')
  const original = 'An assistant for geography.'
  writeFileSync(join(w.home, 'SOUL.md'), original)
  writeFileSync(join(w.home, 'profile.yaml'), 'ui_meta:\n  hermes-bots:\n    color: "#00f279"\n')
  const file = join(w.userData, 'Shared profile.tar.gz')
  const imported = join(w.home, 'profiles', 'geography')
  const soul = join(imported, 'SOUL.md')
  const first = await w.launch({ entry, env })
  await guard(w, first, 'export-portal', async () => {
    const theme = {
      name: 'rose',
      label: 'Rose',
      colors: { background: '#fff0f5', foreground: '#221122', primary: '#e91e63' },
      darkColors: { background: '#221122', foreground: '#fff0f5', primary: '#ff6699' },
    }
    const layout = {
      id: 'root',
      type: 'split',
      orientation: 'row',
      weights: [3, 1],
      children: [
        { type: 'group', id: 'main', panes: ['workspace'], active: 'workspace' },
        { type: 'group', id: 'rail', panes: ['sessions'], active: 'sessions' },
      ],
    }
    const legacy = {
      'hermes-desktop-user-themes-v1': JSON.stringify({ rose: theme }),
      'hermes-desktop-theme-v2': 'rose',
      'hermes-desktop-mode-v1': 'dark',
      'hermes.desktop.layoutTree.v2.portal': JSON.stringify(layout),
    }
    await first.eval(`Object.assign(localStorage, ${JSON.stringify(legacy)}) && true`)
    await sendPrompt(first, '/backup export default')
    await until(async () => existsSync(file) || null, 20_000, 'the profile archive')
    await first.eval(`${JSON.stringify(Object.keys(legacy))}.forEach(key => localStorage.removeItem(key))`)
    await first.eval('location.hash="#/profiles"')
    await first.waitFor(
      "!!document.querySelector('.agent-directory-header button:has(.codicon-cloud-download)')",
      'the import button',
    )
    await first.click('.agent-directory-header button:has(.codicon-cloud-download)')
    await first.waitFor(
      "!!document.querySelector('.profile-form input')",
      'a new name for the default profile',
    )
    await first.eval("document.querySelector('.profile-form input').focus()")
    await first.type('geography')
    await first.click('.profile-form [type="submit"]')
    await first.waitFor(
      "!document.querySelector('.profile-form') && !!document.querySelector('[data-composer-input]') && (location.hash === '' || location.hash === '#/')",
      'a fresh chat',
    )
    await first.waitFor(`${draft} === 'geography'`, 'the imported agent selected')
    expect(readFileSync(soul, 'utf8')).toBe(original)
    expect(JSON.parse(readFileSync(join(imported, 'desktop.json'), 'utf8'))).toMatchObject({
      profileColor: '#00f279',
      skin: 'rose',
      themes: { rose: theme },
      mode: 'dark',
      layoutTree: layout,
    })
    await first.waitFor("document.documentElement.classList.contains('dark')", 'the imported dark mode')
    await first.waitFor(
      "!!document.querySelector('.portal-frame[data-flipped=true]')",
      'the imported rail on the right',
    )
    await first.waitFor(
      "document.documentElement.style.getPropertyValue('--theme-background-seed') === '#221122'",
      'the imported dark palette',
    )
    const { values } = JSON.parse(readFileSync(join(w.home, 'ui-preferences.json'), 'utf8')) as {
      values: Record<string, string>
    }
    expect(JSON.parse(values['hermes-desktop-profile-modes-v1'] ?? '')).toEqual({ geography: 'dark' })
    expect(JSON.parse(values['hermes-desktop-profile-themes-v1'] ?? '')).toEqual({ geography: 'rose' })
    expect(JSON.parse(values['hermes.desktop.layoutTree.v2.portal'] ?? '')).toEqual(layout)
    expect(existsSync(join(imported, 'auth.json'))).toBe(false)
    await sendPrompt(first, '/skin solarized')
    await first.waitFor(
      "document.documentElement.style.getPropertyValue('--theme-background-seed') === '#002b36'",
      'the selected dark palette',
    )
    await sendPrompt(first, '/skin portal')
    await first.waitFor(
      "!document.documentElement.hasAttribute('data-custom-skin') && !document.documentElement.style.getPropertyValue('--theme-background-seed')",
      'stock Portal colors restored',
    )
    await sendPrompt(first, '/skin rose')
    await first.waitFor(
      "document.documentElement.style.getPropertyValue('--theme-background-seed') === '#221122'",
      'the imported palette in the local catalog',
    )
    expect(w.requests()).toHaveLength(0)
  })
  const second = await w.launch({ env })
  await guard(w, second, 'edit-portal', async () => {
    await second.eval('location.hash="#/profiles?edit=geography"')
    const editor = `document.querySelector('.app-dialog .profile-soul-text')`
    await second.waitFor(`${editor}?.value === ${JSON.stringify(original)}`, 'the imported identity')
    await second.eval(`${editor}.select()`)
    await second.type('Study rivers.')
    await second.click('.app-dialog .profile-soul-actions button')
    await until(async () => readFileSync(soul, 'utf8') === 'Study rivers.' || null, 10_000, 'identity saved')
    expect(readFileSync(join(w.home, 'SOUL.md'), 'utf8')).toBe(original)
    await second.press('Escape')
    // A two-agent roster is scanned, not searched (main shows the field from nine agents).
    const importedCard =
      "[...document.querySelectorAll('.agent-directory-card')].find(c => c.innerText.includes('geography'))"
    await second.waitFor(`!!${importedCard}`, 'the imported agent')
    expect(await second.eval("!!document.querySelector('.agent-directory input')")).toBe(false)
    await second.waitFor(
      `!!${importedCard}?.querySelector('.agent-directory-orb[data-mask=green]')`,
      'the exported color under the new name',
    )
    await second.eval(`${importedCard}.click()`)
    await second.waitFor(
      "document.querySelector('[data-agent-link=skills]')?.textContent.includes(' of ') && document.querySelector('[data-agent-link=model]')?.textContent.includes('fake-model')",
      'the agent’s model and skill count',
    )
    await second.click('[data-agent-link=instructions]')
    await second.waitFor(`${editor}?.value === 'Study rivers.'`, 'the imported agent’s instructions')
    await second.eval(`${editor}.select()`)
    await second.type('Review maps.')
    writeFileSync(soul, 'An edit from another window.')
    await second.click('.app-dialog .profile-soul-actions button')
    await second.waitFor(
      "!!document.querySelector('.profile-soul [role=alert]')",
      'stale instructions refused',
    )
    expect(await second.eval(`${editor}.value`)).toBe('Review maps.')
    expect(readFileSync(soul, 'utf8')).toBe('An edit from another window.')
    await second.press('Escape')
    await second.waitFor("!document.querySelector('.app-dialog')", 'editor closed')
    await second.click('[data-agent-link=new-chat]')
    await second.waitFor(
      `${draft} === 'geography' && !!document.querySelector('[data-composer-input]')`,
      'an unsent chat with the imported agent',
    )
    expect(w.requests()).toHaveLength(0)
  })
}, 120_000)

const group = (name: string) =>
  `document.querySelector('.agent-directory [role=group][aria-label="${name}"]')`

test('portal: organize agents in sections from the directory, then unfile after restart', async () => {
  const w = await World.create([])
  world = w
  const meta = join(w.home, 'profile.yaml')
  writeFileSync(
    meta,
    '# keep me\nui_meta:\n  hermes-bots:\n    sectionId: old\n    sectionName: Research\n    pinned: true\n',
  )
  // The home's own agent: the extra agents made before the restart never move.
  const card =
    "[...document.querySelectorAll('.agent-directory-card')].find(c => !c.getAttribute('aria-label').startsWith('extra'))"
  const first = await w.launch()
  await guard(w, first, 'directory-section', async () => {
    await first.eval('location.hash="#/profiles"')
    await first.waitFor(`${group('Research')}?.contains(${card})`, 'section adopted from profile.yaml')
    const add = '.agent-directory-header button:has(.codicon-new-folder)'
    await first.click(add)
    await first.waitFor("!!document.activeElement?.closest('.agent-section-form')", 'name the section')
    await first.type('Cancelled')
    await first.press('Escape')
    await first.waitFor("!document.querySelector('.agent-section-form')", 'cancelled')
    expect(await first.eval(`!!${group('Cancelled')}`)).toBe(false)
    await first.click(add)
    await first.waitFor("!!document.activeElement?.closest('.agent-section-form')", 'create a new section')
    await first.type('Clients')
    await first.press('Enter')
    await first.waitFor(
      `!!${group('Clients')} && !document.querySelector('.agent-section-form')`,
      'empty section',
    )
    await first.eval(`${card}.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, button: 2 }))`)
    await first.waitFor(
      "!!document.querySelector('.agent-directory-menu [aria-haspopup=menu]')",
      'the Move to section menu',
    )
    await first.click('.agent-directory-menu [aria-haspopup=menu]')
    const move =
      "[...document.querySelectorAll('[role=menuitem]')].find(row=>row.textContent.trim()==='Clients')"
    await first.waitFor(`!!(${move})`, 'the new destination')
    await first.eval(`(${move}).click()`)
    await first.waitFor(`${group('Clients')}?.contains(${card})`, 'the agent under Clients')
    expect(readFileSync(meta, 'utf8')).toContain('Clients')
    await first.click('[aria-label="Clients"] .agent-directory-group-toggle')
    await first.waitFor(`!${card}`, 'collapse the populated section')
  })
  // main offers the directory's search from nine agents: grow the roster so the restart has it.
  const env = { HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home }
  for (const index of [1, 2, 3, 4, 5, 6, 7, 8]) {
    const made = spawnSync(HERMES, ['profile', 'create', `extra${index}`], {
      cwd: w.dir,
      env: { ...process.env, ...env },
      timeout: 60000,
    })
    expect(made.status).toBe(0)
  }
  const second = await w.launch({ env })
  await guard(w, second, 'directory-unfile', async () => {
    await second.eval('location.hash="#/profiles"')
    await second.waitFor(
      `!!${group('Clients')}?.querySelector('[aria-expanded=false]') && !!${group('Research')}`,
      'both headings and the folded state after restart',
    )
    const search = "document.querySelector('.agent-directory [data-slot=search-field] input')"
    await second.eval(`${search}.focus()`)
    await second.type('default')
    await second.waitFor(
      `${group('Clients')}?.contains(${card}) && !${group('Research')}`,
      'search opens matching sections',
    )
    await second.eval(`${search}.select()`)
    await second.type(' ')
    await second.waitFor(`!${card} && !!${group('Research')}`, 'clearing search restores the collapsed state')
    await second.click('[aria-label="Clients"] .agent-directory-group-toggle')
    await second.waitFor(`${group('Clients')}?.contains(${card})`, 'reopen Clients')
    const option = async (section: string, icon: string) => {
      const trigger = `${group(section)}?.querySelector('.agent-directory-options:enabled')`
      await second.waitFor(`!!${trigger}`, 'section controls')
      await second.eval(`${trigger}.focus()`)
      await second.press('Enter')
      const item = `.agent-section-menu [role=menuitem]:has(.codicon-${icon})`
      await second.waitFor(`!!document.querySelector('${item}')`, icon)
      await second.click(item)
    }
    await option('Clients', 'arrow-up')
    await second.waitFor(
      `document.querySelector('.agent-directory [role=group]') === ${group('Clients')}`,
      'clients first',
    )
    await option('Clients', 'edit')
    await second.waitFor("!!document.activeElement?.closest('.agent-section-form')", 'rename Clients')
    await second.eval("document.querySelector('.agent-section-form input').select()")
    await second.type('Partners')
    await second.press('Enter')
    await second.waitFor(
      `${group('Partners')}?.contains(${card}) && !document.querySelector('.agent-section-form')`,
      'renamed the section and its membership',
    )
    expect(readFileSync(meta, 'utf8')).toContain('Partners')
    await option('Partners', 'trash')
    await second.waitFor(
      `${group('Unassigned')}?.contains(${card}) && !${group('Partners')} && !!document.querySelector('.toast-action')`,
      'section deleted without deleting members',
    )
    expect(readFileSync(meta, 'utf8')).not.toContain('Partners')
    await second.click('.toast-action')
    await second.waitFor(`${group('Partners')}?.contains(${card})`, 'undo restores members')
    await second.eval(`${card}.dispatchEvent(new MouseEvent('contextmenu', { bubbles:true, button:2 }))`)
    await second.waitFor(
      "!!document.querySelector('.agent-directory-menu [aria-haspopup=menu]')",
      'move actions',
    )
    await second.click('.agent-directory-menu [aria-haspopup=menu]')
    const remove =
      "[...document.querySelectorAll('[role=menuitem]')].find(row=>row.textContent.trim()==='Remove from section')"
    await second.waitFor(`!!(${remove})`, 'unfile')
    await second.eval(`(${remove}).click()`)
    await second.waitFor(`${group('Unassigned')}?.contains(${card})`, 'the agent unassigned')
    const content = readFileSync(meta, 'utf8')
    expect(content).toContain('pinned: true')
    expect(content).toContain('# keep me')
    expect(content).not.toContain('Clients')
    expect(content).not.toContain('Partners')
    expect(w.requests()).toHaveLength(0)
  })
})

test('portal: agent artwork rejects stale edits, keeps draft names and persists on restart', async () => {
  const w = await World.create([])
  world = w
  const metadata = join(w.home, 'profile.yaml')
  writeFileSync(metadata, 'ui_meta:\n  hermes-bots:\n    color: "#00f2f2"\n    shape: orb:92\n')
  const first = await w.launch()
  await guard(w, first, 'agent-artwork', async () => {
    await first.eval('location.hash="#/settings?agentProfile=default"')
    await first.waitFor("!!document.querySelector('[data-agent-link=identity]')", 'identity controls')
    await first.click('[data-agent-link=identity]')
    const ready = "!!document.querySelector('.avatar-picker:enabled')"
    const preview = "document.querySelector('.avatar-preview')?.dataset"
    await first.waitFor(
      `${ready} && ${preview}?.mask==='cyan' && ${preview}?.avatarIndex==='92'`,
      'existing artwork',
    )
    const field = "document.querySelector('.profile-identity-form input[name=display_name]')"
    await first.eval(`${field}.select()`)
    await first.type('My draft')
    writeFileSync(
      metadata,
      'ui_meta:\n  hermes-bots:\n    color: "#c40d0d"\n    shape: orb:92\n_ui_meta_revisions:\n  hermes-bots: 1\n',
    )
    await first.click('.avatar-colors [aria-label="Green"]')
    await first.waitFor(
      `${ready} && ${preview}?.mask==='red' && !!document.querySelector('.avatar-picker [role=alert] button')`,
      'stale choice rejected',
    )
    expect(readFileSync(metadata, 'utf8')).toContain('#c40d0d')
    await first.click('.avatar-picker [role=alert] button')
    await first.waitFor(`${ready} && ${preview}?.mask==='green'`, 'apply the reviewed choice')
    await first.click('.avatar-picker [aria-expanded=false]')
    await first.waitFor(
      "document.querySelectorAll('.avatar-grid button').length===256",
      'all artwork choices',
    )
    await first.click('.avatar-grid button:nth-child(138)')
    await first.waitFor(`${ready} && ${preview}?.avatarIndex==='137'`, 'chosen artwork')
    await first.click('.avatar-controls .app-dialog-button[aria-pressed]')
    await first.waitFor(`${ready} && ${preview}?.inverted==='true'`, 'inverted artwork')
    expect(await first.eval(`${field}.value`)).toBe('My draft')
    const meta = readFileSync(metadata, 'utf8')
    expect(meta).toContain('orb:137:inv')
    expect(meta).toContain('#00f279')
    expect(meta).not.toContain('My draft')
    const png = readFileSync(join(import.meta.dir, '../../../../../tests/differential/fixtures/red.png'))
    await first.eval(`(() => {
      const picker = document.querySelector('.avatar-picker input[type=file]')
      const files = new DataTransfer()
      const data = Uint8Array.from(atob('${png.toString('base64')}'), c => c.charCodeAt(0))
      files.items.add(new File([data], 'agent.png', { type: 'image/png' }))
      picker.files = files.files
      picker.dispatchEvent(new Event('change', {bubbles:true}))
    })()`)
    await first.waitFor(
      `${ready} && document.querySelector('.avatar-preview img')?.naturalWidth===256`,
      'normalized avatar photo',
    )
    expect(existsSync(join(w.home, 'assets/avatar.png'))).toBe(true)
  })
  const second = await w.launch()
  await guard(w, second, 'agent-artwork-restart', async () => {
    await second.eval('location.hash="#/profiles"')
    await second.waitFor(
      "document.querySelector('.agent-directory-orb img')?.naturalHeight===256",
      'custom avatar after restart',
    )
    await second.click('.agent-directory-card')
    await second.waitFor("!!document.querySelector('[data-agent-link=identity]')", 'identity controls')
    await second.click('[data-agent-link=identity]')
    await second.waitFor("!!document.querySelector('.avatar-preview img')", 'custom avatar preview')
    await second.click('.avatar-controls:has(input[type=file]) button:last-child')
    await second.waitFor(
      `!!document.querySelector('.avatar-preview[data-avatar-index="137"][data-mask=green][data-inverted=true] .agent-orb-art') && !document.querySelector('.avatar-controls:has(input[type=file]) button + button')`,
      'removing a photo restores the chosen artwork',
    )
    expect(existsSync(join(w.home, 'assets/avatar.png'))).toBe(false)
    expect(w.requests()).toHaveLength(0)
  })
})
