/** Portable profile through the real renderer, main process and backend. */
import { afterEach, expect, test } from 'bun:test'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard, sendPrompt } from './conversation.e2e.test'
import { until, World } from './world'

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
  const file = join(w.userData, 'Shared profile.tar.gz')
  const imported = join(w.home, 'profiles', 'geography')
  const soul = join(imported, 'SOUL.md')
  const first = await w.launch({ entry, env })
  await guard(w, first, 'export-portal', async () => {
    await sendPrompt(first, 'portal', '/backup export default')
    await until(async () => existsSync(file) || null, 20_000, 'the profile archive')
    await first.eval('location.hash="#/profiles"')
    await first.waitFor(
      "!!document.querySelector('.agent-directory-button:has(.codicon-cloud-download)')",
      'the import button',
    )
    await first.click('.agent-directory-button:has(.codicon-cloud-download)')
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
    expect(existsSync(join(imported, 'auth.json'))).toBe(false)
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
    await second.waitFor("!!document.querySelector('.agent-directory input[type=search]')", 'find an agent')
    await second.eval("document.querySelector('.agent-directory input[type=search]').focus()")
    await second.type('geography')
    await second.waitFor(
      "document.querySelectorAll('.agent-directory-agent').length === 1",
      'the imported agent',
    )
    await second.click('.agent-directory-agent')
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
  const card = "document.querySelector('.agent-directory-agent')"
  const first = await w.launch()
  await guard(w, first, 'directory-section', async () => {
    await first.eval('location.hash="#/profiles"')
    await first.waitFor(`${group('Research')}?.contains(${card})`, 'section adopted from profile.yaml')
    const add = '.agent-directory-button:has(.codicon-new-folder)'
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
    await first.click('[aria-label="Clients"] .agent-directory-toggle')
    await first.waitFor(`!${card}`, 'collapse the populated section')
  })
  const second = await w.launch()
  await guard(w, second, 'directory-unfile', async () => {
    await second.eval('location.hash="#/profiles"')
    await second.waitFor(
      `!!${group('Clients')}?.querySelector('[aria-expanded=false]') && !!${group('Research')}`,
      'both headings and the folded state after restart',
    )
    const search = "document.querySelector('.agent-directory input[type=search]')"
    await second.eval(`${search}.focus()`)
    await second.type('default')
    await second.waitFor(
      `${group('Clients')}?.contains(${card}) && !${group('Research')}`,
      'search opens matching sections',
    )
    await second.eval(`${search}.select()`)
    await second.type(' ')
    await second.waitFor(`!${card} && !!${group('Research')}`, 'clearing search restores the collapsed state')
    await second.click('[aria-label="Clients"] .agent-directory-toggle')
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
