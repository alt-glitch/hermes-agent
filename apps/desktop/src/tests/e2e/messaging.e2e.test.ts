/** Manage a named profile from both Messaging routes. External services use test-owned loopback fixtures. */
import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { guard } from './conversation.e2e.test'
import { HERMES, World, type AppWindow } from './world'

let world: World | undefined
afterEach(() => world?.close())

async function click(app: AppWindow, section: string, text: string) {
  const target = `[...document.querySelectorAll('${section} button')].find(b=>b.innerText.trim()===${JSON.stringify(text)} && !b.disabled)`
  await app.waitFor(`!!(${target})`, text)
  await app.eval(`(${target}).click()`)
}

async function type(app: AppWindow, selector: string, value: string) {
  await app.eval(`document.querySelector('${selector}').select()`)
  await app.type(value)
}

for (const shell of ['classic', 'portal'] as const) {
  test(
    shell + ': manage messaging credentials, pairing, access and restart on just the selected profile',
    async () => {
      world = await World.create([])
      const env = { HOME: world.dir, USERPROFILE: world.dir }
      expect(
        spawnSync(HERMES, ['profile', 'create', 'work'], {
          cwd: world.dir,
          env: { ...process.env, ...env, HERMES_HOME: world.home },
          timeout: 30000,
        }).status,
      ).toBe(0)
      const work = join(world.home, 'profiles', 'work')
      writeFileSync(join(work, 'config.yaml'), 'telegram:\n  enabled: false\n')
      const pairing = join(work, 'platforms', 'pairing')
      mkdirSync(pairing, { recursive: true })
      writeFileSync(
        join(pairing, 'telegram-pending.json'),
        JSON.stringify({
          '0123456789abcdef': {
            salt: '1234',
            hash: '5678',
            user_id: '1234',
            user_name: 'Ada',
            created_at: Date.now() / 1000,
          },
        }),
      )
      const app = await world.launch({
        env,
        prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
      })
      const editor = '.msg-editor'
      const approved = join(pairing, 'telegram-approved.json')
      const values = () => readFileSync(join(work, '.env'), 'utf8')
      const path = shell === 'classic' ? '#/messaging?' : '#/connections?tab=messaging&'
      await guard(world, app, 'messaging-' + shell, async () => {
        await app.waitFor("!!document.querySelector('[data-composer-input]')", 'chat')
        await app.eval(`location.hash='${path}agentProfile=work&platform=telegram'`)
        await app.waitFor(
          "document.querySelector('[data-platform=telegram]')?.innerText.includes('Ada')",
          'a pending Telegram request',
        )
        await click(app, editor, 'Approve')
        await app.waitFor(
          "document.querySelector('.msg-editor').innerText.includes('Revoke')",
          'the approval',
        )
        expect(readFileSync(approved, 'utf8')).toContain('1234')
        await click(app, editor, 'Revoke')
        await click(app, '.app-dialog', 'Cancel')
        expect(readFileSync(approved, 'utf8')).toContain('1234')
        await click(app, editor, 'Revoke')
        await click(app, '.app-dialog', 'Revoke')
        await app.waitFor("!document.querySelector('.msg-editor').innerText.includes('Ada')", 'revoked user')
        expect(readFileSync(approved, 'utf8')).not.toContain('1234')
        const token = '12345678:' + 'a'.repeat(34)
        const password = '[data-field=TELEGRAM_BOT_TOKEN] input'
        const users = '[data-field=TELEGRAM_ALLOWED_USERS]'
        await type(app, password, token)
        await type(app, users + ' input', 'incorrect')
        await click(app, editor, 'Save changes')
        await app.waitFor(
          "document.querySelector('.msg-editor [role=alert]')?.innerText.includes('numeric')",
          'invalid allowed user',
        )
        await type(app, users + ' input', '1234')
        await click(app, users, 'Add another')
        await type(app, users + ' .msg-line:nth-child(3) input', '5678')
        await click(app, editor, 'Save changes')
        await app.waitFor(
          `document.querySelector('${password}').value==='' && !!document.querySelector('[data-field=TELEGRAM_BOT_TOKEN] button')`,
          'masked saved credential',
        )
        expect(values()).toContain(token)
        expect(values()).toContain('1234,5678')
        await click(app, '[data-field=TELEGRAM_BOT_TOKEN]', 'Clear')
        await click(app, '.app-dialog', 'Clear')
        await app.waitFor(
          "!document.querySelector('[data-field=TELEGRAM_BOT_TOKEN] button')",
          'cleared credential',
        )
        expect(values()).not.toContain(token)
        if (shell === 'portal') await app.click('.msg-sheet button[aria-label=Close]')
        await app.waitFor("!document.querySelector('.msg-sheet')", 'the platform list')
        await app.click('[data-channel=loopback]')
        await app.waitFor(
          "!!document.querySelector('[data-platform=loopback] [role=switch]')",
          'loopback settings',
        )
        await app.click('[data-platform=loopback] [role=switch]')
        await click(app, '.msg-editor', 'Restart now')
        await click(app, '.app-dialog', 'Restart now')
        await app.waitFor(
          "document.querySelector('.msg-editor [role=switch]')?.ariaChecked==='true' && !document.querySelector('.app-dialog,.msg-editor .msg-notice')",
          'a new Loopback gateway',
          75000,
        )
        expect(existsSync(join(work, 'gateway', 'loopback.json'))).toBe(true)
      })
      expect(readFileSync(join(world.home, '.env'), 'utf8')).not.toContain('TELEGRAM')
      expect(readFileSync(join(world.home, 'config.yaml'), 'utf8')).not.toContain('loopback')
    },
    140_000,
  )
}

