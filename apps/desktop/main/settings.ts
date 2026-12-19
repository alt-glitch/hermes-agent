/**
 * The desktop's own preferences and remembered state, kept in the user-data files earlier
 * versions wrote, under the same names and keys, so an existing install loads unchanged.
 *
 * | file | keys | here |
 * |---|---|---|
 * | `minimize-to-tray.json` | `enabled` | `minimizeToTray` |
 * | `keep-awake.json` | `mode` (or the older `on`), `offered` | `keepAwake` |
 * | `zoom-state.json` | `zoomLevel` | `zoomLevel` |
 * | `updates.json` | `backgroundPrestage` (`branch` kept) | `backgroundPrestage` |
 * | `window-state.json` | `x y width height isMaximized boundsCapturedFullScreen` | `WindowGeometry` |
 * | `disable-f12.json` | `on` | `disableF12` |
 * | `active-profile.json` | `profile`, `defaultRoute`, `connectionProfiles` | `activeProfile` |
 * | `hud-state.json` | `x y width height` | `hud` (`windows/hud.ts`) |
 * | `quick-entry.json` | `enabled`, `shortcut` | `quickEntry` (`windows/quick-entry.ts`) |
 * | `project-dir.json` | `dir` (absolute; `{}` for none) | `projectDir` |
 * | `data-url-read-max.json` | `maxMb` (1-4096, default 16) | `dataUrlReadMaxMb` |
 */

import { statSync } from 'node:fs'
import { isAbsolute, join, resolve } from 'node:path'
import { s } from '@hermes/desktop-ipc'
import type { DesktopSettings, KeepAwake } from '@hermes/desktop-ipc'
import { ProfileChoice } from './profile-choice.ts'
import { JsonFile } from './json-file.ts'
import type { Raw } from './json-file.ts'
import type { Rect } from './geometry.ts'
import { decodeHudState, decodeQuickEntry } from './windows/saved.ts'
import type { QuickEntrySettings } from './windows/saved.ts'

export interface WindowGeometry {
  readonly x: number | null
  readonly y: number | null
  readonly width: number
  readonly height: number
  readonly isMaximized: boolean
  readonly boundsCapturedFullScreen: boolean
}

/**
 * The default project folder only while it is still a folder: a deleted one reads as none, so new
 * chats and terminals fall back as main's readDefaultProjectDir makes them (the file keeps the
 * path; choosing the folder again, or recreating it, brings it back).
 */
const existingFolder = (dir: string | null): string | null => {
  if (dir === null) return null
  try {
    return statSync(dir).isDirectory() ? dir : null
  } catch {
    return null
  }
}

const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)
const ZOOM_LIMIT = 9
const KEEP_AWAKE = ['off', 'while-working', 'always'] as const satisfies readonly KeepAwake[]

/**
 * A computer where nobody chose: awake while a turn runs (main 4bc2efbeb3: a laptop that slept
 * mid-turn froze the turn and, with a local model, the model server; holding the blocker only
 * while working costs nothing at idle).
 */
const DEFAULT_KEEP_AWAKE: KeepAwake = 'while-working'

/** A stored mode; the toggle before modes stored a boolean (`true` meant always). */
const keepAwakeMode = (value: unknown): KeepAwake | null =>
  value === true ? 'always' : value === false ? 'off' : s.isOneOf(KEEP_AWAKE, value) ? value : null

interface KeepAwakeFile {
  readonly mode: KeepAwake
  readonly offered: boolean
}

const flag = (name: string, fallback: boolean) => ({
  decode: (raw: Raw): boolean => {
    const value = raw[name]
    return typeof value === 'boolean' ? value : fallback
  },
  encode: (value: boolean): Raw => ({ [name]: value }),
})

export class Settings {
  readonly #minimizeToTray: JsonFile<boolean>
  readonly #keepAwake: JsonFile<KeepAwakeFile>
  readonly #zoom: JsonFile<number>
  readonly #prestage: JsonFile<boolean>
  readonly #disableF12: JsonFile<boolean>
  readonly #projectDir: JsonFile<string | null>
  readonly #dataUrlMax: JsonFile<number>
  readonly window: JsonFile<WindowGeometry | null>
  readonly activeProfile: ProfileChoice
  readonly hud: JsonFile<Rect | null>
  readonly quickEntry: JsonFile<QuickEntrySettings>

