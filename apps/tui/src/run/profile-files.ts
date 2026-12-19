/**
 * The profile's look and settings when they change on disk, not only through this terminal: main's TUI gateway
 * watches the active skin's file and the config (tui_gateway/change_watcher.py: `skin.changed` "on a name switch
 * OR a live color edit of the active skin"), so a person who edits `config.yaml` or `skins/<name>.yaml` by hand
 * sees it at once. This terminal and its backend share the machine, so it looks itself: at most once a second it
 * reads the times `config.yaml` and the files in `skins/` last changed, and when any moved and then held still for
 * one more look (an editor or a program may still be writing; main's watcher waits for a settled time too), the
 * profile is read again, as on `config.changed`. The first look only records them.
 */

import { readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'

const EVERY_MS = 1000

export class ProfileFiles {
  private seen: string | null = null
  /** A change seen once, read when the next look finds it unchanged. */
  private moving: string | null = null
  private last = Number.NEGATIVE_INFINITY

  constructor(
    private readonly home: () => string,
    private readonly changed: () => Promise<void>,
  ) {}

  /** The app's clock: read again when a file moved since the last look. */
  async tick(now = Date.now()): Promise<void> {
    if (now - this.last < EVERY_MS) return
    this.last = now
    const files = signature(this.home())
    if (this.seen === null || files === this.seen) {
      this.seen ??= files
      this.moving = null
      return
    }
    if (files !== this.moving) {
      this.moving = files // still moving: look again before reading
      return
    }
    this.seen = files
    this.moving = null
    await this.changed()
  }
}

/** Each watched file with the time it last changed (`-` when it is not there). */
function signature(home: string): string {
  const skins = join(home, 'skins')
  let names: string[] = []
  try {
    names = readdirSync(skins).filter(name => /\.ya?ml$/.test(name))
  } catch {
    names = [] // no skins folder: only the built-in skins
  }
  return [join(home, 'config.yaml'), ...names.toSorted().map(name => join(skins, name))]
    .map(path => `${path}@${changedAt(path)}`)
    .join('\n')
}

function changedAt(path: string): string {
  try {
    return String(statSync(path).mtimeMs)
  } catch {
    return '-'
  }
}
