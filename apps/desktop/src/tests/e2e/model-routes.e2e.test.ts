/** A saved route belongs to its profile. Switching away from a direct endpoint drops its key. */
import { expect, test } from 'bun:test'
import { appendFileSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { World, until, type AppWindow } from './world'

const fill = async (window: AppWindow, selector: string, text: string) => {
  await window.waitFor(`!!document.querySelector("${selector}")`, 'route input')
  await window.eval(`document.querySelector("${selector}").select()`)
  await window.type(text)
}
const enabled = async (window: AppWindow, selector: string) => {
  await window.waitFor(`!!document.querySelector("${selector}:enabled")`, selector)
  await window.click(selector)
}

test(`portal: change auxiliary models, clear a direct subagent endpoint and edit a named preset`, async () => {
  const world = await World.create([{ text: 'unused' }])
  try {
    const config = join(world.home, 'config.yaml')
    appendFileSync(
      config,
      `auxiliary:
  vision:
    provider: custom
    model: initial-vision
    timeout: 119
delegation:
  base_url: http://127.0.0.1:1/v1
  api_key: synthetic-private
  default_headers: {Authorization: synthetic-header}
  key_env: OLD_KEY_ENV
  max_iterations: 19
`,
    )
    const window = await world.launch({
      env: { HOME: world.dir },
    })
    const page = (name: string) => window.eval(`location.hash='#/settings?tab=config:model&page=${name}'`)
    const saved = (needle: string) =>
      until(() => (readFileSync(config, 'utf8').includes(needle) ? true : null), 10_000, needle)
    await page('auxiliary')
    const vision = '.s-route[data-task=vision]'
    await window.waitFor(
      `document.querySelector('${vision}')?.innerText.includes('initial-vision')`,
      'saved vision route',
    )
    await enabled(window, vision + ' .s-row button:last-child')
    await fill(window, vision + ' .s-route-edit input:nth-of-type(2)', 'fixture-vision')
    expect(readFileSync(config, 'utf8')).toContain('initial-vision')
    await enabled(window, vision + ' .s-route-edit .s-actions button:last-child')
    await saved('fixture-vision')
    await window.waitFor(
      `document.querySelector('${vision}')?.innerText.includes('fixture-vision')`,
      'applied vision model',
    )
    expect(readFileSync(config, 'utf8')).toContain('timeout: 119')
    await page('delegation')
    const child = '.s-route[data-task=delegation]'
    await enabled(window, child + ' .s-row button:first-child')
    await window.waitFor(
      `document.querySelector('${child} .s-route-edit')?.innerText.includes('clears the direct endpoint')`,
      'explicit endpoint removal',
    )
    expect(readFileSync(config, 'utf8')).toContain('synthetic-private')
    await enabled(window, child + ' .s-route-edit .s-actions button:last-child')
    await until(
      () => (readFileSync(config, 'utf8').includes('synthetic-private') ? null : true),
      10_000,
      'removed endpoint key',
    )
    expect(readFileSync(config, 'utf8')).not.toContain('synthetic-header')
    expect(readFileSync(config, 'utf8')).not.toContain('OLD_KEY_ENV')
    expect(readFileSync(config, 'utf8')).toContain('max_iterations: 19')
    await page('moa')
    await fill(window, ".s-preset input[aria-label='new preset']", 'fixture-mix')
    await enabled(window, '.s-preset .s-card > .s-route-inputs button')
    await saved('fixture-mix')
    await enabled(window, '.s-preset .s-card > .s-actions:nth-last-of-type(2) button:nth-of-type(2)')
    await saved('default_preset: fixture-mix')
    await enabled(window, '.s-preset .s-card > .s-actions:nth-last-of-type(2) button:first-child')
    await enabled(window, '.s-preset [role=alert] button:last-child')
    await until(
      () => (readFileSync(config, 'utf8').includes('fixture-mix') ? null : true),
      10_000,
      'removed custom preset and reset default',
    )
    window.close()
  } finally {
    world.close()
  }
}, 120_000)

const choose = async (window: AppWindow, name: string, item: string) => {
  const trigger = `.s-choice[aria-label='${name}']`
  const option = `[...document.querySelectorAll('.s-choice-item')].find(option=>option.textContent.toLowerCase().includes('${item}'))`
  await window.waitFor(`!!document.querySelector("${trigger}")`, name)
  await window.eval(`document.querySelector("${trigger}").focus()`)
  await window.press('Enter')
  await window.waitFor(`!!${option}`, item)
  await window.eval(`${option}.focus()`)
  await window.press('Enter')
  await window.waitFor("!document.querySelector('.s-choice-menu')", 'choice accepted')
}

test(`portal: connect a missing model key, apply an unlisted model and set context size`, async () => {
  const world = await World.create([{ text: 'unused' }])
  try {
    const config = join(world.home, 'config.yaml')
    appendFileSync(config, 'auxiliary:\n  vision: {provider: custom, model: initial-vision}\n')
    const window = await world.launch({
      env: { HOME: world.dir },
    })
    await window.eval("location.hash='#/settings?tab=config:model&page=main'")
    await choose(window, 'Provider', 'deepseek')
    await choose(window, 'Model', 'custom model')
    await fill(window, ".s-input[aria-label='Model']", 'manual-model')
    await enabled(window, '.s-apply-row button:first-child')
    await fill(window, '.s-model-provider input[type=password]', 'synthetic-private-key')
    await enabled(window, '.s-model-provider button[type=submit]')
    await window.waitFor("!document.querySelector('.s-model-provider')", 'configured key')
    expect(readFileSync(join(world.home, '.env'), 'utf8')).toContain('DEEPSEEK_API_KEY=synthetic-private-key')
    expect(readFileSync(config, 'utf8')).toContain('fake-model')
    await enabled(window, '.s-apply-row button[data-tone=primary]')
    await until(
      () => (readFileSync(config, 'utf8').includes('manual-model') ? true : null),
      10_000,
      'applied custom model',
    )
    await window.waitFor(
      "document.querySelector('.s-pin-notice [role=status]')?.innerText.includes('custom')",
      'notice after switching main away from the pinned provider',
    )
    expect(await window.eval("document.querySelectorAll('.s-pin-notice button').length")).toBe(1)
    const saved = readFileSync(config, 'utf8')
    expect(saved).toContain('provider: deepseek')
    expect(saved).not.toContain('synthetic-private-key')
    expect(saved).not.toContain('base_url:')
    await fill(window, '.s-row input.s-number', '24576')
    await window.press('Enter')
    await until(
      () => (readFileSync(config, 'utf8').includes('context_length: 24576') ? true : null),
      10_000,
      'context size',
    )
    expect(readFileSync(config, 'utf8')).not.toContain('model_context_length')
    window.close()
  } finally {
    world.close()
  }
}, 120_000)

test('portal: mixture provider status follows the selected agent through a saved edit', async () => {
  const world = await World.create([{ text: 'unused' }])
  try {
    const directory = join(world.home, 'profiles', 'research')
    mkdirSync(directory, { recursive: true })
    const config = join(directory, 'config.yaml')
    const read = () => readFileSync(config, 'utf8')
    const seeded = `moa:
  presets:
    default:
      enabled: true
      reference_models:
        - {provider: CLAUDE, model: manual}
        - {provider: custom, model: local}
        - {provider: bedrock, model: sdk}
        - {provider: unknown, model: plugin}
        - {provider: OpenRouter, model: connected}
      aggregator: {provider: deepseek, model: main}
`
    writeFileSync(config, seeded)
    writeFileSync(join(directory, '.env'), 'OPENROUTER_API_KEY=synthetic-fixture\n')
    const window = await world.launch({
      env: { HOME: world.dir },
    })
    const page = 'location.hash="#/settings?tab=config:model&page=moa&agentProfile=research&connection=local"'
    await window.eval(page)
    const links = '.s-preset .s-text-button'
    await window.waitFor(
      `document.querySelectorAll('${links}').length===2`,
      'only connectable providers without credentials',
    )
    expect(await window.text('.s-preset [data-ref="0"]')).toContain('Not connected')
    expect(await window.text('.s-preset [data-aggregator]')).toContain('Open Providers')
    expect(read()).toBe(seeded)
    await window.click('.s-preset [role=switch]')
    await window.waitFor(
      `document.querySelector('${links}')?.innerText.includes('Apply')`,
      'save pending edits before leaving',
    )
    await window.click(links)
    await window.waitFor(
      `location.hash.includes('tab=providers') && document.querySelector('[data-scope-loud]')?.innerText.includes('research')`,
      'the same agent’s providers',
    )
    expect(read()).toContain('enabled: false')
    expect(readFileSync(join(world.home, 'config.yaml'), 'utf8')).not.toContain('reference_models')
    await window.eval('history.back()')
    await window.waitFor(
      `document.querySelector('.s-preset [role=switch]')?.getAttribute('aria-checked')==='false'`,
      'Back to the saved preset',
    )
    window.close()
  } finally {
    world.close()
  }
}, 120_000)

const auxiliaryPage = (window: AppWindow, agent: string) =>
  window.eval(
    `location.hash='#/settings?tab=config:model&page=auxiliary&connection=local&agentProfile=${agent}'`,
  )

test('portal: acknowledging an auxiliary pin survives restart for that agent until the route changes', async () => {
  const world = await World.create([{ text: 'unused' }])
  try {
    const config = join(world.home, 'config.yaml')
    appendFileSync(
      config,
      'auxiliary:\n  vision: {provider: openrouter, model: original-vision, timeout: 119}\n',
    )
    const directory = join(world.home, 'profiles', 'research')
    mkdirSync(directory, { recursive: true })
    const other = join(directory, 'config.yaml')
    const original = readFileSync(config, 'utf8')
    writeFileSync(other, original)
    const warning = "document.querySelector('.s-pin-notice [role=status]')?.innerText.includes('openrouter')"
    const vision = '.s-route[data-task=vision]'
    const env = { HOME: world.dir }
    const first = await world.launch({ env })
    await auxiliaryPage(first, 'default')
    await first.waitFor(warning, 'pin on a different provider')
    await enabled(first, '.s-pin-notice button:last-child')
    await first.waitFor("!document.querySelector('.s-pin-notice [role=status]')", 'acknowledged')
    await auxiliaryPage(first, 'research')
    await first.waitFor(warning, 'same pin on the other agent still warns')
    first.close()
    first.process?.kill('SIGKILL')

    const next = await world.launch({ env })
    await auxiliaryPage(next, 'default')
    await next.waitFor(
      `document.querySelector('${vision}')?.innerText.includes('original-vision')`,
      'persisted route',
    )
    expect(await next.eval("!!document.querySelector('.s-pin-notice [role=status]')")).toBe(false)
    await enabled(next, vision + ' .s-row button:last-child')
    await fill(next, vision + ' .s-route-edit input:nth-of-type(2)', 'updated-vision')
    await enabled(next, vision + ' .s-route-edit .s-actions button:last-child')
    await next.waitFor(warning, 'editing a pinned model restores the warning')
    expect(readFileSync(config, 'utf8')).toContain('updated-vision')
    await enabled(next, '.s-pin-notice button:first-of-type')
    await enabled(next, '.s-route-edit .s-actions button:last-child')
    await next.waitFor("!document.querySelector('.s-pin-notice [role=status]')", 'reset to main')
    expect(readFileSync(config, 'utf8')).not.toContain('updated-vision')
    expect(readFileSync(config, 'utf8')).toContain('timeout: 119')
    expect(readFileSync(other, 'utf8')).toBe(original)
    next.close()
  } finally {
    world.close()
  }
}, 120_000)