  constructor(userData: string) {
    this.#minimizeToTray = new JsonFile(join(userData, 'minimize-to-tray.json'), flag('enabled', false))
    // `offered`: the one-time keep-awake offer was made on this computer (main writes it too).
    this.#keepAwake = new JsonFile(join(userData, 'keep-awake.json'), {
      decode: (raw): KeepAwakeFile => ({
        mode: keepAwakeMode(raw['mode']) ?? keepAwakeMode(raw['on']) ?? DEFAULT_KEEP_AWAKE,
        offered: raw['offered'] === true,
      }),
      encode: file => ({ ...file }),
    })
    this.#zoom = new JsonFile(join(userData, 'zoom-state.json'), {
      decode: raw =>
        finite(raw['zoomLevel']) ? Math.max(-ZOOM_LIMIT, Math.min(ZOOM_LIMIT, raw['zoomLevel'])) : 0,
      encode: zoomLevel => ({ zoomLevel }),
    })
    // An absent key means on: that is the shipped default.
    this.#prestage = new JsonFile(join(userData, 'updates.json'), {
      decode: raw => raw['backgroundPrestage'] !== false,
      encode: backgroundPrestage => ({ backgroundPrestage }),
    })
    this.#disableF12 = new JsonFile(join(userData, 'disable-f12.json'), flag('on', false))
    this.#projectDir = new JsonFile(join(userData, 'project-dir.json'), {
      decode: raw => {
        const dir = typeof raw['dir'] === 'string' ? raw['dir'].trim() : ''
        return dir !== '' && isAbsolute(dir) ? resolve(dir) : null
      },
      encode: dir => ({ dir: dir ?? undefined }),
    })
    this.#dataUrlMax = new JsonFile(join(userData, 'data-url-read-max.json'), {
      decode: raw => clampMb(raw['maxMb']),
      encode: maxMb => ({ maxMb }),
    })
    this.window = new JsonFile(join(userData, 'window-state.json'), {
      decode: decodeGeometry,
      encode: g => ({ ...g }),
    })
    this.activeProfile = new ProfileChoice(userData)
    this.hud = new JsonFile(join(userData, 'hud-state.json'), {
      decode: decodeHudState,
      encode: rect => (rect === null ? {} : { ...rect }),
    })
    this.quickEntry = new JsonFile(join(userData, 'quick-entry.json'), {
      decode: decodeQuickEntry,
      encode: settings => ({ ...settings }),
    })
  }

  get(): DesktopSettings {
    return {
      minimizeToTray: this.#minimizeToTray.get(),
      keepAwake: this.#keepAwake.get().mode,
      zoomLevel: this.#zoom.get(),
      backgroundPrestage: this.#prestage.get(),
      disableF12: this.#disableF12.get(),
      projectDir: existingFolder(this.#projectDir.get()),
      dataUrlReadMaxMb: this.#dataUrlMax.get(),
    }
  }

  /** The one-time keep-awake offer was made on this computer. */
  get keepAwakeOffered(): boolean {
    return this.#keepAwake.get().offered
  }

  markKeepAwakeOffered(): Promise<unknown> {
    return this.#keepAwake.update(file => ({ ...file, offered: true }))
  }

  /** Each named setting goes through its file's queue; unchanged values are not rewritten. */
  async set(change: Partial<DesktopSettings>): Promise<DesktopSettings> {
    const writes: Promise<unknown>[] = []
    const put = <T>(file: JsonFile<T>, value: T | undefined): void => {
      if (value !== undefined) writes.push(file.update(() => value))
    }
    put(this.#minimizeToTray, change.minimizeToTray)
    const keepAwake = change.keepAwake
    if (keepAwake !== undefined) writes.push(this.#keepAwake.update(file => ({ ...file, mode: keepAwake })))
    put(
      this.#zoom,
      change.zoomLevel === undefined
        ? undefined
        : Math.max(-ZOOM_LIMIT, Math.min(ZOOM_LIMIT, change.zoomLevel)),
    )
    put(this.#prestage, change.backgroundPrestage)
    put(this.#disableF12, change.disableF12)
    put(
      this.#projectDir,
      change.projectDir === undefined ? undefined : change.projectDir && resolve(change.projectDir),
    )
    put(
      this.#dataUrlMax,
      change.dataUrlReadMaxMb === undefined ? undefined : clampMb(change.dataUrlReadMaxMb),
    )
    await Promise.all(writes)
    return this.get()
  }
}

/** `main`'s clamp: 1-4096 MB, 16 when the value is not a number. */
function clampMb(value: unknown): number {
  const n = Number(value)
  return Number.isFinite(n) ? Math.min(4096, Math.max(1, Math.round(n))) : 16
}

function decodeGeometry(raw: Raw): WindowGeometry | null {
  const { x, y, width, height } = raw
  if (!finite(width) || !finite(height)) return null
  const placed = finite(x) && finite(y)
  return {
    x: placed ? Math.round(x) : null,
    y: placed ? Math.round(y) : null,
    width: Math.round(width),
    height: Math.round(height),
    isMaximized: raw['isMaximized'] === true,
    boundsCapturedFullScreen: raw['boundsCapturedFullScreen'] === true,
  }
}
