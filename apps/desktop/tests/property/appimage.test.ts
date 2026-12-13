/**
 * Whose AppImage this is (`main/appimage.ts`) and what that means for updates and relaunches. Bug
 * class (`main` 7cb4a04ebb, 254bd11cab, relaunch-target.ts): the AppImage runtime exports `APPIMAGE`
 * and `APPDIR` to every descendant, so a deb Hermes started from a terminal AppImage took the
 * terminal's image for its own: it would offer to "update" it (electron-updater replaces that file)
 * and relaunch the terminal. Checked: an executable outside the image's mount never owns it, inside
 * it always does, links in `APPDIR` do not hide a match, and the update plan of a deb under a foreign
 * image is the package owner's.
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { mkdtempSync, mkdirSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { ownAppImage, relaunchTarget } from '../../main/appimage.ts'
import { updatePlan } from '../../main/updates/plan.ts'
import type { Identity } from '../../main/identity.ts'

const TERMINAL = { APPIMAGE: '/home/u/Term.AppImage', APPDIR: '/tmp/.mount_TermCd34' }

test('a deb started from a terminal AppImage does not own the terminal', () => {
  expect(ownAppImage('/opt/Hermes/hermes', TERMINAL)).toBeNull()
  expect(relaunchTarget('/opt/Hermes/hermes', TERMINAL)).toBe('/opt/Hermes/hermes')
  expect(ownAppImage('/opt/Hermes/hermes', { APPIMAGE: TERMINAL.APPIMAGE })).toBeNull()
})

test('the app inside its own mount owns its image and relaunches the image file', () => {
  const env = { APPIMAGE: '/home/u/Hermes.AppImage', APPDIR: '/tmp/.mount_HermesAb12' }
  expect(ownAppImage('/tmp/.mount_HermesAb12/hermes', env)).toBe(env.APPIMAGE)
  expect(relaunchTarget('/tmp/.mount_HermesAb12/hermes', env)).toBe(env.APPIMAGE)
  // A type-2 runtime that does not export APPDIR: the mount's name says it.
  expect(ownAppImage('/tmp/.mount_HermesAb12/hermes', { APPIMAGE: env.APPIMAGE })).toBe(env.APPIMAGE)
})

test('an extracted image owns its file but relaunches the extracted executable', () => {
  const env = { APPIMAGE: '/home/u/Hermes.AppImage', APPDIR: '/tmp/appimage_extracted_9f2c' }
  expect(ownAppImage('/tmp/appimage_extracted_9f2c/hermes', env)).toBe(env.APPIMAGE)
  expect(relaunchTarget('/tmp/appimage_extracted_9f2c/hermes', env)).toBe(
    '/tmp/appimage_extracted_9f2c/hermes',
  )
})

test('APPDIR spelled through a link still matches the resolved executable', () => {
  const base = mkdtempSync(join(tmpdir(), 'hermes-appimage-'))
  try {
    const mount = join(base, 'var', 'tmp', '.mount_HermesX1')
    mkdirSync(mount, { recursive: true })
    writeFileSync(join(mount, 'hermes'), '')
    symlinkSync(join(base, 'var', 'tmp'), join(base, 'tmp'))
    const env = { APPIMAGE: join(base, 'Hermes.AppImage'), APPDIR: join(base, 'tmp', '.mount_HermesX1') }
    expect(ownAppImage(join(mount, 'hermes'), env)).toBe(env.APPIMAGE)
  } finally {
    rmSync(base, { recursive: true, force: true })
  }
})

const segment = fc.stringMatching(/^[a-z][a-z0-9]{0,7}$/)
const path = fc.array(segment, { minLength: 1, maxLength: 4 }).map(parts => `/${parts.join('/')}`)

test('ownership is exactly "the executable is inside APPDIR"', () => {
  fc.assert(
    fc.property(path, path, segment, (appDir, other, name) => {
      const env = { APPIMAGE: '/images/X.AppImage', APPDIR: appDir }
      expect(ownAppImage(`${appDir}/${name}`, env)).toBe(env.APPIMAGE)
      const outside = `${other}/${name}`
      const within = outside.startsWith(`${appDir}/`)
      expect(ownAppImage(outside, env)).toBe(within ? env.APPIMAGE : null)
    }),
  )
})

const linuxDeb = {
  feedBase: 'https://example.invalid/feed',
  channel: 'stable',
  light: false,
  msix: null,
} as unknown as Identity

test('a deb under a foreign AppImage is updated by its package owner, not the feed', () => {
  const facts = {
    packaged: true,
    platform: 'linux' as const,
    identity: linuxDeb,
    stamp: { updateMechanism: 'electron-updater' },
    feedOverride: null,
  }
  expect(updatePlan({ ...facts, appImage: ownAppImage('/opt/Hermes/hermes', TERMINAL) })).toEqual({
    kind: 'none',
    reason: 'Updates are managed by the package owner outside this app.',
  })
  const own = ownAppImage('/tmp/.mount_HermesAb12/hermes', { APPIMAGE: '/home/u/Hermes.AppImage' })
  expect(updatePlan({ ...facts, appImage: own }).kind).toBe('feed')
})
