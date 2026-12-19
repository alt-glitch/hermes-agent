/**
 * Why the GPU is off for a remote display (`main/launch-remedy.ts` `remoteDisplayReason`, the boot
 * fact the main window announces) against `main`'s own `detectRemoteDisplay`
 * (electron/bootstrap-platform.ts) over generated environments: the same reason text, or none, for
 * each platform. Two deliberate differences are excluded from the comparison: the
 * HERMES_DESKTOP_DISABLE_GPU override is read by startup here (`Startup.gpu`), and an xrdp session
 * (XRDP_SESSION, which sets no SSH variable and a local-looking DISPLAY) is remote here. Skipped
 * unless HERMES_MAIN points at a `main` checkout.
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { join } from 'node:path'
import { remoteDisplayReason } from '../../main/launch-remedy.ts'

const MAIN = process.env['HERMES_MAIN']

const value = fc.oneof(
  fc.constant(''),
  fc.constantFrom(
    ':0',
    ':1',
    'localhost:10.0',
    '127.0.0.1:11',
    'box:0',
    ':0.0',
    'RDP-Tcp#7',
    'Console',
    'rdp-x',
  ),
  fc.string({ maxLength: 12 }),
)
const env = fc.record(
  {
    SSH_CONNECTION: value,
    SSH_CLIENT: value,
    SSH_TTY: value,
    DISPLAY: value,
    SESSIONNAME: value,
    WAYLAND_DISPLAY: value,
  },
  { requiredKeys: [] },
)

test.skipIf(MAIN === undefined)('the remote display reason is main’s on every platform', async () => {
  const theirs = (await import(join(MAIN ?? '', 'apps/desktop/electron/bootstrap-platform.ts'))) as {
    detectRemoteDisplay: (options: { env: NodeJS.ProcessEnv; platform: NodeJS.Platform }) => string | null
  }
  fc.assert(
    fc.property(fc.constantFrom('linux', 'darwin', 'win32' as const), env, (platform, vars) => {
      expect(remoteDisplayReason(platform, vars)).toBe(theirs.detectRemoteDisplay({ env: vars, platform }))
    }),
    { numRuns: 2000 },
  )
})
