/** Manage a named profile from both Messaging routes. Only Loopback is ever enabled. */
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
