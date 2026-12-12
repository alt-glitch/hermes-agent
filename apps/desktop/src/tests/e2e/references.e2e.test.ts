import { Database } from 'bun:sqlite'
import { afterEach, expect, test } from 'bun:test'
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { guard, sendPrompt } from './conversation.e2e.test'
import { World } from './world'
import { choose, project } from './workspace.e2e.test'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

test('portal: sent references preserve edit source, preview quoted files and open the referenced chat', async () => {
  const w = await World.create([
    { text: 'A session we can return to.' },
    { text: 'Read @session:default/ref-123. Also @session:`default/quoted`. Literal `@session:untouched`.' },
  ])
  world = w
  w.seed('Original topic')
  const db = new Database(join(w.home, 'state.db'), { readonly: true })
  const row = db.query<{ id: string }, []>('select id from sessions order by rowid limit 1').get()
  db.close()
  if (!row) throw new Error('Seed session missing')
  const directory = join(w.home, 'artifacts')
  mkdirSync(directory, { recursive: true })
  const path = join(directory, 'brief notes.md')
  writeFileSync(path, 'Review **this source**.')
  const prompt =
    'Read @session:default/' +
    row.id +
    ' with @file:`' +
    path +
    '`, @url:`https://www.example.org/report` and /clean. Keep `@diff` literal.'
  const app = await w.launch()
  await guard(w, app, 'prompt-references', async () => {
    await sendPrompt(app, 'portal', prompt)
    await app.waitFor(
      "document.querySelectorAll('.response-text button[data-ref=session]').length===2",
      'settled Markdown session links',
    )
    expect(
      await app.eval(
        "[...document.querySelectorAll('.response-text button[data-ref=session]')].map(el=>el.textContent)",
      ),
    ).toEqual(['ref-123', 'quoted'])
    expect(await app.text('.response-text code')).toBe('@session:untouched')
    await app.waitFor(
      "document.querySelector('.prompt-rich [data-ref=session]')?.textContent==='Original topic'",
      'profile title',
    )
    expect(await app.text('.prompt-rich a [data-ref=url]')).toBe('example.org/report')
    expect(await app.text('.prompt-rich [data-ref=skill]')).toBe('/clean')
    expect(await app.text('.prompt-rich code')).toBe('@diff')
    await app.screenshot(join(w.dir, 'sent-references.png'))
    await app.click('.prompt-rich [data-ref=file]')
    await app.waitFor(
      "document.querySelector('.library-preview [data-streamdown=strong]')?.textContent==='this source'",
      'file from the sent prompt',
    )
    expect(await app.eval("!!document.querySelector('.prompt-edit-field')")).toBe(false)
    await app.press('Escape')
    await app.waitFor("!document.querySelector('.library-preview')", 'closed file')
    await app.click('.prompt-pencil')
    await app.waitFor("!!document.querySelector('.prompt-edit-field')", 'edit prompt')
    expect(await app.text('.prompt-edit-field')).toBe(prompt)
    await app.press('Escape')
    await app.click('.prompt-rich button[data-ref=session]')
    await app.waitFor(
      "document.querySelector('.response-text')?.textContent.includes('A session we can return to.')",
      'original conversation',
    )
    expect(await app.eval('location.hash')).toContain(row.id)
  })
})

test('classic: scoped references find nested filenames and walk quoted folders with Tab', async () => {
  const w = await World.create([{ text: 'Included both files.' }], { aux: 'Source review' })
  world = w
  const root = project(w, 'workspace')
  mkdirSync(join(root, 'design notes'), { recursive: true })
  writeFileSync(join(root, 'design notes', 'appChrome.ts'), 'export const ok = 42')
  writeFileSync(join(root, 'design notes', 'brief notes.md'), '## A draft')
  const app = await w.launch({ prefs: { 'hermes.desktop.agentShell.v1': 'false' } })
  await guard(w, app, 'reference-picker', async () => {
    await app.waitFor('!!document.querySelector("[data-composer-input]")', 'composer')
    await app.waitFor(
      `document.querySelector('button[aria-label="Workspace"]')?.title === "Home"`,
      'workspace loaded',
    )
    await choose(app, 'workspace')
    await app.eval('document.querySelector("[data-composer-input]").focus()')
    await app.type('Check @file:achrm')
    const choice = 'document.querySelector(".completion-row .completion-name")?.textContent'
    await app.waitFor(choice + '==="design notes/appChrome.ts"', 'fuzzy filename')
    await app.press('Enter')
    await app.waitFor('!!document.querySelector(".composer-chip[data-ref=file]")', 'selected file')
    await app.type('and @desi')
    await app.waitFor(choice + '==="design notes/"', 'matched folder')
    await app.press('Tab')
    await app.waitFor(choice + '==="design notes/appChrome.ts"', 'contents of quoted folder')
    await app.type('br')
    await app.waitFor(choice + '==="design notes/brief notes.md"', 'filtered folder')
    await app.press('Enter')
    await app.waitFor('document.querySelectorAll(".composer-chip[data-ref=file]").length===2', 'second file')
    await app.press('Enter')
    await app.waitFor(
      'document.querySelector(".response-text")?.textContent.includes("Included both files.")',
      'answer',
    )
    const request = w.requests().find(item => item.body['tools'])
    expect(JSON.stringify(request?.body['messages'])).toContain(
      'Check @file:`design notes/appChrome.ts` and @file:`design notes/brief notes.md`',
    )
    expect(JSON.stringify(request?.body['messages'])).toContain('export const ok = 42')
    expect(JSON.stringify(request?.body['messages'])).toContain('## A draft')
    expect(await app.text('.prompt-rich')).not.toContain('export const ok = 42')
    expect(await app.text('.prompt-rich')).not.toContain('## A draft')
    expect(await app.eval('document.querySelectorAll(".prompt-rich button[data-ref=file]").length')).toBe(2)
  })
})
