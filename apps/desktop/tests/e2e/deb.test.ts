/**
 * The Linux .deb (`just desktop artifacts`) on a stock Debian: `apt-get install ./Hermes-*.deb` in
 * a fresh `debian:trixie-slim` container resolves its dependencies from the archive, the package
 * puts the app in /opt/Hermes, its desktop entry in /usr/share/applications and `Hermes` on PATH, and the installed
 * app, started by an ordinary user under a virtual display, boots packaged and renders the real
 * renderer. The container shares the host's network, so the test drives the app over DevTools.
 *
 * Opt-in (`HERMES_DESKTOP_DEB=<path to the .deb>`, docker on PATH): apt downloads the dependencies.
 */

import { afterAll, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { basename, dirname, resolve } from 'node:path'
import { freePort, Page, until } from './harness.ts'

const DEB = process.env['HERMES_DESKTOP_DEB'] ?? ''
const IMAGE = 'debian:trixie-slim'
const wanted = process.platform === 'linux' && DEB !== '' && existsSync(DEB)
const name = `hermes-deb-e2e-${process.pid}`

afterAll(() => {
  if (wanted) spawnSync('docker', ['rm', '-f', name], { stdio: 'ignore' })
})

const docker = (...args: string[]): string => {
  const run = spawnSync('docker', args, { encoding: 'utf8' })
  if (run.status !== 0) throw new Error(`docker ${args.join(' ')}: ${run.stderr}`)
  return run.stdout.trim()
}

test.skipIf(!wanted)(
  'the deb installs with apt on a stock Debian and the installed app boots packaged',
  async () => {
    const cdp = await freePort()
    const deb = resolve(DEB)
    const script = [
      'set -e',
      'export DEBIAN_FRONTEND=noninteractive',
      'apt-get -qq -o Acquire::Retries=3 update',
      `apt-get -qq install -y --no-install-recommends /deb/${basename(deb)} xvfb xauth >/dev/null`,
      'useradd -m person',
      `exec runuser -u person -- xvfb-run -a /opt/Hermes/Hermes --remote-debugging-port=${cdp}`,
    ].join('\n')
    docker(
      'run',
      '-d',
      '--name',
      name,
      '--network',
      'host',
      // Docker's default seccomp profile refuses the user namespace Chromium's sandbox makes, which
      // a desktop session allows; the sandbox stays on.
      '--security-opt',
      'seccomp=unconfined',
      '-v',
      `${dirname(deb)}:/deb:ro`,
      IMAGE,
      'sh',
      '-c',
      script,
    )

    const target = await until(
      async () => {
        try {
          const list = (await (
            await fetch(`http://127.0.0.1:${cdp}/json/list`, { signal: AbortSignal.timeout(1000) })
          ).json()) as { url: string; webSocketDebuggerUrl: string }[]
          return list.find(t => t.url.endsWith('index.html'))
        } catch {
          return null
        }
      },
      10 * 60_000,
      'the installed app to open its window',
    )
    expect(target.url).toStartWith('file:///opt/Hermes/resources/app.asar/dist/renderer/')
    const page = await Page.open(target.webSocketDebuggerUrl, target.url)
    const boot = await until(
      () => page.eval<{ packaged: boolean } | null>('window.hermes?.boot ?? null'),
      30_000,
      'the bridge',
    )
    expect(boot.packaged).toBe(true)
    // The real renderer mounted (the stand-in page has no React root).
    await until(
      async () =>
        (await page.eval<boolean>("(document.getElementById('root')?.childElementCount ?? 0) > 0")) || null,
      30_000,
      'the renderer to mount',
    )
    page.close()

    const files = docker('exec', name, 'dpkg', '-L', 'hermes')
    expect(files).toContain('/opt/Hermes/Hermes')
    expect(files).toContain('/usr/share/applications/com.nousresearch.hermes.desktop')
    // postinst links the app onto PATH through update-alternatives.
    expect(docker('exec', name, 'readlink', '-f', '/usr/bin/Hermes')).toBe('/opt/Hermes/Hermes')
  },
  12 * 60_000,
)
