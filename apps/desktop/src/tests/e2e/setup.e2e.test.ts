/**
 * Everything before the app is usable, in the real app: a machine without Hermes offers the
 * install and runs it stage by stage (a stand-in installer whose launcher runs the real backend);
 * a backend that will not start shows the failure screen, and Retry recovers once it can; a home
 * without a model provider shows the setup card, and a local endpoint set up through it is what
 * the backend then chats with.
 */

import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { HERMES, World, type AppWindow } from './world'
import { candidateKeys } from './fixture/candidates'

const FIXTURE = join(import.meta.dir, 'fixture')

let world: World | undefined

afterEach(() => {
  world?.close()
  world = undefined
})

const inspect = async (window: AppWindow, name: string, run: () => Promise<void>): Promise<void> => {
  const dir = world?.dir ?? '/tmp'
  try {
    await run()
  } catch (error) {
    await window.screenshot(`${dir}/${name}-fail.png`).catch(() => undefined)
    throw new Error(`${String(error)}\n${window.page.logs.join('\n')}\n${world?.output.slice(-3000) ?? ''}`, {
      cause: error,
    })
  } finally {
    window.close()
    window.process?.kill('SIGKILL')
  }
}

const shows = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`

/** Clicks the button whose text is `label`. */
const press = (window: AppWindow, label: string): Promise<void> =>
  window.waitFor(
    `(() => { const b = [...document.querySelectorAll('button')].find(b => b.innerText.trim().startsWith(${JSON.stringify(label)})); if (!b || b.disabled) return false; b.click(); return true })()`,
    `the ${label} button`,
  )

/** Focuses the input with this placeholder and types into it. */
const fill = async (window: AppWindow, placeholder: string, text: string): Promise<void> => {
  await window.waitFor(
    `(() => { const i = document.querySelector('input[placeholder=${JSON.stringify(placeholder)}]'); if (!i) return false; i.focus(); return true })()`,
    `the ${placeholder} field`,
  )
  await window.type(text)
}

test('no Hermes installed: the install choice, the stages with their output, then the app', async () => {
  world = await World.create([{ text: 'unused' }])
  const window = await world.launch({
    env: {
      HERMES_DESKTOP_HERMES: '',
      HERMES_DESKTOP_IGNORE_EXISTING: '1',
      HERMES_DESKTOP_INSTALLER: join(FIXTURE, 'install.sh'),
      SETUP_HERMES: HERMES,
      SETUP_INSTALL_PAUSE: '1',
    },
  })
  await inspect(window, 'install', async () => {
    await window.waitFor(shows('Set up Hermes Desktop'), 'the install choice')
    await window.screenshot(`${world?.dir}/install-choice.png`)
    await press(window, 'Install Hermes locally')
    await window.waitFor(shows('Setting up Hermes Agent'), 'the installer screen')
    await window.waitFor(shows('Repository'), 'the stages')
    await press(window, 'Show installer output')
    await window.waitFor(shows('setup stand-in: repository starting'), "the installer's own output")
    await window.screenshot(`${world?.dir}/installing.png`)
    // Main starts the backend the install put in place; the app opens on it.
    expect(await window.waitFor<string>('document.documentElement.dataset.shell', 'the shell')).toBe('portal')
    await window.waitFor('!!document.querySelector(".portal-shell")', 'the portal shell', 60_000)
  })
}, 120_000)

test('a failing install says which stage failed and offers the retry', async () => {
  world = await World.create([{ text: 'unused' }])
  const window = await world.launch({
    env: {
      HERMES_DESKTOP_HERMES: '',
      HERMES_DESKTOP_IGNORE_EXISTING: '1',
      HERMES_DESKTOP_INSTALLER: join(FIXTURE, 'install.sh'),
      SETUP_HERMES: HERMES,
      SETUP_INSTALL_FAIL: 'command',
    },
  })
  await inspect(window, 'install-failed', async () => {
    await press(window, 'Install Hermes locally')
    await window.waitFor(shows('Installation failed'), 'the failure')
    await window.waitFor(shows('the stand-in failed command'), 'the reason')
    // The output opens by itself on a failure.
    await window.waitFor(shows('setup stand-in: command on stderr'), 'the output')
    await window.waitFor(shows('Reload and retry'), 'the retry')
    await window.screenshot(`${world?.dir}/install-failed.png`)
  })
}, 120_000)

test('a backend that will not start: the cause, then Retry once it can', async () => {
  world = await World.create([{ text: 'unused' }])
  const fixed = join(world.dir, 'fixed')
  const window = await world.launch({
    env: {
      HERMES_DESKTOP_HERMES: join(FIXTURE, 'hermes-flaky.sh'),
      SETUP_HERMES: HERMES,
      SETUP_FIXED: fixed,
    },
  })
  await inspect(window, 'failure', async () => {
    await window.waitFor(shows("Hermes couldn't start"), 'the failure screen')
    await window.waitFor(shows("Hermes couldn't write to its data folder (permission problem)."), 'the cause')
    await window.screenshot(`${world?.dir}/failure.png`)
    writeFileSync(fixed, '')
    await press(window, 'Retry')
    await window.waitFor('!!document.querySelector(".portal-shell")', 'the app after Retry', 60_000)
  })
}, 120_000)

test('a full disk calls for space and Retry without reinstalling Hermes', async () => {
  world = await World.create([])
  const fixed = join(world.dir, 'freed-space')
  const window = await world.launch({
    env: {
      HERMES_DESKTOP_HERMES: join(FIXTURE, 'hermes-flaky.sh'),
      SETUP_HERMES: HERMES,
      SETUP_FIXED: fixed,
      SETUP_FULL: '1',
    },
  })
  await inspect(window, 'disk-full', async () => {
    await window.waitFor(shows("Hermes couldn't start"), 'the failure screen')
    expect(await window.eval(shows('The disk is full, so Hermes could not start.'))).toBe(true)
    expect(await window.eval(shows('free some space, then try again'))).toBe(true)
    expect(await window.eval(shows('Repair install'))).toBe(false)
    await window.screenshot(`${world?.dir}/disk-full.png`)
    writeFileSync(fixed, '')
    await press(window, 'Retry')
    await window.waitFor('!!document.querySelector(".portal-shell")', 'the app after freeing space', 60_000)
  })
}, 120_000)

test('a first start that upgrades a large history says so and opens the app when it is done', async () => {
  world = await World.create([])
  const fixed = join(world.dir, 'upgraded')
  const window = await world.launch({
    env: {
      HERMES_DESKTOP_HERMES: join(FIXTURE, 'hermes-flaky.sh'),
      SETUP_HERMES: HERMES,
      SETUP_FIXED: fixed,
      SETUP_UPGRADING: '1',
    },
  })
  await inspect(window, 'upgrading', async () => {
    await window.waitFor(shows('Hermes is updating your chat history for this version.'), 'the upgrade wait')
    expect(await window.eval(shows("Hermes couldn't start"))).toBe(false)
    await window.screenshot(`${world?.dir}/upgrading.png`)
    writeFileSync(fixed, '')
    // No Retry: the window keeps attaching while the backend upgrades, and opens once it serves.
    await window.waitFor('!!document.querySelector(".portal-shell")', 'the app after the upgrade', 60_000)
  })
}, 120_000)

// The Portal rail also has “Connections” and “Connected” behind the setup card.
const connectEndpoint = async (window: AppWindow): Promise<void> => {
  await window.waitFor(
    `document.querySelector('.setup-save button:enabled')?.innerText.trim() === 'Connect'`,
    'the endpoint Connect button',
  )
  await window.click('.setup-save button')
}

const portalSetup = `document.querySelector('.setup-card h1')?.textContent === "Let's set up your agent"`

test('no provider: the setup card, a local endpoint set up through it, and the backend chats with it', async () => {
  world = await World.create([{ text: 'Hello through the endpoint the card set up.' }, { text: 'Title' }], {
    configured: false,
  })
  const window = await world.launch()
  await inspect(window, 'no-provider', async () => {
    await window.waitFor(portalSetup, 'the setup card in Portal')
    await window.screenshot(`${world?.dir}/setup-card.png`)
    await press(window, 'I have an API key')
    await press(window, 'Local / custom endpoint')
    await fill(window, 'http://127.0.0.1:8000/v1', world?.baseUrl ?? '')
    await fill(window, 'Model name (e.g. command-a-plus-05-2026)', 'fake-model')
    await connectEndpoint(window)
    await window.waitFor(`!document.querySelector('.setup-card')`, 'the card to go')
    await window.screenshot(`${world?.dir}/after-setup.png`)
  })
  const config = readFileSync(join(world.home, 'config.yaml'), 'utf8')
  expect(config).toContain('provider: custom')
  expect(config).toContain(world.baseUrl)
  // What the card wrote is what the backend runs on: a chat reaches the fake model through it.
  const chat = spawnSync(HERMES, ['chat', '-Q', '-q', 'Hello?'], {
    env: { ...process.env, HERMES_HOME: world.home, TZ: 'UTC' },
    cwd: world.home,
    encoding: 'utf8',
    timeout: 60_000,
  })
  expect(chat.stdout).toContain('Hello through the endpoint the card set up.')
  expect(world.requests().some(request => request.path.endsWith('/chat/completions'))).toBe(true)
}, 120_000)

test('portal: an unavailable named provider opens setup and switching endpoints removes stale routing fields', async () => {
  const local = await World.create([{ text: 'unused' }], { configured: false })
  world = local
  const config = join(local.home, 'config.yaml')
  writeFileSync(
    config,
    `model:
  provider: deepseek
  default: missing-key
  headers: {X-Private: synthetic-header}
  keyEnv: OLD_ROUTE_KEY
  apiMode: chat_completions