test('Telegram QR setup cancels, reviews owners and restarts the selected profile on the local test Bot API', async () => {
  world = await World.create([])
  const home = world.home
  const token = '98765432:' + 'z'.repeat(34)
  let invited = 0
  let polled = 0
  let connected = false
  const server = Bun.serve({
    port: 0,
    hostname: '127.0.0.1',
    async fetch(request) {
      const path = new URL(request.url).pathname
      if (path === '/v1/telegram/pairings' && request.method === 'POST') {
        invited++
        return Response.json({
          pairing_id: 'local-' + invited,
          poll_token: 'private-poll',
          expires_at: new Date(Date.now() + 120000).toISOString(),
          deep_link: 'https://t.me/newbot/LocalFixture/quiet_bot',
          suggested_username: 'quiet_bot',
        })
      }
      if (
        path === '/v1/telegram/pairings/local-2' &&
        request.headers.get('authorization') === 'Bearer private-poll'
      ) {
        if (++polled === 1) return Response.json({ status: 'waiting' })
        return Response.json({ status: 'ready', token, owner_user_id: 123, bot_username: 'quiet_bot' })
      }
      if (path === '/bot' + token + '/getMe') {
        connected = true
        return Response.json({ ok: true, result: { id: 98765432, username: 'quiet_bot', is_bot: true } })
      }
      if (path === '/bot' + token + '/getUpdates') {
        await Bun.sleep(150)
        return Response.json({ ok: true, result: [] })
      }
      return Response.json({ ok: true, result: true })
    },
  })
  try {
    const local = 'http://127.0.0.1:' + server.port
    const env = {
      HOME: world.dir,
      USERPROFILE: world.dir,
      TELEGRAM_ONBOARDING_URL: local,
      TELEGRAM_BASE_URL: local,
      TELEGRAM_PROXY: local,
      NO_PROXY: '127.0.0.1,localhost',
    }
    expect(
      spawnSync(HERMES, ['profile', 'create', 'work'], {
        cwd: world.dir,
        env: { ...process.env, ...env, HERMES_HOME: home },
        timeout: 30000,
      }).status,
    ).toBe(0)
    const profile = join(home, 'profiles', 'work')
    const secrets = join(profile, '.env')
    writeFileSync(join(profile, 'config.yaml'), 'telegram:\n  enabled: false\n  base_url: ' + local + '\n')
    writeFileSync(
      secrets,
      'TELEGRAM_ONBOARDING_URL=' +
        local +
        '\nTELEGRAM_BASE_URL=' +
        local +
        '\nTELEGRAM_PROXY=' +
        local +
        '\n',
    )
    const app = await world.launch({ env })
    await guard(world, app, 'telegram-qr', async () => {
      await app.waitFor("!!document.querySelector('[data-composer-input]')", 'chat')
      await app.eval("location.hash='#/connections?tab=messaging&agentProfile=work&platform=telegram'")
      const box = '.msg-telegram'
      await click(app, box, 'Create with QR')
      await app.waitFor(
        "document.querySelector('.msg-qr path')?.getAttribute('d').length>200",
        'a rendered QR code',
      )
      await click(app, box, 'Cancel')
      await click(app, box, 'Create with QR')
      await app.waitFor("document.querySelector('.msg-telegram input')?.value==='123'", 'the detected owner')
      expect(await app.text(box)).toContain('quiet_bot')
      expect(await app.eval<string>("document.querySelector('.msg-telegram').outerHTML")).not.toContain(
        'private-poll',
      )
      expect(readFileSync(secrets, 'utf8')).not.toContain(token)
      await click(app, box, 'Add')
      const second = '.msg-telegram input[aria-label$=" 2"]'
      await type(app, second, 'invalid')
      await click(app, box, 'Save and restart')
      await app.waitFor(
        "document.querySelector('.msg-telegram [role=alert]')?.innerText.includes('numeric')",
        'invalid ID',
      )
      await type(app, second, '456')
      await click(app, box, 'Save and restart')
      await app.waitFor(
        "document.querySelector('.msg-editor [role=switch]')?.ariaChecked==='true' && document.querySelector('.msg-telegram').innerText.includes('Create with QR') && !document.querySelector('.msg-editor .msg-notice')",
        'selected gateway restarted',
        75000,
      )
      expect(connected).toBe(true)
      expect(invited).toBe(2)
      expect(polled).toBe(2)
      expect(readFileSync(secrets, 'utf8')).toContain(token)
      expect(readFileSync(secrets, 'utf8')).toContain('123,456')
      expect(readFileSync(join(home, '.env'), 'utf8')).not.toContain(token)
      expect(await app.eval<string>("document.querySelector('.msg-editor').outerHTML")).not.toContain(token)
    })
  } finally {
    world.close()
    world = undefined
    await server.stop(true)
  }
}, 120000)

