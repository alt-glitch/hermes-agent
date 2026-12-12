import { Database } from 'bun:sqlite'
import { afterEach, expect, test } from 'bun:test'
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { guard, sendPrompt } from './conversation.e2e.test'
import { World } from './world'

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
