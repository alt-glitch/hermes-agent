/**
 * Whether this app runs from an AppImage, and which one. The AppImage runtime exports `APPIMAGE` and
 * `APPDIR` to every descendant, so a deb or rpm Hermes started from a terminal or editor that is
 * itself an AppImage inherits that app's values; acting on them would update (replace) or relaunch
 * the other app. `APPIMAGE` is ours only when this executable runs from that image's mount (`main`'s
 * relaunch-target.ts `ownAppImage`, 7cb4a04ebb):
 * - inside `APPDIR` when it is set (the FUSE mount, or the `appimage_extracted_<hash>` folder of
 *   `--appimage-extract-and-run`), compared again with links resolved (the runtime builds `APPDIR`
 *   from the raw `$TMPDIR`; `process.execPath` has links resolved: `/home -> /var/home`);
 * - without `APPDIR`, inside a type-2 runtime mount, `$TMPDIR/.mount_<name><random>`.
 */

import { realpathSync } from 'node:fs'
import { posix } from 'node:path'

const inside = (dir: string, file: string): boolean => {
  const relative = posix.relative(dir, file)
  return relative !== '' && !relative.startsWith('..') && !posix.isAbsolute(relative)
}

const real = (path: string): string | null => {
  try {
    return realpathSync(path)
  } catch {
    return null
  }
}

export function ownAppImage(
  execPath: string,
  env: Readonly<Record<string, string | undefined>>,
): string | null {
  const image = env['APPIMAGE']
  const appDir = env['APPDIR']
  if (image === undefined || image === '' || execPath === '') return null
  const exe = posix.resolve(execPath)
  if (appDir === undefined || appDir === '')
    return posix
      .dirname(exe)
      .split('/')
      .some(part => part.startsWith('.mount_'))
      ? image
      : null
  if (inside(posix.resolve(appDir), exe)) return image
  const realDir = real(appDir)
  const realExe = real(exe)
  return realDir !== null && realExe !== null && inside(realDir, realExe) ? image : null
}

/**
 * The file that starts this app again: a FUSE-mounted image relaunches its image file (the mount goes
 * away when this process exits); under `--appimage-extract-and-run` the extracted executable is
 * relaunched, as the image would need the FUSE those users lack.
 */
export function relaunchTarget(execPath: string, env: Readonly<Record<string, string | undefined>>): string {
  const image = ownAppImage(execPath, env)
  const extracted = posix.basename(posix.resolve(env['APPDIR'] ?? '/')).startsWith('appimage_extracted_')
  return image !== null && !extracted ? image : execPath
}
