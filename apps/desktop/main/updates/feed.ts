/**
 * The electron-updater mechanism: the macOS zip and the Linux AppImage update from the generic
 * feed this build publishes to. A check reports what is available; applying downloads (unless a
 * background pre-stage already did) and then installs on the way out, through the normal quit.
 */

import type { UpdateStatus } from '@hermes/desktop-ipc'
import type { UpdateMechanism } from './updater.ts'
import type { Logger } from '../log.ts'

/** The part of electron-updater's `AppUpdater` this module drives. */
export interface FeedClient {
  autoDownload: boolean
  autoInstallOnAppQuit: boolean
  forceDevUpdateConfig: boolean
  setFeedURL(options: {
    provider: 'generic'
    url: string
    channel: string
    useMultipleRangeRequest?: boolean
  }): void
  checkForUpdates(): Promise<{ updateInfo: { version: string; releaseNotes?: unknown } } | null>
  downloadUpdate(): Promise<unknown>
  quitAndInstall(isSilent?: boolean, isForceRunAfter?: boolean): void
  on(event: 'download-progress', listener: (info: { percent: number }) => void): unknown
}

export interface FeedDeps {
  readonly client: FeedClient
  readonly url: string
  readonly channel: string
  readonly current: string
  readonly log: Logger
  readonly emit: (status: UpdateStatus) => void
  /** Quits through the lifecycle and installs once every child is stopped. */
  readonly installOnQuit: (install: () => void) => void
}

const parts = (v: string): number[] =>
  v
    .split(/[.+-]/)
    .slice(0, 3)
    .map(n => Number.parseInt(n, 10) || 0)

/** Whether version `next` is above `current` (major.minor.patch; anything after is ignored). */
export const newer = (next: string, current: string): boolean => {
  const [a, b] = [parts(next), parts(current)]
  for (let i = 0; i < 3; i += 1) if ((a[i] ?? 0) !== (b[i] ?? 0)) return (a[i] ?? 0) > (b[i] ?? 0)
  return false
}

export class FeedMechanism implements UpdateMechanism {
  readonly #deps: FeedDeps
  #available: { version: string; notes: string | null } | null = null
  #downloaded: string | null = null

  constructor(deps: FeedDeps) {
    this.#deps = deps
    const { client } = deps
    client.autoDownload = false
    client.autoInstallOnAppQuit = false
    client.setFeedURL({
      provider: 'generic',
      url: deps.url,
      channel: deps.channel,
      useMultipleRangeRequest: false,
    })
    client.on('download-progress', info => {
      if (this.#available === null) return
      deps.emit({
        state: 'downloading',
        current: deps.current,
        next: this.#available.version,
        percent: Math.round(info.percent),
      })
    })
  }

  async check(): Promise<UpdateStatus> {
    const { current } = this.#deps
    try {
      const result = await this.#deps.client.checkForUpdates()
      const info = result?.updateInfo
      if (info === undefined || !newer(info.version, current)) {
        this.#available = null
        return { state: 'idle', current, checkedAt: Date.now() }
      }
      const notes = typeof info.releaseNotes === 'string' ? info.releaseNotes : null
      this.#available = { version: info.version, notes }
      return this.#downloaded === info.version
        ? { state: 'ready', current, next: info.version }
        : { state: 'available', current, next: info.version, notes }
    } catch (error) {
      this.#deps.log.warn('updates', 'check failed', { error: String(error) })
      return { state: 'failed', current, code: 'check-failed', message: String(error) }
    }
  }

  /** Downloads the available update in the background so applying it later is quick. */
  async prestage(): Promise<UpdateStatus> {
    const { current } = this.#deps
    const available = this.#available
    if (available === null) return { state: 'idle', current, checkedAt: Date.now() }
    try {
      if (this.#downloaded !== available.version) {
        await this.#deps.client.downloadUpdate()
        this.#downloaded = available.version
      }
      return { state: 'ready', current, next: available.version }
    } catch (error) {
      this.#deps.log.warn('updates', 'download failed', { error: String(error) })
      return { state: 'failed', current, code: 'apply-failed', message: String(error) }
    }
  }

  async apply(): Promise<UpdateStatus> {
    const status = await this.prestage()
    if (status.state === 'ready')
      this.#deps.installOnQuit(() => this.#deps.client.quitAndInstall(false, true))
    return status
  }
}
