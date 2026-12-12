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
      `model: {provider: 'custom:lab', default: lab-small, reasoning_effort: high}
agent: {reasoning_effort: medium}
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
      await sendPrompt(app, 'Start the research')
      await app.waitFor("document.body.innerText.includes('First response.')", 'first reply')
      route = await app.waitFor<string>(
        "location.hash.includes('profile=research') && location.hash",
        'Research session',
      )
      const defaults = readFileSync(config, 'utf8')
      expect(defaults).toContain('default: lab-medium')
      expect(defaults).toContain('reasoning_effort: low')
      expect(defaults).toContain('reasoning_effort: medium')
      await choose(app, model, 'Lab Large', 'Lab Large')
      await choose(app, effort, 'High', 'High')
      await sendPrompt(app, 'Continue the research')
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

test('portal: filter the model menu by provider and favorites, collapse and search a section', async () => {
  const world = await World.create([])
  try {
    const home = join(world.home, 'config.yaml')
    appendFileSync(
      home,
      `providers:\n  lab:\n    base_url: ${world.baseUrl}\n    models: [lab-small, lab-large]\n`,
    )
    const original = readFileSync(home, 'utf8')
    const app = await world.launch()
    await guard(world, app, 'model-filters', async () => {
      await open(app, model)
      await app.waitFor(
        '!!document.querySelector(\'.model-menu-source option[value="custom:lab"]\')',
        'second provider',
      )
      await app.eval(`const source = document.querySelector('.model-menu-source select')
        source.value = 'custom:lab'
        source.dispatchEvent(new Event('change', {bubbles:true}))`)
      const count = "document.querySelectorAll('.model-menu-row').length"
      await app.waitFor(`${count} === 2`, 'lab catalog')
      await app.click('.model-menu-provider')
      await app.waitFor(`${count} === 0`, 'collapsed lab group')
      await app.eval("document.querySelector('.model-menu-search input').focus()")
      await app.type('large')
      await app.waitFor(`${count} === 1`, 'matching model in collapsed group')
      await app.click('.model-menu-star')
      await app.waitFor(`${count} === 2`, 'favorite and provider rows')
      await app.eval("document.querySelector('.model-menu-search input').select()")
      await app.type('lab')
      await app.waitFor(`${count} === 3`, 'both models and one favorite')
      await open(app, '[aria-label="Filter models"]')
      await app.waitFor(
        "!!document.querySelector('.model-menu-filters [role=menuitemcheckbox]')",
        'favorites filter',
      )
      // The list can finish resizing after keyboard focus has entered the submenu.
      await app.eval(`document.querySelector('.model-menu-action').dispatchEvent(new PointerEvent('pointerout', {
        bubbles: true, pointerType: 'mouse', relatedTarget: document.querySelector('.model-menu')
      }))`)
      await app.click('.model-menu-filters [role=menuitemcheckbox]')
      await app.waitFor(`${count} === 1`, 'only the favorite')
      expect(await app.eval("document.querySelector('.model-menu-name').textContent")).toBe('Lab Large')
      expect(readFileSync(home, 'utf8')).toBe(original)
      expect(world.requests()).toHaveLength(0)
      await app.screenshot(join(world.dir, 'model-filters.png'))
    })
  } finally {
    world.close()
  }
}, 120_000)
