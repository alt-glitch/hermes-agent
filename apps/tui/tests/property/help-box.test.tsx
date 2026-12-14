/**
 * The `?` quick help as a user sees it: the Solid view rendered on OpenTUI's test renderer from `helpRows`, at a
 * roomy size and at one too short for every key (the keys past the room are left out; the box stays closed).
 */
import { afterEach, expect, test } from 'bun:test'
import { testRender } from '@opentui/solid'
import { Strings } from '../../src/strings'
import { HelpBox } from '../../src/ui/help'
import { NIGHT } from '../../src/views/palette'
import { helpRows } from '../../src/views/help'

let destroy: (() => void) | null = null
afterEach(() => {
  destroy?.()
  destroy = null
})

async function frame(width: number, height: number): Promise<string[]> {
  const lines = helpRows(NIGHT, new Strings(), width - 1, height)
  const setup = await testRender(() => <HelpBox frame={{ lines }} />, { width, height })
  destroy = () => setup.renderer.destroy()
  await setup.renderOnce()
  return setup
    .captureCharFrame()
    .split('\n')
    .map(row => row.trimEnd())
    .filter(row => row !== '')
}

test('the quick help lists the common commands and the keys inside one closed box', async () => {
  const rows = await frame(100, 40)
  expect(rows[0]).toMatch(/^╭─+╮$/)
  expect(rows.at(-1)).toMatch(/^╰─+╯$/)
  const width = [...(rows[0] ?? '')].length
  for (const row of rows) expect([...row].length).toBe(width)
  const text = rows.join('\n')
  expect(text).toContain('? quick help')
  expect(text).toContain('Common commands')
  expect(text).toMatch(/\/find\s+find in this conversation/)
  expect(text).toMatch(/Ctrl\+Z\s+\S/)
})

test('with little room the last keys are left out and the box is still closed', async () => {
  const rows = await frame(80, 16)
  expect(rows.length).toBeLessThanOrEqual(16)
  expect(rows.at(-1)).toMatch(/^╰─+╯$/)
  const text = rows.join('\n')
  expect(text).toContain('Ctrl+C')
  expect(text).not.toContain('Ctrl+Z')
})
