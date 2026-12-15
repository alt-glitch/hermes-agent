/** Password managers beside the local vault (main Settings > Passwords & Logins, VaultSourceRow): a
 * stand-in `bw` on PATH is detected and locked; a wrong master password is refused inline and cleared;
 * the right one lists its logins under Saved credentials, named by their manager and not editable;
 * Lock forgets them; turning it off writes only the opt-out. `op` is absent: "Not detected", no switch. */
import { expect, test } from 'bun:test'
import { chmodSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { World, type AppWindow } from './world'

const MASTER = 'correct horse battery'
// The real CLI's non-interactive contract: `bw unlock --raw --passwordenv VAR` prints a session key;
// listing refuses without BW_SESSION.
const BW = `#!/bin/sh
case "$1" in
unlock)
  if [ "$HERMES_BW_MASTER" = "${MASTER}" ]; then echo BW-TOKEN; exit 0; fi
  echo "Invalid master password." >&2; exit 1;;
esac
[ "$BW_SESSION" = "BW-TOKEN" ] || { echo "Vault is locked." >&2; exit 1; }
[ "$1" = list ] && echo '[{"id":"b1","type":1,"name":"Dev site","creationDate":"2026-01-02T00:00:00Z","login":{"username":"fixture@example.test","uris":[{"uri":"https://app.example/login"}]}}]'
exit 0
`

const row = (name: string) =>
  `[...document.querySelectorAll('.s-row')].find(r => r.querySelector('.s-row-copy')?.innerText.trim().startsWith(${JSON.stringify(name)}))`

const rowText = (window: AppWindow, name: string) => window.eval<string>(`${row(name)}?.innerText ?? ''`)

const typeMaster = async (window: AppWindow, value: string) => {
  await window.eval(`document.querySelector('.s-vault-unlock input[name=master_password]').focus()`)
  await window.type(value)
}

test('portal: a password manager is unlocked, listed, locked and turned off from Settings', async () => {
  const world = await World.create([{ text: 'unused' }])
  const bin = join(world.dir, 'managers')
  mkdirSync(bin)
  writeFileSync(join(bin, 'bw'), BW)
  chmodSync(join(bin, 'bw'), 0o755)
  try {
    const window = await world.launch({
      env: { HOME: world.dir, PATH: `${bin}:/usr/bin:/bin` },
    })
    await window.eval("location.hash='#/settings?tab=vault'")
    await window.waitFor(`!!${row('Bitwarden')}`, 'password managers listed')
    expect(await rowText(window, 'Bitwarden')).toContain('Locked')
    expect(await rowText(window, 'Bitwarden')).toContain('Unlock it to see its logins here.')
    expect(await rowText(window, '1Password')).toContain('Not detected')
    expect(await window.eval(`!!${row('1Password')}.querySelector('[role=switch]')`)).toBe(false)

    await window.eval(`${row('Bitwarden')}.querySelector('.s-row-control button:not([role=switch])').click()`)
    await window.waitFor("!!document.querySelector('.s-vault-unlock')", 'unlock dialog')
    await typeMaster(window, 'not it')
    await window.click('.s-vault-unlock button[type=submit]')
    await window.waitFor(
      "document.querySelector('.s-vault-unlock [role=alert]')?.innerText.includes('Invalid master password')",
      'wrong password refused inline',
    )
    expect(await window.eval("document.querySelector('.s-vault-unlock input').value")).toBe('')
    await typeMaster(window, MASTER)
    await window.click('.s-vault-unlock button[type=submit]')
    await window.waitFor("!document.querySelector('.s-vault-unlock')", 'dialog closed')
    await window.waitFor(
      `${row('Dev site')}?.innerText.includes('Bitwarden') ?? false`,
      'manager login listed',
    )
    expect(await rowText(window, 'Bitwarden')).toContain('Unlocked')
    // A manager's login names its manager and offers no edit or remove.
    expect(await window.eval(`${row('Dev site')}.querySelectorAll('button').length`)).toBe(0)
    expect(await window.text('.s-vault')).not.toContain(MASTER)

    await window.eval(`${row('Bitwarden')}.querySelector('.s-row-control button:not([role=switch])').click()`)
    await window.waitFor(`!${row('Dev site')}`, 'lock forgets the logins')
    expect(await rowText(window, 'Bitwarden')).toContain('Locked')

    await window.eval(`${row('Bitwarden')}.querySelector('[role=switch]').click()`)
    await window.waitFor(`${row('Bitwarden')}?.innerText.includes('Off') ?? false`, 'turned off')
    expect(readFileSync(join(world.home, 'config.yaml'), 'utf8')).toContain('enabled: false')
    window.close()
  } finally {
    world.close()
  }
}, 120_000)
