/**
 * Read host aliases and literal defaults for the SSH form. Leave the actual connection to OpenSSH.
 * Do not launch ssh -G while browsing the form, because evaluating Match exec can run commands.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { basename, dirname, isAbsolute, join } from 'node:path'
import type { SshDefaults } from '@hermes/desktop-ipc'
import { parseSsh } from './registry.ts'

const pattern = (name: string, flags = '') =>
  new RegExp(
    '^' +
      name
        .replace(/[.+^$()|{}[\]\\]/g, '\\$&')
        .replaceAll('*', '.*')
        .replaceAll('?', '.') +
      '$',
    flags,
  )

function includes(home: string, token: string): string[] {
  const path = token.startsWith('~/')
    ? join(home, token.slice(2))
    : isAbsolute(token)
      ? token
      : join(home, '.ssh', token)
  const name = basename(path)
  if (!/[*?]/.test(name)) return [path]
  const glob = pattern(name)
  try {
    return readdirSync(dirname(path))
      .filter(entry => glob.test(entry))
      .toSorted()
      .map(entry => join(dirname(path), entry))
  } catch {
    return []
  }
}

function matches(host: string, patterns: readonly string[]): boolean {
  let matched = false
  for (const entry of patterns) {
    const negative = entry.startsWith('!')
    if (pattern(negative ? entry.slice(1) : entry, 'i').test(host)) {
      if (negative) return false
      matched = true
    }
  }
  return matched
}

function directives(file: string): { key: string; values: string[] }[] {
  let text: string
  try {
    if (!statSync(file).isFile()) return []
    text = readFileSync(file, 'utf8')
  } catch {
    return []
  }
  const lines = []
  for (const line of text.split('\n')) {
    const parts = /^\s*([a-z]+)(?:\s*=\s*|\s+)(.*)$/i.exec(line)
    if (!parts?.[1] || !parts[2]) continue
    const values = []
    for (const token of parts[2].matchAll(/"([^"]*)"|'([^']*)'|([^\s"']+)/g)) {
      if (token[3]?.startsWith('#')) break
      values.push(token[1] ?? token[2] ?? token[0])
    }
    if (values.length) lines.push({ key: parts[1].toLowerCase(), values })
  }
  return lines
}

export function sshHosts(home: string, root = join(home, '.ssh', 'config')): string[] {
  const hosts = new Set<string>()
  const visited = new Set<string>()
  const walk = (file: string, depth: number): void => {
    if (depth > 8 || visited.has(file)) return
    visited.add(file)
    const lines = directives(file)
    for (const { key, values } of lines) {
      if (key !== 'host') continue
      for (const name of values) if (!/[*?\s]|^[!-]/.test(name)) hosts.add(name)
    }
    for (const { key, values } of lines) {
      if (key !== 'include') continue
      for (const value of values) for (const path of includes(home, value)) walk(path, depth + 1)
    }
  }
  walk(root, 0)
  return [...hosts]
}

/** Use the first matching value in file order. Keep the alias in the form so OpenSSH can
 * still apply HostName, ProxyJump and any other settings when the user connects. */
export function sshDefaults(home: string, destination: string): SshDefaults {
  const target = parseSsh({ host: destination })
  if (!target) return { user: null, port: null, keyPath: null }
  const { host } = target
  const fields = new Map<string, string>()
  const visited = new Set<string>()
  const read = (file: string, depth: number): void => {
    if (depth > 8 || visited.has(file)) return
    visited.add(file)
    let active = true
    for (const { key, values } of directives(file)) {
      if (key === 'host') active = matches(host, values)
      else if (key === 'match') active = false
      else if (active && key === 'include') {
        for (const value of values) for (const path of includes(home, value)) read(path, depth + 1)
      } else if (active && values.length === 1 && values[0] && !fields.has(key)) {
        if (key === 'user' || key === 'port' || key === 'identityfile') fields.set(key, values[0])
      }
    }
  }
  read(join(home, '.ssh', 'config'), 0)
  const user = fields.get('user')
  const port = Number(fields.get('port'))
  const keyPath = fields.get('identityfile')
  return {
    user: target.user ?? (user && !/[\s%$]/.test(user) ? user : null),
    port: target.port ?? (Number.isInteger(port) && port > 0 && port <= 65535 && port !== 22 ? port : null),
    keyPath: keyPath && !/[%$]|^none$/i.test(keyPath) ? keyPath : null,
  }
}
