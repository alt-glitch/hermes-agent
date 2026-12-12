/** Both shells on a real gateway. All credentials are synthetic, all requests go to World. */
import { expect, test } from 'bun:test'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { until, World, type AppWindow } from './world'

const visit = async (window: AppWindow, path: string, selector: string): Promise<void> => {
  await window.eval(`location.hash = ${JSON.stringify('#/' + path)}`)
  await window.waitFor(`!!document.querySelector(${JSON.stringify(selector)})`, selector)
}

const fill = async (window: AppWindow, selector: string, value: string): Promise<void> => {
  await window.eval(`document.querySelector(${JSON.stringify(selector)}).select()`)
  await window.type(value)
}

const connectFixture = (auth: string): void => {
  writeFileSync(
    auth,
    JSON.stringify({
      credential_pool: {
        anthropic: [
          {
            id: 'sample',
            source: 'manual:hermes_pkce',
            auth_type: 'oauth',
            access_token: 'fictional-private',
          },
        ],
      },
    }),
  )
}

for (const shell of ['classic', 'portal'] as const) {
  const prefs = { 'hermes.desktop.agentShell.v1': String(shell === 'portal') }
  test(`${shell}: provider settings choose the first model from a connected account`, async () => {
    const world = await World.create([{ text: 'unused' }], { configured: false })
    try {
      connectFixture(join(world.home, 'auth.json'))
      const window = await world.launch({ prefs, env: { HOME: world.dir } })
      await window.waitFor('!!document.querySelector(".setup-featured")', 'the provider menu')
      await window.click('.setup-more')
      await window.waitFor(
        `[...document.querySelectorAll('.setup-row')].some(row => row.innerText.includes("Anthropic Account") && row.innerText.includes("Connected"))`,
        'the connected account',
      )
      await window.eval(
        `[...document.querySelectorAll('.setup-row')].find(row => row.innerText.includes("Anthropic Account")).click()`,
      )
      await window.waitFor('document.querySelector(".s-signin input")?.value', 'a model to confirm')
      await fill(window, '.s-signin input', 'sample-account-model')
      await window.click('.s-signin button[data-variant=primary]')
      await window.waitFor('!document.querySelector(".setup-card")', 'the saved model')
      const config = readFileSync(join(world.home, 'config.yaml'), 'utf8')
      expect(config).toContain('provider: anthropic')
      expect(config).toContain('default: sample-account-model')
      expect(config).not.toContain('fictional-private')
      window.close()
    } finally {
      world.close()
    }
  }, 120_000)

  test(`${shell}: provider settings disconnect, probe, save and use the new default after relaunch`, async () => {
    const world = await World.create([
      { text: 'probe' },
      { text: 'Used the saved endpoint.' },
      { text: 'title' },
    ])
    try {
      const auth = join(world.home, 'auth.json')
      const config = join(world.home, 'config.yaml')
      connectFixture(auth)
      const window = await world.launch({ prefs, env: { HOME: world.dir } })
      await visit(
        window,
        'settings?tab=providers&pview=accounts',
        '.s-provider-connected button[aria-label^="Remove"]',
      )
      await window.click('.s-provider-connected button[aria-label^="Remove"]')
      const danger = '.app-dialog-button[data-variant="danger"]'
      await window.waitFor(`!!document.querySelector('${danger}')`, 'confirm provider disconnect')
      await window.click(danger)
      await window.waitFor(
        '!document.querySelector(".s-provider-connected button[aria-label^=Remove]")',
        'the disconnected account',
      )
      expect(readFileSync(auth, 'utf8')).not.toContain('fictional-private')
      await visit(window, 'settings?tab=providers&pview=custom-endpoints', '.s-ce-form')
      await fill(window, '.s-ce-form input', 'Local lab')
      const url = '.s-ce-form input[placeholder="http://127.0.0.1:8081/v1"]'
      await fill(window, url, 'not-a-url')
      await window.click('.s-ce-actions button')
      await window.waitFor(
        'document.querySelector(".s-ce-status")?.innerText.includes("URL")',
        'invalid URL feedback',
      )
      await fill(window, url, world.baseUrl)
      await fill(window, '.s-ce-form input[type=password]', 'sample-lab-credential')
      await window.click('.s-ce-actions button')
      await window.waitFor(
        'document.querySelector(".s-ce-form input[role=combobox]")?.value === "fake-model"',
        'live model discovery',
      )
      await window.click('.s-ce-actions button[data-tone=primary]')
      await window.waitFor(
        'document.querySelector(".s-ce-row:has(.s-pill) .s-ce-row-name")?.innerText === "Local lab"',
        'saved active endpoint',
      )
      expect(readFileSync(config, 'utf8')).toContain('custom:local-lab')
      expect(readFileSync(config, 'utf8')).not.toContain('sample-lab-credential')
      expect(readFileSync(join(world.home, '.env'), 'utf8')).toContain(
        'HERMES_PROVIDER_LOCAL_LAB_9A3F6B2F_API_KEY=sample-lab-credential',
      )
      window.close()
      window.process?.kill('SIGKILL')
      world.seed('Use the configured endpoint')
      const next = await world.launch({ prefs, env: { HOME: world.dir } })
      await visit(next, 'settings?tab=providers&pview=custom-endpoints', '.s-ce-row .s-pill')
      expect(await next.text('.s-ce-row-name')).toBe('Local lab')
      await visit(next, 'command-center?section=usage', '.s-usage-rank')
      expect(await next.text('.s-usage-rank')).toContain('fake-model')
      await visit(next, 'settings?tab=providers&pview=custom-endpoints', '.s-ce-row .s-pill')
      await next.click('.s-ce-row button[aria-label="Edit Endpoint"]')
      await next.waitFor(
        'document.querySelector(".s-ce-form input")?.value === "Local lab"',
        'existing endpoint form',
      )
      await fill(next, '.s-ce-form input', 'Renamed lab')
      await next.click('.s-ce-actions button[data-tone=primary]')
      await next.waitFor(
        'document.querySelector(".s-ce-row-name")?.innerText === "Renamed lab"',
        'updated endpoint',
      )
      expect(readFileSync(config, 'utf8')).toContain('custom:local-lab')
      expect(readFileSync(join(world.home, '.env'), 'utf8')).toContain(
        'HERMES_PROVIDER_LOCAL_LAB_9A3F6B2F_API_KEY=sample-lab-credential',
      )
      const remove = '.s-ce-row button[aria-label="Delete endpoint"]'
      expect(await next.eval(`document.querySelector('${remove}')?.disabled`)).toBe(false)
      await next.click(remove)
      await next.waitFor(`!!document.querySelector('${danger}')`, 'confirm endpoint removal')
      await next.click(danger)
      await next.waitFor('!document.querySelector(".s-ce-row")', 'endpoint removed')
      expect(readFileSync(config, 'utf8')).not.toContain('custom:local-lab')
      expect(readFileSync(join(world.home, '.env'), 'utf8')).not.toContain(
        'HERMES_PROVIDER_LOCAL_LAB_9A3F6B2F_API_KEY',
      )

      expect(world.requests().some(request => request.path === '/v1/models')).toBe(true)
      expect(
        world.requests().filter(request => request.path === '/v1/chat/completions').length,
      ).toBeGreaterThanOrEqual(2)
      next.close()
    } finally {
      world.close()
    }
  }, 120_000)

  test(`${shell}: provider settings create, replace and remove a custom key after a rejected write`, async () => {
    const world = await World.create([{ text: 'unused' }])
    try {
      const window = await world.launch({ prefs, env: { HOME: world.dir } })
      const env = join(world.home, '.env')
      await visit(window, 'settings?tab=keys&kview=custom', '.s-key-add')
      const name = '.s-key-add input:first-child'
      await fill(window, name, 'HERMES_HOME')
      await fill(window, '.s-key-add input[type=password]', 'fixture-first-secret')
      await window.click('.s-key-add button')
      await window.waitFor(
        'document.querySelector(".s-key-error")?.innerText.includes("runtime control")',
        'server rejection',
      )
      await fill(window, name, 'LAB_TEST_KEY')
      await window.click('.s-key-add button')
      const field = '.s-key-row input[aria-label=LAB_TEST_KEY]'
      await window.waitFor(
        `document.querySelector('${field}')?.placeholder.endsWith("cret")`,
        'saved masked key',
      )
      expect(readFileSync(env, 'utf8')).toContain('LAB_TEST_KEY=fixture-first-secret')
      await fill(window, name, 'LAB_TEST_KEY')
      await window.waitFor(
        'document.querySelector(".s-key-error")?.innerText.includes("already exists")',
        'duplicate name',
      )
      await fill(window, field, 'fixture-replacement-1234')
      await window.eval(`document.querySelector('${field}').blur()`)
      await window.waitFor(
        `document.querySelector('${field}')?.placeholder.endsWith("1234")`,
        'replacement hint',
      )
      expect(readFileSync(env, 'utf8')).not.toContain('fixture-first-secret')
      await window.click('.s-key-row button.s-key-remove')
      await window.waitFor(
        '!!document.querySelector(".app-dialog-button[data-variant=danger]")',
        'confirm removal',
      )
      await window.click('.app-dialog-button[data-variant=danger]')
      await window.waitFor(`!document.querySelector('${field}')`, 'removed row')
      expect(readFileSync(env, 'utf8')).not.toContain('LAB_TEST_KEY')
      window.close()
    } finally {
      world.close()
    }
  }, 120_000)

  test(`${shell}: provider settings read filtered logs and reconnect after gateway restart`, async () => {
    const world = await World.create([{ text: 'unused' }])
    try {
      const window = await world.launch({ prefs, env: { HOME: world.dir } })
      mkdirSync(join(world.home, 'logs'), { recursive: true })
      writeFileSync(
        join(world.home, 'logs', 'agent.log'),
        '2026-07-13 10:00:00 INFO hermes: sample message\n2026-07-13 10:01:00 ERROR hermes: recoverable problem\n',
      )
      await visit(window, 'command-center?section=system', '.cc-logs')
      if (shell === 'portal') await window.click('.s-disclosure summary')
      await window.waitFor(
        'document.querySelector(".cc-log-lines")?.innerText.includes("sample message")',
        'the profile log',
      )
      await window.click('.cc-logs-tools .cc-tabs:nth-child(2) button:last-child')
      await window.waitFor(
        '!document.querySelector(".cc-log-lines")?.innerText.includes("sample message")',
        'the error filter',
      )
      expect(await window.text('.cc-log-lines')).toContain('recoverable problem')
      const button = shell === 'classic' ? '.cc-status-actions button' : '.s-sys-head button'
      await window.waitFor(`document.querySelector('${button}')?.disabled === false`, 'gateway is running')
      const pid = world.backendPid()
      await window.click(button)
      await until(
        () => {
          try {
            return world.backendPid() !== pid || null
          } catch {
            return null
          }
        },
        60000,
        'a new gateway pid',
      )
      await window.waitFor(
        `document.querySelector('${button}')?.disabled === false`,
        'reattached to the new gateway',
        60000,
      )
      await fill(window, '.cc-search input', 'does-not-exist')
      await window.waitFor(
        '!!document.querySelector(".cc-log-empty:not([role=alert])")',
        'a new log query after restart',
      )
      window.close()
    } finally {
      world.close()
    }
  }, 140_000)
}
