/** Setup is a scoped preferences and provider flow. No request or chat may result from checking it. */
import { expect, test } from 'bun:test'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { World, type AppWindow } from './world'

const press = async (window: AppWindow, label: string) => {
  const target = `[...document.querySelectorAll('button:enabled')].find(e => e.innerText.trim() === ${JSON.stringify(label)})`
  await window.waitFor(`!!${target}`, label)
  await window.eval(`${target}.click()`)
}

test('portal: manual setup resumes after a provider handoff and validates the selected profile before finishing', async () => {
  const world = await World.create([{ text: 'unused' }])
  try {
    const env = { HOME: world.dir }
    const directory = join(world.home, 'profiles', 'research')
    mkdirSync(directory, { recursive: true })
    const config = join(directory, 'config.yaml')
    const saved = 'model: {provider: deepseek, default: research-model}\n'
    writeFileSync(config, saved)
    const first = await world.launch({ env })
    await first.eval('location.hash="#/settings?tab=config:advanced&agentProfile=research&connection=local"')
    await press(first, 'Run again')
    await first.waitFor(
      "!!document.querySelector('.setup-guide[data-step=preferences]')",
      'guide preferences',
    )
    await press(first, 'Continue')
    await first.waitFor(
      "document.querySelector('.setup-guide [role=status]')?.innerText.includes('Connect a provider')",
      'unconfigured research agent',
    )
    expect(
      await first.eval("!!document.querySelector('.setup-guide button[data-tone=primary]:disabled')"),
    ).toBe(true)
    await press(first, 'Connect a provider')
    await first.waitFor(
      "location.hash.includes('tab=providers') && location.hash.includes('agentProfile=research')",
      'same agent',
    )
    first.close()
    first.process?.kill('SIGKILL')
    const key = join(directory, '.env')
    writeFileSync(key, 'DEEPSEEK_API_KEY=synthetic-setup\n')
    const next = await world.launch({ env })
    await next.eval('location.hash="#/settings?tab=providers&agentProfile=research&connection=local"')
    await press(next, 'Resume setup')
    const ready = "document.querySelector('.setup-guide')?.innerText.includes('research-model')"
    await next.waitFor(ready, 're-checked configured agent')
    writeFileSync(key, '')
    await press(next, 'Finish setup')
    await next.waitFor(
      "document.querySelector('.setup-guide [role=status]')?.innerText.includes('Connect a provider')",
      'removed credential blocks completion',
    )
    writeFileSync(key, 'DEEPSEEK_API_KEY=synthetic-setup\n')
    await press(next, 'Check readiness')
    await next.waitFor(ready, 'restored credential')
    await press(next, 'Finish setup')
    await next.waitFor("!document.querySelector('.setup-guide')", 'guide closed')
    expect(await next.eval("document.body.innerText.includes('Resume setup')")).toBe(false)
    expect(readFileSync(config, 'utf8')).toBe(saved)
    expect(readFileSync(join(world.home, 'config.yaml'), 'utf8')).toContain('fake-model')
    expect(world.requests().filter(request => request.path.includes('completions'))).toEqual([])
    next.close()
  } finally {
    world.close()
  }
}, 120_000)
