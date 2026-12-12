/** The draft, a stored chat and another profile have three distinct owners. */
import { expect, test } from 'bun:test'
import { appendFileSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard, sendPrompt } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

const model = '.portal-composer-model'
const effort = '.portal-composer-pill[aria-label^="Effort:"]'

const open = async (app: AppWindow, selector: string) => {
  await app.waitFor(`!!document.querySelector('${selector}')`, selector)
  await app.eval(`document.querySelector('${selector}').focus()`)
  await app.press('Enter')
}

const choose = async (app: AppWindow, trigger: string, label: string, expected: string) => {
  await open(app, trigger)
  const row = trigger === model ? '.model-menu-name' : '.effort-menu-item .menu-label'
  const option = `[...document.querySelectorAll('${row}')].find(el => el.textContent === '${label}')`
  await app.waitFor(`!!(${option})`, label)
  await app.eval(`(${option}).parentElement.click()`)
  await app.waitFor(`document.querySelector('${trigger}')?.textContent === '${expected}'`, expected)
}

test('portal: model and effort follow the chat while draft defaults stay with their agent', async () => {
  const world = await World.create([{ text: 'First response.' }, { text: 'Second response.' }], {
    aux: 'Research notes',
  })
  try {
    const home = join(world.home, 'config.yaml')
    appendFileSync(home, 'gateway:\n  multiplex_profiles: true\n')
    const original = readFileSync(home, 'utf8')
    const profile = join(world.home, 'profiles', 'research')
    mkdirSync(profile, { recursive: true })
    const config = join(profile, 'config.yaml')
    writeFileSync(join(profile, '.env'), 'LAB_KEY=synthetic\n')
    writeFileSync(
      config,
      `model: {provider: 'custom:lab', default: lab-small}
agent: {reasoning_effort: high}
providers:
  lab:
    base_url: ${world.baseUrl}
    key_env: LAB_KEY
    models: [lab-small, lab-medium, lab-large]
`,
    )
    const app = await world.launch()
    let route = ''
    await guard(world, app, 'session-model', async () => {
      await open(app, '[role="combobox"][aria-label^="New chat in"]')
      await open(app, '[role="option"][aria-label^="Research"]')
      await app.waitFor(`document.querySelector('${model}')?.textContent === 'Lab Small'`, 'Research catalog')
      await app.waitFor(`document.querySelector('${effort}')?.textContent === 'High'`, 'Research effort')
      await choose(app, model, 'Lab Medium', 'Lab Medium')
      await choose(app, effort, 'Low', 'Low')
      await sendPrompt(app, 'portal', 'Start the research')
      await app.waitFor("document.body.innerText.includes('First response.')", 'first reply')
      route = await app.waitFor<string>(
        "location.hash.includes('profile=research') && location.hash",
        'Research session',
      )
      const defaults = readFileSync(config, 'utf8')
      expect(defaults).toContain('default: lab-medium')
      expect(defaults).toContain('reasoning_effort: low')
      await choose(app, model, 'Lab Large', 'Lab Large')
      await choose(app, effort, 'High', 'High')
      await sendPrompt(app, 'portal', 'Continue the research')
      await app.waitFor("document.body.innerText.includes('Second response.')", 'second reply')
      const requests = world.requests().filter(request => request.body['stream'] === true)
      expect(requests.map(({ body }) => [body['model'], body['reasoning_effort']])).toEqual([
        ['lab-medium', 'low'],
        ['lab-large', 'high'],
      ])
      expect(readFileSync(config, 'utf8')).toBe(defaults)
      expect(readFileSync(home, 'utf8')).toBe(original)
    })
    const resumed = await world.launch()
    await guard(world, resumed, 'resumed-model', async () => {
      await resumed.eval(`location.hash = ${JSON.stringify(route)}`)
      await resumed.waitFor(
        `document.querySelector('${model}')?.textContent === 'Lab Large'`,
        'restored model',
      )
      await resumed.waitFor(`document.querySelector('${effort}')?.textContent === 'High'`, 'restored effort')
      await choose(resumed, effort, 'Use Settings default', 'Low')
      expect(readFileSync(home, 'utf8')).toBe(original)
    })
  } finally {
    world.close()
  }
}, 120_000)
