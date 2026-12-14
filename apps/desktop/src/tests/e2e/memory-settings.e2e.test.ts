/** Settings > Memory with an external memory provider saved by main: external providers are not part of
 *  v1.0 (SPEC-v1 section 6, decision 10), so the page says so plainly and that built-in memory is used, the
 *  saved choice stays visible in the provider select, and editing other memory settings leaves the provider
 *  and its settings in config.yaml exactly as main wrote them. */
import { afterEach, beforeEach, expect, test } from 'bun:test'
import { appendFileSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

import { until, World, type AppWindow } from './world'

let world: World

beforeEach(async () => {
  world = await World.create([{ text: 'Hello from the fake model.' }])
})

afterEach(() => world?.close())

const run = async (window: AppWindow, name: string, body: () => Promise<void>): Promise<void> => {
  try {
    await body()
  } catch (error) {
    await window.screenshot(`${world.dir}/${name}-fail.png`).catch(() => undefined)
    throw new Error(`${String(error)}\n${window.page.logs.join('\n')}\n${world.output.slice(-3000)}`, {
      cause: error,
    })
  } finally {
    window.close()
    window.process?.kill('SIGKILL')
  }
}

const config = (): string => readFileSync(join(world.home, 'config.yaml'), 'utf8')

const SWITCH = '[role="switch"][aria-label="Persistent Memory"]'
const PAGE_TEXT = '(document.body.textContent ?? "")'
const LEFT_OUT =
  'honcho is not available in this version of Hermes. Built-in memory is used instead; your honcho settings are kept.'

test('portal: a saved honcho provider reads "not in this version", built-in memory is used, and its settings survive an edit', async () => {
  appendFileSync(
    join(world.home, 'config.yaml'),
    'memory:\n  provider: honcho\n  honcho:\n    workspace: invented-workspace\n',
  )
  const window = await world.launch()
  await run(window, 'memory-left-out', async () => {
    await window.waitFor('document.documentElement.dataset.shell === "portal"', 'the portal shell')
    await window.eval('location.hash = "#/settings?tab=config:memory"')
    await window.waitFor(`${PAGE_TEXT}.includes(${JSON.stringify(LEFT_OUT)})`, 'the left-out description')
    const text = await window.eval<string>(PAGE_TEXT)
    expect(text).toContain('not in this version')
    expect(text).not.toContain("couldn't read whether it is ready")
    // The select shows the saved provider rather than blanking it to "Built-in only".
    expect(
      await window.eval<string>(
        `[...document.querySelectorAll('[role="combobox"]')].map(node => node.textContent).join("|")`,
      ),
    ).toContain('honcho')

    expect(
      await window.waitFor<string>(
        `document.querySelector('${SWITCH}')?.getAttribute('aria-checked')`,
        'the switch',
      ),
    ).toBe('true')
    await window.click(SWITCH)
    await until(async () => /memory_enabled:\s*false/.test(config()) || null, 15_000, 'memory_enabled: false')
    expect(config()).toContain('provider: honcho')
    expect(config()).toContain('workspace: invented-workspace')
    // Still reported after the write (the status is read again on every save of the provider key).
    expect(await window.eval<string>(PAGE_TEXT)).toContain('not in this version')
  })
})
