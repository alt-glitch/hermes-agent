/** Portal on a real gateway. All credentials are synthetic, all requests go to World. */
import { expect, test } from 'bun:test'
import { existsSync, mkdirSync, readFileSync, writeFileSync, unlinkSync, symlinkSync } from 'node:fs'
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

test(`portal: provider settings choose the first model from a connected account`, async () => {
  const world = await World.create([{ text: 'unused' }], { configured: false })
  try {
    connectFixture(join(world.home, 'auth.json'))
    const window = await world.launch({ env: { HOME: world.dir } })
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

test(`portal: provider settings disconnect, probe, save and use the new default after relaunch`, async () => {
  const world = await World.create([
    { text: 'probe' },
    { text: 'Used the saved endpoint.' },
    { text: 'title' },
  ])
  try {
    const auth = join(world.home, 'auth.json')
    const config = join(world.home, 'config.yaml')
    connectFixture(auth)
    const window = await world.launch({ env: { HOME: world.dir } })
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
    const next = await world.launch({ env: { HOME: world.dir } })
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

test(`portal: provider settings create, replace and remove a custom key after a rejected write`, async () => {
  const world = await World.create([{ text: 'unused' }])
  try {
    const window = await world.launch({ env: { HOME: world.dir } })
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

test(`portal: provider settings read filtered logs and reconnect after gateway restart`, async () => {
  const world = await World.create([{ text: 'unused' }])
  try {
    const window = await world.launch({ env: { HOME: world.dir } })
    mkdirSync(join(world.home, 'logs'), { recursive: true })
    writeFileSync(
      join(world.home, 'logs', 'agent.log'),
      '2026-07-13 10:00:00 INFO hermes: sample message\n2026-07-13 10:01:00 ERROR hermes: recoverable problem\n',
    )
    await visit(window, 'command-center?section=system', '.cc-logs')
    await window.click('.s-disclosure summary')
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
    const button = '.s-sys-head button'
    await window.waitFor(`document.querySelector('${button}')?.disabled === false`, 'gateway is running')
    const pid = world.backendPid()
    const confirm = '.app-dialog-button[data-variant=danger]'
    await window.click(button)
    await window.waitFor(`!!document.querySelector('${confirm}')`, 'restart confirmation')
    await window.press('Escape')
    await window.waitFor(`!document.querySelector('${confirm}')`, 'cancel restart')
    expect(world.backendPid()).toBe(pid)
    await window.click(button)
    await window.waitFor(`!!document.querySelector('${confirm}')`, 'confirm again')
    writeFileSync(
      join(world.home, 'logs', 'agent.log'),
      '2026-07-13 10:03:00 ERROR hermes: after restart\n2026-07-13 10:03:01 INFO hermes: quiet\n',
    )
    await window.click(confirm)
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
    await window.waitFor(
      "document.querySelector('.cc-log-lines')?.innerText.includes('after restart')",
      'the same filter on fresh logs',
      5000,
    )
    expect(await window.text('.cc-log-lines')).not.toContain('recoverable problem')
    expect(await window.text('.cc-log-lines')).not.toContain('quiet')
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

test('portal: provider settings upgrade the free tier only on confirmation and show apps to reconnect', async () => {
  const world = await World.create([{ text: 'unused' }])
  const sent: string[] = []
  const auth = join(world.home, 'auth.json')
  const now = Math.floor(Date.now() / 1000)
  const claims = { exp: now + 7200, iat: now, scope: 'inference:invoke', sub: 'fixture' }
  const token = ['e30', Buffer.from(JSON.stringify(claims)).toString('base64url'), 'fixture'].join('.')
  let approved = false
  let validClaim = false
  const portal = Bun.serve({
    hostname: '127.0.0.1',
    port: 0,
    async fetch(request) {
      const { origin, pathname } = new URL(request.url)
      sent.push(pathname)
      if (pathname === '/api/oauth/device/code')
        return Response.json({
          device_code: 'device-fixture',
          user_code: 'FAKE-CODE',
          verification_uri: origin + '/device',
          verification_uri_complete: origin + '/device?code=FAKE-CODE',
          expires_in: 60,
          interval: 1,
        })
      if (pathname === '/api/oauth/token')
        return approved
          ? Response.json({ access_token: token, refresh_token: 'private-refresh', expires_in: 7200 })
          : Response.json({ error: 'authorization_pending' }, { status: 400 })
      if (pathname === '/api/anonymous/claim') {
        validClaim =
          request.headers.get('Authorization') === 'Bearer ' + token &&
          (await request.text()).includes('anon_private') &&
          readFileSync(auth, 'utf8').includes(token)
        return Response.json({
          status: 'claimed',
          connectors: { kind: 'moved', moved_toolkits: ['github'], dropped_toolkits: ['google_calendar'] },
        })
      }
      return new Response(null, { status: 404 })
    },
  })
  try {
    const origin = 'http://127.0.0.1:' + portal.port
    const nous = { auth_method: 'anonymous', anon_token: 'anon_private', portal_base_url: origin }
    const before = JSON.stringify({ providers: { nous } })
    writeFileSync(auth, before)
    const window = await world.launch({
      env: { HOME: world.dir, HERMES_PORTAL_BASE_URL: origin },
      entry: join(import.meta.dir, 'fixture', 'provider-login.mjs'),
    })
    await visit(window, 'settings?tab=providers&pview=accounts', '.s-provider-card')
    const primary = '.s-signin button[data-variant=primary]'
    const dialog = 'document.querySelector(".s-signin")?.innerText'
    await window.click('.s-provider-card')
    await window.waitFor(dialog + '?.includes("closing this window")', 'confirm before opening the browser')
    await window.press('Escape')
    await window.waitFor('!document.querySelector(".s-signin")', 'cancel the upgrade')
    expect(sent).not.toContain('/api/oauth/device/code')
    expect(readFileSync(auth, 'utf8')).toBe(before)
    await window.click('.s-provider-card')
    await window.waitFor('!!document.querySelector(".s-signin button[data-variant=primary]")', 'sign in')
    await window.click(primary)
    await window.waitFor(dialog + '?.includes("FAKE-CODE")', 'enter the device code')
    await until(
      () => existsSync(join(world.home, 'opened')) || null,
      15_000,
      'open the scripted verification page',
    )
    expect(readFileSync(join(world.home, 'opened'), 'utf8').trim()).toBe(origin + '/device?code=FAKE-CODE')
    expect(sent).not.toContain('/api/anonymous/claim')
    approved = true
    await window.waitFor(dialog + '?.includes("Google Calendar")', 'the app to reconnect')
    const result = await window.eval<string>(dialog)
    expect(result).toContain('GitHub')
    expect(result).toContain('Open Connectors')
    expect(result).not.toContain('private')
    expect(result).not.toContain(token)
    expect(validClaim).toBe(true)
    expect(sent.filter(path => path === '/api/anonymous/claim')).toHaveLength(1)
    expect(readFileSync(join(world.home, 'shared/guest_handoff.json'), 'utf8')).not.toContain('anon_private')
    await window.click(primary)
    await window.waitFor(
      '!!document.querySelector(".s-signin input")',
      'confirm the default model separately',
    )
    expect(readFileSync(join(world.home, 'config.yaml'), 'utf8')).toContain('default: fake-model')
    window.close()
  } finally {
    await portal.stop(true)
    world.close()
  }
}, 120_000)

test('portal: an expired sign-in can retry and return to an unfinished API key without exposing the reply', async () => {
  const world = await World.create([{ text: 'unused' }], { configured: false })
  let attempts = 0
  let pending = true
  const portal = Bun.serve({
    hostname: '127.0.0.1',
    port: 0,
    fetch(request) {
      const { origin, pathname } = new URL(request.url)
      if (pathname === '/api/oauth/device/code') {
        attempts++
        return Response.json({
          device_code: 'device-' + attempts,
          user_code: 'CODE-' + attempts,
          verification_uri: origin + '/device',
          verification_uri_complete: origin + '/device?code=' + attempts,
          expires_in: 60,
          interval: 1,
        })
      }
      if (pathname === '/api/oauth/token')
        return Response.json(
          {
            error: pending ? 'authorization_pending' : attempts === 1 ? 'expired_token' : 'access_denied',
            error_description: 'private response',
          },
          { status: 400 },
        )
      return new Response(null, { status: 404 })
    },
  })
  try {
    const window = await world.launch({
      env: { HOME: world.dir, HERMES_PORTAL_BASE_URL: 'http://127.0.0.1:' + portal.port },
      entry: join(import.meta.dir, 'fixture', 'provider-login.mjs'),
    })
    await window.waitFor('!!document.querySelector(".setup-key-link")', 'onboarding')
    await window.click('.setup-key-link')
    const input = '.setup-key input[type=password]'
    await window.waitFor('!!document.querySelector(".setup-key input[type=password]")', 'API key entry')
    await fill(window, input, 'unsaved-fixture')
    await window.click('.setup-key-step .setup-featured')
    const code = 'document.querySelector(".s-signin code")?.textContent'
    const alert = 'document.querySelector(".s-signin [role=alert]")?.innerText'
    await window.waitFor(code + ' === "CODE-1"', 'the first code')
    await window.click('.s-signin-command button')
    pending = false
    await window.waitFor(alert + '?.includes("timed out")', 'an expired-code explanation')
    expect(await window.eval<string>(alert)).not.toContain('private response')
    pending = true
    await window.click('.s-signin button[data-variant=primary]')
    await window.waitFor(code + ' === "CODE-2"', 'a new attempt')
    expect(await window.eval('document.querySelector(".s-signin-command button").innerText')).toBe('Copy')
    pending = false
    await window.waitFor(alert + '?.includes("declined")', 'a browser denial')
    expect(await window.eval<string>(alert)).not.toContain('private response')
    await window.click('.s-signin-key')
    await window.waitFor('!document.querySelector(".s-signin")', 'return to the unfinished key')
    expect(await window.eval('document.querySelector(".setup-key input[type=password]").value')).toBe(
      'unsaved-fixture',
    )
    expect(existsSync(join(world.home, '.env'))).toBe(false)
    expect(attempts).toBe(2)
    window.close()
  } finally {
    await portal.stop(true)
    world.close()
  }
}, 120_000)

test('portal: System shows recent GUI activity, refreshes on focus and exposes read failures', async () => {
  const world = await World.create([])
  try {
    const window = await world.launch({ env: { HOME: world.dir } })
    const logs = join(world.home, 'logs')
    mkdirSync(logs, { recursive: true })
    const gui = join(logs, 'gui.log')
    writeFileSync(
      gui,
      Array.from(
        { length: 10 },
        (_, index) => '2026-07-13 10:00:00 [bridge] Activity ' + index + '\nws ping\n',
      ).join(''),
    )
    await visit(window, 'command-center?section=system', '.s-sys-activity')
    const activity = '.s-sys-activity .s-sys-meta'
    await window.waitFor("document.querySelector('.s-sys-head button')?.disabled===false", 'system status')
    // The activity reads on its own after the status: wait for that read, then compare exactly.
    const expected = Array.from({ length: 8 }, (_, n) => 'Activity ' + (n + 2)).join('\n')
    await window.waitFor(
      `document.querySelector('${activity}')?.innerText.includes('Activity')`,
      'the GUI activity read',
    )
    expect(await window.text(activity)).toBe(expected)
    const reading = `document.querySelector('${activity}')`
    expect(await window.eval(`getComputedStyle(${reading}).userSelect`)).toBe('text')
    expect(await window.eval(`${reading}.scrollHeight<=${reading}.clientHeight`)).toBe(true)
    writeFileSync(gui, ('Long item ' + 'detail '.repeat(40) + '\n').repeat(8))
    await window.eval("window.dispatchEvent(new Event('focus'))")
    await window.waitFor(`${reading}.scrollHeight>${reading}.clientHeight`, 'wrapping log')
    await window.eval(`${reading}.focus()`)
    expect(await window.eval(`document.activeElement===${reading}`)).toBe(true)
    for (const type of ['keyDown', 'keyUp'])
      await window.page.call('Input.dispatchKeyEvent', {
        type,
        key: 'End',
        code: 'End',
        windowsVirtualKeyCode: 35,
      })
    await window.waitFor(`${reading}.scrollTop>0`, 'keyboard scroll')
    expect(
      await window.eval(`(() => {
      const selection=getSelection()
      selection.selectAllChildren(${reading})
      const text=selection.toString()
      selection.removeAllRanges()
      return text.startsWith('Long item')
    })()`),
    ).toBe(true)
    writeFileSync(gui, 'Updated activity\n')
    await window.eval("window.dispatchEvent(new Event('focus'))")
    await window.waitFor(
      "document.querySelector('.s-sys-activity')?.innerText.includes('Updated activity')",
      'new GUI log',
    )
    unlinkSync(gui)
    symlinkSync(join(world.home, '.env'), gui)
    await window.eval("window.dispatchEvent(new Event('focus'))")
    await window.waitFor("!!document.querySelector('.s-sys-activity [role=alert]')", 'unavailable activity')
    expect(await window.text('.s-sys-activity')).not.toContain('Updated activity')
    expect(await window.text('.s-sys-activity')).not.toContain('sk-fake-key')
    window.close()
  } finally {
    world.close()
  }
}, 120_000)
