/**
 * The portal's "Move to Hermes Cloud" link (`hermes://open/move-to-cloud?agent=<name>`) in the
 * real app: as in main it opens Settings > Backup & Transfer in place of the retired page, keeps
 * the agent it names, and the transfer list marks that agent without picking it.
 */
import { expect, test } from 'bun:test'
import { startOAuthStandin } from '../../../tests/e2e/fixture/oauth-standin'
import { World } from './world'

// Each cloud agent is its own machine (the directory refuses two with one address).
const machine = () =>
  Bun.serve({
    hostname: '127.0.0.1',
    port: 0,
    fetch: request =>
      new URL(request.url).pathname === '/api/status'
        ? Response.json({ import_keep_host: 1 })
        : new Response(null, { status: 404 }),
  })

test('portal: the move-to-cloud link opens Backup & Transfer with the named cloud agent marked', async () => {
  const world = await World.create([{ text: 'unused' }])
  const machines = [machine(), machine()]
  const agent = (index: number, id: string, name: string) => ({
    id,
    name,
    status: 'RUNNING',
    dashboardUrl: `http://127.0.0.1:${machines[index]?.port}`,
  })
  const server = startOAuthStandin({
    agents: () =>
      Response.json({
        org: { id: 'test', name: 'Lab team' },
        userId: 'synthetic',
        agents: [agent(0, 'owl', 'Night owl'), agent(1, 'sam', "Sam's agent")],
      }),
    exchange: () => null,
  })
  try {
    const window = await world.launch({
      deepLink: 'hermes://open/move-to-cloud?agent=%20Sam%27s%20agent%20&profile=other',
      env: { HOME: world.dir, USERPROFILE: world.dir, HERMES_PORTAL_BASE_URL: server.url },
    })
    // main's backupSettingsHrefForLegacy: trimmed, URL-encoded, nothing else carried over.
    expect(
      await window.waitFor<string>(
        `location.hash.startsWith('#/settings') && location.hash`,
        'Settings > Backup & Transfer',
      ),
    ).toBe('#/settings?tab=backup&cloudAgent=Sam%27s+agent')
    const main = '.s-backup-signin'
    const button = main + ' [data-tone=primary]'
    await window.waitFor(`!!document.querySelector('${button}')`, 'cloud sign-in')
    await window.click(button)
    const rows = `[...document.querySelectorAll('${main} .s-link-row')]`
    await window.waitFor(`${rows}.length === 2`, 'both team agents')
    expect(
      await window.eval<[string, string | null][]>(
        `${rows}.map(row => [row.querySelector('.s-link-label').innerText, row.getAttribute('aria-pressed')])`,
      ),
    ).toEqual([
      ['Night owl', 'false'],
      ["Sam's agent", 'true'],
    ])
    // Marked, not chosen: no confirmation step opened on its own.
    expect(await window.eval<boolean>(`!!document.querySelector('${main} input[type=checkbox]')`)).toBe(false)
    // The retired page replaced itself: Back does not land on it and bounce forward again.
    await window.eval('history.back()')
    expect(
      await window.waitFor<string>(
        `!location.hash.includes('cloudAgent') && location.href`,
        'the page before',
      ),
    ).not.toContain('move-to-cloud')
    window.close()
  } finally {
    server.stop()
    await Promise.all(machines.map(m => m.stop(true)))
    world.close()
  }
}, 120_000)
