/**
 * The packaging identity must name every build exactly as `main` does: installed apps keep their
 * app id, user-data folder, update channel and MSIX identity across the rewrite. Each variant,
 * release kind and commit combination is run through `main`'s own `product-identity.cjs` and
 * through `packaging/identity.ts`. Skipped unless HERMES_MAIN points at a `main` checkout.
 */

import { describe, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { join } from 'node:path'
import { buildIdentity } from '../../packaging/identity.ts'

const MAIN = process.env['HERMES_MAIN']
const COMMIT = 'abcdef0123456789abcdef0123456789abcdef01'

const cases = ['', 'light', 'bundled', 'store'].flatMap(variant =>
  [
    {},
    { HERMES_PAYLOAD_TAG: 'canary.20261201T120000Z-v1.2.3' },
    { HERMES_PAYLOAD_TAG: 'v1.2.3' },
    { HERMES_BUILD_COMMIT: COMMIT, HERMES_PAYLOAD_TAG: 'commit.20261201T120000Z-v1.2.3' },
  ].map(extra => ({ HERMES_DESKTOP_VARIANT: variant, ...extra })),
)

function mainIdentity(env: Record<string, string>): Record<string, unknown> | string {
  const script = `try { process.stdout.write(JSON.stringify(require(${JSON.stringify(join(MAIN ?? '', 'apps/desktop/product-identity.cjs'))}))) } catch (e) { process.stdout.write(JSON.stringify({ error: String(e.message) })) }`
  const result = spawnSync('node', ['-e', script], {
    encoding: 'utf8',
    env: { PATH: process.env['PATH'] ?? '', ...env },
  })
  const value = JSON.parse(result.stdout) as Record<string, unknown>
  return typeof value['error'] === 'string' ? value['error'] : value
}

describe.skipIf(MAIN === undefined)('packaging identity against main', () => {
  for (const env of cases) {
    test(JSON.stringify(env), () => {
      const theirs = mainIdentity(env)
      let ours: ReturnType<typeof buildIdentity> | string
      try {
        ours = buildIdentity(env)
      } catch (error) {
        ours = (error as Error).message
      }
      if (typeof theirs === 'string') {
        expect(typeof ours).toBe('string')
        return
      }
      if (typeof ours === 'string')
        throw new Error(`main built ${JSON.stringify(theirs)}, the rewrite refused: ${ours}`)
      const storeMsix = theirs['storeMsix'] as { identityName: string; publisher: string } | undefined
      expect({
        displayName: ours.displayName,
        appId: ours.appId,
        channel: ours.channel,
        appNamePascal: ours.appNamePascal,
        artifactNamePascal: ours.artifactNamePascal,
        windowsExecutableName: ours.windowsExecutableName,
        cliName: ours.cliName,
        msix: ours.msixIdentityName,
      }).toEqual({
        displayName: theirs['displayName'],
        appId: theirs['appId'],
        channel: theirs['channel'],
        appNamePascal: theirs['appNamePascal'],
        artifactNamePascal: theirs['artifactNamePascal'],
        windowsExecutableName: theirs['windowsExecutableName'],
        cliName: theirs['cliName'],
        msix: storeMsix?.identityName ?? theirs['msixAppIdWithOrg'],
      } as never)
      if (storeMsix !== undefined) expect(ours.msixPublisher).toBe(storeMsix.publisher)
    })
  }
})
