/**
 * Desktop plugins belong to the app, not to a profile (main ff93f0ee9b): builds before main's
 * September 2026 desktop kept them under `profiles/<name>/desktop-plugins/<id>`, where they
 * vanished whenever the user switched profile. At start every such folder is moved into the
 * app-level `desktop-plugins/` root, as main's migrateProfileScopedDesktopPlugins does:
 *
 * - a plugin already at the root wins (folders are keyed by plugin id); the profile's copy is left
 *   where it is for the user to delete, never destroyed;
 * - a folder that cannot be moved (another device, permissions) stays, still reachable in the
 *   profile's directory;
 * - an emptied profile root is removed, so the next start has nothing to do;
 * - a profile a plugin runs elsewhere (core's `profiles_run_elsewhere/<id>.json` marker, e.g. a
 *   sandbox) is skipped: a sandbox can write its own profile folder, and nothing it wrote may
 *   become code in this app. A marker folder that cannot be listed for another reason than
 *   missing or denied marks every profile, as core reads it.
 *
 * Loading a lifted plugin still asks for the user's approval of its digest, as any other.
 */

import { readdir, rename, rmdir, stat } from 'node:fs/promises'
import { join } from 'node:path'

const PLUGINS = 'desktop-plugins'
const MARKERS = 'profiles_run_elsewhere'

const code = (error: unknown): string =>
  error instanceof Error && 'code' in error && typeof error.code === 'string' ? error.code : ''

/** Directory names under `dir` (none when it is missing or unreadable). */
async function folders(dir: string): Promise<string[]> {
  try {
    return (await readdir(dir, { withFileTypes: true })).filter(entry => entry.isDirectory()).map(e => e.name)
  } catch {
    return []
  }
}

/** Which profiles a plugin runs elsewhere: a set of ids, or 'all' when the marker folder fails closed. */
async function runElsewhere(home: string): Promise<ReadonlySet<string> | 'all'> {
  try {
    const names = await readdir(join(home, MARKERS))
    return new Set(names.filter(name => name.endsWith('.json')).map(name => name.slice(0, -'.json'.length)))
  } catch (error) {
    return ['ENOENT', 'EACCES', 'EPERM'].includes(code(error)) ? new Set() : 'all'
  }
}

const exists = async (path: string): Promise<boolean> =>
  stat(path).then(
    () => true,
    () => false,
  )

/** Moves every profile's desktop plugins into `root`; answers the folders moved. */
/** Runs `step` on each item, one after another (the first profile to hold an id wins it). */
const inTurn = <T>(items: readonly T[], step: (item: T) => Promise<void>): Promise<void> =>
  items.reduce((previous, item) => previous.then(() => step(item)), Promise.resolve())

/** Moves every profile's desktop plugins into `root`; answers the folders moved. */
export async function liftProfileDesktopPlugins(home: string, root: string): Promise<string[]> {
  const marked = await runElsewhere(home)
  if (marked === 'all') return []
  const moved: string[] = []
  const liftOne = async (scoped: string, entry: string): Promise<void> => {
    const to = join(root, entry)
    if (await exists(to)) return
    try {
      await rename(join(scoped, entry), to)
      moved.push(to)
    } catch {
      // Another device or no permission: the folder stays in the profile.
    }
  }
  const profiles = (await folders(join(home, 'profiles'))).filter(name => !marked.has(name.toLowerCase()))
  await inTurn(profiles, async profile => {
    const scoped = join(home, 'profiles', profile, PLUGINS)
    await inTurn(await folders(scoped), entry => liftOne(scoped, entry))
    // Only an empty folder goes; one that still holds a plugin stays for the user.
    await rmdir(scoped).catch(() => undefined)
  })
  return moved
}
