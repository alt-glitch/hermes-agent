/**
 * The keys of the root Hermes home's `config.yaml` the app itself reads, parsed once at entry,
 * before `ready` (Chromium only takes some switches from the browser process's command line
 * before then). A missing or broken file, or a key of the wrong type, means the default: a bad
 * config never blocks the launch, and the log says what was ignored.
 *
 * | key | meaning |
 * |---|---|
 * | `desktop.electron_flags` | extra Chromium switches (list, or one string split on spaces) |
 * | `desktop.renderer_max_old_space_mb` | the renderer's V8 heap ceiling (`--js-flags=--max-old-space-size=N`) |
 * | `desktop.renderer_accessibility` | force the accessibility tree on (screen readers) |
 * | `desktop.ssh_path`, `desktop.ssh_connect_timeout`, `desktop.ssh_forward_timeout` | the SSH client and its budgets (s) |
 * | `updates.desktop_feed_base_url` | where the app looks for its updates |
 */

import { readFileSync } from 'node:fs'
import { join } from 'node:path'

export interface DesktopConfig {
  readonly electronFlags: readonly string[]
  readonly rendererMaxOldSpaceMb: number | null
  readonly rendererAccessibility: boolean | null
  readonly sshPath: string | null
  readonly sshConnectTimeoutS: number | null
  readonly sshForwardTimeoutS: number | null
  readonly updateFeedBase: string | null
  /** Keys present but ignored, for the log. */
  readonly ignored: readonly string[]
}

export const NO_CONFIG: DesktopConfig = {
  electronFlags: [],
  rendererMaxOldSpaceMb: null,
  rendererAccessibility: null,
  sshPath: null,
  sshConnectTimeoutS: null,
  sshForwardTimeoutS: null,
  updateFeedBase: null,
  ignored: [],
}

const record = (value: unknown): Readonly<Record<string, unknown>> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}

const WORDS: Readonly<Record<string, boolean>> = {
  true: true,
  yes: true,
  on: true,
  '1': true,
  false: false,
  no: false,
  off: false,
  '0': false,
}

/** Reads `<home>/config.yaml`; only parses YAML when the file has a key this app reads. */
export async function readDesktopConfig(hermesHome: string): Promise<DesktopConfig> {
  let text: string
  try {
    text = readFileSync(join(hermesHome, 'config.yaml'), 'utf8')
  } catch {
    return NO_CONFIG
  }
  if (!/^(desktop|updates)\s*:/m.test(text)) return NO_CONFIG
  const { parse } = await import('yaml')
  let document: unknown
  try {
    document = parse(text)
  } catch {
    return { ...NO_CONFIG, ignored: ['config.yaml (not valid YAML)'] }
  }
  return desktopConfigOf(document)
}

const positive = (value: unknown): number | null =>
  typeof value === 'number' && Number.isFinite(value) && value > 0 ? value : null
const text = (value: unknown): string | null =>
  typeof value === 'string' && value.trim() !== '' ? value.trim() : null

export function desktopConfigOf(document: unknown): DesktopConfig {
  const desktop = record(record(document)['desktop'])
  const updates = record(record(document)['updates'])
  const ignored: string[] = []
  const pick = <T>(key: string, value: unknown, read: (value: unknown) => T | null): T | null => {
    if (value === undefined || value === null) return null
    const parsed = read(value)
    if (parsed === null) ignored.push(key)
    return parsed
  }
  return {
    electronFlags:
      pick('desktop.electron_flags', desktop['electron_flags'], value =>
        typeof value === 'string'
          ? value.split(/\s+/).filter(Boolean)
          : Array.isArray(value) && value.every(item => typeof item === 'string')
            ? (value as string[]).map(item => item.trim()).filter(Boolean)
            : null,
      ) ?? [],
    rendererMaxOldSpaceMb: pick(
      'desktop.renderer_max_old_space_mb',
      desktop['renderer_max_old_space_mb'],
      value => {
        const mb = positive(value)
        return mb === null ? null : Math.floor(mb)
      },
    ),
    rendererAccessibility: pick('desktop.renderer_accessibility', desktop['renderer_accessibility'], value =>
      typeof value === 'boolean' ? value : (WORDS[String(value).toLowerCase()] ?? null),
    ),
    sshPath: pick('desktop.ssh_path', desktop['ssh_path'], text),
    sshConnectTimeoutS: pick('desktop.ssh_connect_timeout', desktop['ssh_connect_timeout'], positive),
    sshForwardTimeoutS: pick('desktop.ssh_forward_timeout', desktop['ssh_forward_timeout'], positive),
    updateFeedBase: pick('updates.desktop_feed_base_url', updates['desktop_feed_base_url'], value => {
      const url = text(value)
      return url !== null && /^https?:\/\//.test(url) ? url.replace(/\/+$/, '') : null
    }),
    ignored,
  }
}

export interface Switch {
  readonly name: string
  readonly value?: string
}

/**
 * The switches to add for `config`, given what is already on the command line: a switch the
 * command line has is left alone, and every `--js-flags` source (the command line, the config's
 * flags, the heap ceiling) is merged into one, since a later `--js-flags` replaces an earlier one.
 */
export function launchSwitches(config: DesktopConfig, argv: readonly string[]): readonly Switch[] {
  const onCommandLine = new Set<string>()
  const js: string[] = []
  const added: Switch[] = []
  const take = (flag: string, fromArgv: boolean): void => {
    const match = /^--([^=\s]+)(?:=(.*))?$/.exec(flag.trim())
    if (match === null) return
    const [, name = '', value] = match
    if (name === 'js-flags') js.push(...(value ?? '').split(/\s+/).filter(Boolean))
    else if (fromArgv) onCommandLine.add(name)
    else if (!onCommandLine.has(name)) added.push(value === undefined ? { name } : { name, value })
  }
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i] ?? ''
    const next = argv[i + 1]
    // `--js-flags <value>` is as valid as `--js-flags=<value>`, and its value starts with a dash.
    if (arg === '--js-flags' && next !== undefined) {
      take(`${arg}=${next}`, true)
      i += 1
    } else take(arg, true)
  }
  for (const flag of config.electronFlags) take(flag, false)
  if (config.rendererMaxOldSpaceMb !== null && !js.some(part => part.startsWith('--max-old-space-size=')))
    js.push(`--max-old-space-size=${config.rendererMaxOldSpaceMb}`)
  if (js.length > 0) added.push({ name: 'js-flags', value: [...new Set(js)].join(' ') })
  return added
}
