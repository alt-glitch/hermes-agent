/**
 * Waiting for a `hermes update` that is replacing the code a local backend would run from.
 *
 * `hermes update` writes `<root>/.hermes-update-in-progress` while it works (`main`'s format:
 * line 1 the owner's pid, line 2 when it started, line 3 `ct:<seconds>`, the owner's creation
 * time) and removes it when it ends. A desktop opened meanwhile must not start a backend on the
 * install being swapped (`main` #50238), so the local dial holds, tells the user why ("An update is
 * still finishing ..."), and goes on by itself once the marker is gone or its owner is.
 *
 * The owner is alive when its pid runs and that process was created no later than the marker
 * says (a reused pid belongs to a process created after it). Where the creation time cannot be
 * read (Windows), a marker older than 20 minutes is stale, as `main` treats its v1 markers. The
 * desktop never deletes the marker: `hermes update` owns it. "Start anyway" (the user's choice,
 * logged) skips the wait for that marker.
 */

import { spawnSync } from 'node:child_process'
import { readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { errnoCode } from '../errors.ts'

export const MARKER = '.hermes-update-in-progress'
const STALE_WITHOUT_IDENTITY_MS = 20 * 60_000
/** How far a creation time read here may sit after the one recorded (clock rounding, `ps` seconds). */
const TOLERANCE_S = 2

export interface Marker {
  readonly pid: number
  /** The owner's creation time in Unix seconds, when the marker records one. */
  readonly createdAt: number | null
  /** When the marker file was written (its mtime), Unix ms. */
  readonly writtenAt: number
}

export function parseMarker(text: string, writtenAt: number): Marker | null {
  const lines = text
    .replace(/^﻿/, '')
    .split('\n')
    .map(line => line.replace(/\r$/, ''))
  const pid = Number(lines[0])
  if (!Number.isSafeInteger(pid) || pid <= 0) return null
  const ct = /^ct:(\d+(?:\.\d+)?)$/.exec(lines[2] ?? '')
  return { pid, createdAt: ct === null ? null : Number(ct[1]), writtenAt }
}

export function readMarker(root: string): Marker | null {
  const path = join(root, MARKER)
  try {
    return parseMarker(readFileSync(path, 'utf8'), statSync(path).mtimeMs)
  } catch {
    return null
  }
}

/** A process's creation time in Unix seconds, or null where this platform cannot say cheaply. */
export function creationTime(pid: number, platform: NodeJS.Platform): number | null {
  try {
    if (platform === 'linux') {
      const stat = readFileSync(`/proc/${pid}/stat`, 'utf8')
      const ticks = Number(stat.slice(stat.lastIndexOf(')') + 2).split(' ')[19])
      const boot = /^btime (\d+)$/m.exec(readFileSync('/proc/stat', 'utf8'))
      return boot === null || !Number.isFinite(ticks) ? null : Number(boot[1]) + ticks / 100
    }
    if (platform === 'darwin') {
      const out = spawnSync('ps', ['-o', 'lstart=', '-p', String(pid)], { encoding: 'utf8', timeout: 2000 })
      const when = Date.parse(out.stdout.trim())
      return Number.isFinite(when) ? when / 1000 : null
    }
  } catch {
    // Gone between the checks, or unreadable: no identity.
  }
  return null
}

const running = (pid: number): boolean => {
  try {
    process.kill(pid, 0)
    return true
  } catch (error) {
    // EPERM: alive under another user.
    return errnoCode(error) === 'EPERM'
  }
}

export interface Probe {
  readonly running: (pid: number) => boolean
  readonly creationTime: (pid: number) => number | null
  readonly now: () => number
}

export const systemProbe = (platform: NodeJS.Platform): Probe => ({
  running,
  creationTime: pid => creationTime(pid, platform),
  now: () => Date.now(),
})

/** Whether the marker's owner is still the update that wrote it. */
export function ownerAlive(marker: Marker, probe: Probe): boolean {
  if (!probe.running(marker.pid)) return false
  const created = marker.createdAt === null ? null : probe.creationTime(marker.pid)
  if (marker.createdAt !== null && created !== null) return created <= marker.createdAt + TOLERANCE_S
  return probe.now() - marker.writtenAt < STALE_WITHOUT_IDENTITY_MS
}

/** `main`'s boot message while an update runs. */
export const holdMessage = (pid: number): string =>
  `An update is still finishing (process ${pid}) — Hermes will start automatically when it completes…`

export interface UpdateHold {
  readonly pid: number
  readonly message: string
  /** When this desktop first saw the hold, Unix ms. */
  readonly since: number
}

const POLL_MS = 1000

/**
 * The local dial's gate: `wait` resolves once no live update holds the install, reporting the
 * hold while it lasts; `startAnyway` lets the current wait go on over the marker it is held by.
 */
export class UpdateGate {
  readonly #root: string
  readonly #probe: Probe
  readonly #log: (message: string) => void
  #overridden: string | null = null
  #wake: (() => void) | null = null

  constructor(root: string, probe: Probe, log: (message: string) => void) {
    this.#root = root
    this.#probe = probe
    this.#log = log
  }

  async wait(report: (hold: UpdateHold) => void): Promise<void> {
    let since: number | null = null
    for (;;) {
      const marker = readMarker(this.#root)
      if (marker === null || !ownerAlive(marker, this.#probe)) return
      if (this.#overridden === keyOf(marker)) return
      since ??= this.#probe.now()
      report({ pid: marker.pid, message: holdMessage(marker.pid), since })
      // oxlint-disable-next-line no-await-in-loop -- polling the marker until it clears
      await new Promise<void>(resolve => {
        const timer = setTimeout(resolve, POLL_MS)
        this.#wake = () => {
          clearTimeout(timer)
          resolve()
        }
      })
      this.#wake = null
    }
  }

  /**
   * The user chose to start over the live update they were shown (`pid`); logged, and the marker
   * is left alone. A click on a hold that has since been replaced by another update is refused, as
   * main binds Start anyway to the confirmed hold's id (update-hold-wiring.ts:208).
   */
  startAnyway(pid: number): boolean {
    const marker = readMarker(this.#root)
    if (marker === null) return false
    if (marker.pid !== pid) {
      this.#log(
        `Start anyway refused: the update shown (process ${pid}) is not the one holding now (process ${marker.pid}).`,
      )
      return false
    }
    this.#overridden = keyOf(marker)
    this.#log(
      `USER OVERRIDE: Start anyway over the update marker of process ${marker.pid}; starting the local backend without waiting. The marker is left in place.`,
    )
    this.#wake?.()
    return true
  }
}

const keyOf = (marker: Marker): string => `${marker.pid}:${marker.writtenAt}`
