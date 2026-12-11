/**
 * A bundled build carries Hermes itself (`resources/agent-payload`), so the `hermes` command
 * should work in a terminal too: on macOS and Linux the app links `~/.local/bin/hermes` to the
 * bundle's launcher, as the installer links it to a checkout's. It never replaces anything the
 * user or an installer put there; it only creates the link, or repoints a link of its own whose
 * target is gone (the app moved or was updated in place). Windows builds get the command from the
 * MSIX's App Execution Alias instead.
 */

import { lstat, mkdir, readlink, rm, stat, symlink } from 'node:fs/promises'
import { dirname, join } from 'node:path'

export type LinkOutcome = 'created' | 'repointed' | 'kept' | 'foreign'

const exists = (path: string): Promise<boolean> =>
  stat(path).then(
    () => true,
    () => false,
  )

/** Links `<bin>/hermes` to `launcher` when that is safe. `ours` tells a link of ours by its target. */
export async function linkCli(
  bin: string,
  launcher: string,
  ours: (target: string) => boolean,
): Promise<LinkOutcome> {
  const link = join(bin, 'hermes')
  let current: Awaited<ReturnType<typeof lstat>> | null
  try {
    current = await lstat(link)
  } catch {
    current = null
  }
  if (current === null) {
    await mkdir(dirname(link), { recursive: true })
    await symlink(launcher, link)
    return 'created'
  }
  if (!current.isSymbolicLink()) return 'foreign'
  const target = await readlink(link)
  if (target === launcher) return 'kept'
  if (!ours(target) || (await exists(target))) return ours(target) ? 'kept' : 'foreign'
  await rm(link)
  await symlink(launcher, link)
  return 'repointed'
}