`,
  )
  const window = await local.launch()
  await inspect(window, 'disconnected-provider', async () => {
    await window.waitFor(portalSetup, 'first run with no usable key')
    await press(window, 'I have an API key')
    await press(window, 'Local / custom endpoint')
    await fill(window, 'http://127.0.0.1:8000/v1', local.baseUrl)
    await fill(window, 'Model name (e.g. command-a-plus-05-2026)', 'fake-model')
    await connectEndpoint(window)
    await window.waitFor('!document.querySelector(".setup-card")', 'ready local route')
    expect(readFileSync(config, 'utf8')).not.toMatch(/synthetic-header|OLD_ROUTE_KEY|apiMode/)
    expect(readFileSync(config, 'utf8')).toContain(local.baseUrl)
    expect(local.requests()).toHaveLength(0)
  })
}, 120_000)

const pickProvider = async (window: AppWindow, label: string) => {
  await window.eval(
    `[...document.querySelectorAll(".setup-option")].find(b=>b.innerText.startsWith(${JSON.stringify(label)})).focus()`,
  )
  await window.press('Enter')
  await window.waitFor(
    `document.querySelector(".setup-option[data-selected]")?.innerText.startsWith(${JSON.stringify(label)})`,
    'selected ' + label,
  )
}
test('portal: keyboard provider selection focuses the new field and separates URL and private drafts', async () => {
  world = await World.create([], { configured: false })
  const window = await world.launch()
  await inspect(window, 'key-focus', async () => {
    await window.waitFor(portalSetup, 'first run')
    await press(window, 'I have an API key')
    const first = 'document.querySelector(".setup-entry input")'
    await window.waitFor(
      first + '?.type==="password" && document.activeElement===' + first,
      'first key field',
    )
    await window.type('first-private-key')
    await pickProvider(window, 'Local / custom endpoint')
    await window.screenshot(world?.dir + '/local-key-portal.png')
    expect(await window.eval('document.activeElement===' + first)).toBe(true)
    expect(await window.eval(first + '.type')).toBe('text')
    expect(await window.eval(first + '.value')).toBe('')
    expect(await window.eval(first + '.getAttribute("aria-label")')).toBe('Endpoint URL')
    await window.type('http://127.0.0.1:8000/v1')
    await fill(window, 'API key (optional — only if your endpoint requires one)', 'second-private-key')
    await pickProvider(window, 'OpenRouter')
    expect(await window.eval('document.activeElement===' + first)).toBe(true)
    expect(await window.eval(first + '.type')).toBe('password')
    expect(await window.eval(first + '.value')).toBe('')
    expect(await window.eval('document.body.innerText')).not.toContain('private-key')
    expect(world?.requests()).toHaveLength(0)
  })
}, 120_000)

test('portal: discover a local endpoint on explicit Connect and keep its resolved route', async () => {
  const calls: string[] = []
  const server = Bun.serve({
    hostname: '127.0.0.1',
    port: 0,
    fetch(request) {
      const path = new URL(request.url).pathname
      calls.push(request.method + ' ' + path)
      if (request.headers.get('authorization') !== 'Bearer demo-only')
        return new Response(null, { status: 401 })
      if (path === '/v1/models')
        return Response.json({ data: [{ id: 'first-local' }, { id: 'other-local' }] })
      if (path === '/v1/chat/completions') return Response.json({})
      return new Response(null, { status: 404 })
    },
  })
  try {
    const base = 'http://127.0.0.1:' + server.port
    const local = await World.create([], { configured: false })
    world = local
    const window = await local.launch()
    await inspect(window, 'key-probe', async () => {
      await window.waitFor(portalSetup, 'first run')
      await press(window, 'I have an API key')
      await press(window, 'Local / custom endpoint')
      await fill(window, 'http://127.0.0.1:8000/v1', base)
      await fill(window, 'API key (optional — only if your endpoint requires one)', 'demo-only')
      expect(calls).toEqual([])
      expect(await window.eval('document.querySelector(".setup-save button").disabled')).toBe(false)
      await window.click('.setup-save button')
      await window.waitFor('!document.querySelector(".setup-card")', 'discovered local endpoint')
      const config = readFileSync(join(local.home, 'config.yaml'), 'utf8')
      expect(config).toContain('provider: custom')
      expect(config).toContain(base + '/v1')
      expect(config).toContain('first-local')
      expect(calls).toEqual(['GET /models', 'GET /v1/models', 'POST /v1/chat/completions'])
    })
  } finally {
    await server.stop(true)
  }
}, 120_000)

test('portal: setup saves the selected API key and route without probing a provider', async () => {
  const local = await World.create([], { configured: false })
  world = local
  const session = await local.launch()
  await inspect(session, 'key-route', async () => {
    await session.waitFor(portalSetup, 'first run')
    await press(session, 'I have an API key')
    await pickProvider(session, 'OpenRouter')
    await session.type('synthetic-key')
    await fill(session, 'Model name (e.g. command-a-plus-05-2026)', 'sample-model')
    await connectEndpoint(session)
    await session.waitFor('!document.querySelector(".setup-card")', 'API route ready')
    const config = readFileSync(join(local.home, 'config.yaml'), 'utf8')
    expect(config).toContain('provider: openrouter')
    expect(config).toContain('sample-model')
    expect(config).not.toContain('synthetic-key')
    expect(readFileSync(join(local.home, '.env'), 'utf8')).toContain('OPENROUTER_API_KEY')
    expect(local.requests()).toEqual([])
  })
}, 120_000)

test('portal: first run offers catalog keys and only the selected provider’s suggested models', async () => {
  const local = await World.create([], { configured: false })
  world = local
  const session = await local.launch()
  await inspect(session, 'catalog-key', async () => {
    await session.waitFor(portalSetup, 'first run')
    await press(session, 'I have an API key')
    await session.waitFor('!!document.querySelector(".setup-options")', 'provider keys')
    const labels = await session.eval<string[]>(
      '[...document.querySelectorAll(".setup-option-name")].map(el=>el.textContent.trim())',
    )
    expect(labels.slice(0, 6)).toEqual([
      'Fireworks AI',
      'OpenRouter',
      'OpenAI',
      'Google Gemini',
      'xAI Grok',
      'Local / custom endpoint',
    ])
    expect(labels).toContain('DeepSeek')
    expect(labels.filter(label => label === 'OpenRouter')).toHaveLength(1)
    expect(labels).not.toContain('Nous Portal')
    expect(labels).not.toContain('OpenAI Codex')
    await session.page.call('Emulation.setDeviceMetricsOverride', {
      width: 405,
      height: 720,
      deviceScaleFactor: 1,
      mobile: false,
    })
    await session.waitFor('innerWidth === 405', 'narrow setup viewport')
    const grid = 'document.querySelector(".setup-options")'
    await session.screenshot(join(local.dir, 'api-narrow-portal.png'))
    expect(await session.eval(grid + '.scrollWidth<=' + grid + '.clientWidth')).toBe(true)
    expect(await session.eval('getComputedStyle(' + grid + ').gridTemplateColumns.split(" ").length')).toBe(1)
    expect(
      await session.eval(
        'document.querySelector(".setup-card").scrollWidth<=document.querySelector(".setup-card").clientWidth',
      ),
    ).toBe(true)
    await session.page.call('Emulation.clearDeviceMetricsOverride', {})
    await session.waitFor('innerWidth > 640', 'restored setup viewport')
    await pickProvider(session, 'DeepSeek')
    const model = 'document.querySelector(".setup-entry input[aria-label=\\"Default model\\"]")'
    await session.waitFor(model + '?.list?.options.length>0', 'DeepSeek models')
    expect(
      await session.eval('[...' + model + '.list.options].every(row=>row.value.startsWith("deepseek-"))'),
    ).toBe(true)
    const selected = await session.eval<string>(model + '.list.options[0].value')
    await session.screenshot(join(local.dir, 'api-catalog-portal.png'))
    await session.type('synthetic-catalog-key')
    await session.click('.setup-save button')
    await session.waitFor('!document.querySelector(".setup-card")', 'saved suggested route')
    const config = readFileSync(join(local.home, 'config.yaml'), 'utf8')
    expect(config).toContain('provider: deepseek')
    expect(config).toContain(selected)
    expect(config).not.toContain('synthetic-catalog-key')
    expect(readFileSync(join(local.home, '.env'), 'utf8')).toContain('DEEPSEEK_API_KEY')
    expect(local.requests()).toEqual([])
  })
}, 120_000)

test('portal: accepting a conversion cannot save a private API key', async () => {
  const local = await World.create([], { configured: false })
  world = local
  const session = await local.launch()
  await inspect(session, 'candidate-setup', async () => {
    await session.waitFor(portalSetup, 'first run')
    await press(session, 'I have an API key')
    await pickProvider(session, 'DeepSeek')
    await session.type('synthetic-candidate-credential')
    await session.waitFor('!document.querySelector(".setup-save button").disabled', 'a usable model')
    expect(await session.eval(candidateKeys('Enter'))).toEqual([true, true, true])
    expect(await session.eval('document.querySelector(".setup-save button")?.disabled')).toBe(false)
    await session.press('Enter')
    await session.waitFor('!document.querySelector(".setup-card")', 'saved after explicit Enter')
    expect(readFileSync(join(local.home, '.env'), 'utf8')).toContain('DEEPSEEK_API_KEY')
    expect(local.requests()).toHaveLength(0)
  })
}, 120_000)