test('Team Gateway lists, links, confirms unlink and defers Portal-managed accounts', async () => {
  world = await World.create([])
  const env = { HOME: world.dir, USERPROFILE: world.dir }
  let managed = false
  let linked = false
  let issued = 0
  let polls = 0
  let unlinked = 0
  const server = Bun.serve({
    port: 0,
    hostname: '127.0.0.1',
    async fetch(request) {
      if (!request.headers.get('Authorization')?.startsWith('Bearer '))
        return new Response('', { status: 401 })
      const path = new URL(request.url).pathname
      if (path === '/manage/access/list')
        return Response.json({ managedBy: managed ? 'portal' : 'connector' })
      const body = await request.json()
      if (path === '/manage/link-status') {
        const accounts = linked ? [{ platformUserId: '1234', displayName: 'Test Person' }] : []
        return Response.json({ statuses: [{ platform: 'telegram', accounts }] })
      }
      if (path === '/manage/link' && body.platform === 'telegram') {
        issued++
        return Response.json({ code: 'TEST123', expiresAt: new Date(Date.now() + 90_000).toISOString() })
      }
      if (path === '/manage/link/state' && body.code === 'TEST123') {
        linked = ++polls >= 2
        return Response.json({ state: linked ? 'inactive' : 'pending' })
      }
      if (path === '/manage/unlink' && body.platform === 'telegram' && body.platformUserId === '1234') {
        unlinked++
        linked = false
        return Response.json({})
      }
      return new Response('', { status: 404 })
    },
  })
  try {
    const path = join(world.home, '.env')
    const base = 'ws://127.0.0.1:' + server.port
    writeFileSync(
      path,
      readFileSync(path, 'utf8') +
        '\nGATEWAY_RELAY_URL=' +
        base +
        '/relay\n' +
        'GATEWAY_RELAY_ID=fixture\nGATEWAY_RELAY_SECRET=private-connector-secret\nGATEWAY_RELAY_PLATFORMS=telegram\n' +
        'GATEWAY_RELAY_BOT_IDS=\'{"telegram":{"username":"@fixture_bot"}}\'\n',
    )
    const app = await world.launch({ env })
    await guard(world, app, 'team-gateway-accounts', async () => {
      await app.waitFor("!!document.querySelector('[data-composer-input]')", 'chat')
      await app.eval("location.hash='#/connections?tab=messaging&agentProfile=default&platform=telegram'")
      const card = '.msg-relay[data-relay=telegram]'
      await click(app, card, 'Link Telegram')
      await app.waitFor(
        "document.querySelector('.msg-relay code')?.innerText==='/link TEST123'",
        'issued command',
      )
      expect(await app.text(card)).toContain('cannot relay messages')
      expect(await app.eval("!!document.querySelector('.msg-relay .msg-qr')")).toBe(true)
      expect(await app.eval("!!document.querySelector('[data-field=TELEGRAM_BOT_TOKEN]')")).toBe(false)
      expect(await app.eval<string>("document.querySelector('.msg-editor').outerHTML")).not.toContain(
        'private-connector-secret',
      )
      await app.waitFor(
        "document.querySelector('.msg-relay')?.innerText.includes('Test Person')",
        'linked account',
        30000,
      )
      await click(app, card, 'Unlink')
      await click(app, '.app-dialog', 'Cancel')
      expect(unlinked).toBe(0)
      await click(app, card, 'Unlink')
      await app.waitFor(
        "document.querySelector('.app-dialog')?.innerText.includes('Test Person')",
        'named account',
      )
      await click(app, '.app-dialog', 'Unlink')
      await app.waitFor(
        "document.querySelector('.msg-relay')?.innerText.includes('Link Telegram')",
        'unlinked',
      )
      expect(unlinked).toBe(1)
      managed = true
      linked = true
      await click(app, card, 'Refresh')
      await app.waitFor(
        "document.querySelector('.msg-relay')?.innerText.includes('Link accounts in Nous Portal')",
        'Portal management',
      )
      expect(await app.text(card)).toContain('Test Person')
      expect(await app.text(card)).not.toContain('Unlink')
      expect(issued).toBe(1)
      expect(polls).toBe(2)
    })
  } finally {
    await server.stop(true)
  }
}, 120_000)
