/**
 * How the Windows builds update. Neither replaces files itself: Windows owns the package.
 *
 * - `app-installer` (the MSIX installed from an `.appinstaller` feed): a check reads the feed's
 *   descriptor and compares its bundle version with this one; applying hands the descriptor to
 *   `Add-AppxPackage -AppInstallerFile` in a PowerShell that outlives the app (Windows shuts the
 *   app down to swap the package), then starts the new package and lets the app quit.
 * - `microsoft-store`: the Store updates the package; applying opens the Store's updates page.
 *
 * The OS-facing pieces (fetch, the detached PowerShell, opening a URI) are passed in.
 */

import type { UpdateStatus } from '@hermes/desktop-ipc'
import type { Logger } from './log.ts'
import { newer } from './update-feed.ts'
import type { UpdateMechanism } from './updater.ts'

/** The version a `.appinstaller` descriptor offers: its main bundle's or package's, as x.y.z. */
export function descriptorVersion(xml: string): string | null {
  const main = /<Main(?:Bundle|Package)\b[^>]*?\sVersion="(\d+)\.(\d+)\.(\d+)(?:\.\d+)?"/.exec(xml)
  return main === null ? null : `${main[1]}.${main[2]}.${main[3]}`
}

/** PowerShell single-quoted literal. */
const quote = (text: string): string => `'${text.replaceAll("'", "''")}'`

/** The script the detached PowerShell runs: install from the descriptor, then start the app. */
export function appInstallerScript(descriptor: string, packageName: string, applicationId: string): string {
  return [
    "$ErrorActionPreference = 'Stop'",
    `Add-AppxPackage -AppInstallerFile ${quote(descriptor)} -ForceApplicationShutdown`,
    `$package = Get-AppxPackage -Name ${quote(packageName)} | Select-Object -First 1`,
    `Start-Process ("shell:AppsFolder\\" + $package.PackageFamilyName + "!" + ${quote(applicationId)})`,
  ].join('; ')
}

export interface AppInstallerDeps {
  readonly descriptorUrl: string
  readonly current: string
  readonly msix: { readonly identityName: string; readonly applicationId: string }
  readonly fetchText: (url: string) => Promise<string>
  /** Writes the descriptor where PowerShell can read it; returns the path. */
  readonly save: (text: string) => Promise<string>
  /** Starts `powershell.exe` with `script`, detached: it must outlive the app. */
  readonly runDetached: (script: string) => void
  readonly quit: () => void
  readonly log: Logger
}

export class AppInstallerMechanism implements UpdateMechanism {
  readonly #deps: AppInstallerDeps
  #offered: { readonly version: string; readonly descriptor: string } | null = null

  constructor(deps: AppInstallerDeps) {
    this.#deps = deps
  }

  async check(): Promise<UpdateStatus> {
    const { current } = this.#deps
    try {
      const descriptor = await this.#deps.fetchText(this.#deps.descriptorUrl)
      const version = descriptorVersion(descriptor)
      if (version === null) throw new Error('the update feed has no package version')
      if (!newer(version, current)) {
        this.#offered = null
        return { state: 'idle', current, checkedAt: Date.now() }
      }
      this.#offered = { version, descriptor }
      return { state: 'available', current, next: version, notes: null }
    } catch (error) {
      return { state: 'failed', current, code: 'check-failed', message: String(error) }
    }
  }

  async apply(): Promise<UpdateStatus> {
    const { current, msix } = this.#deps
    const offered = this.#offered
    if (offered === null) return { state: 'idle', current, checkedAt: null }
    try {
      const path = await this.#deps.save(offered.descriptor)
      this.#deps.runDetached(appInstallerScript(path, msix.identityName, msix.applicationId))
      this.#deps.log.info('updates', `App Installer takes over for ${offered.version}`)
      this.#deps.quit()
      return { state: 'ready', current, next: offered.version }
    } catch (error) {
      return { state: 'failed', current, code: 'apply-failed', message: String(error) }
    }
  }
}

/** The Store package: it updates itself; "Update" opens the Store where the user can run it. */
export class StoreMechanism implements UpdateMechanism {
  readonly #current: string
  readonly #open: (uri: string) => Promise<void>

  constructor(current: string, open: (uri: string) => Promise<void>) {
    this.#current = current
    this.#open = open
  }

  check(): Promise<UpdateStatus> {
    return Promise.resolve({ state: 'idle', current: this.#current, checkedAt: Date.now() })
  }

  async apply(): Promise<UpdateStatus> {
    await this.#open('ms-windows-store://downloadsandupdates')
    return { state: 'idle', current: this.#current, checkedAt: Date.now() }
  }
}
