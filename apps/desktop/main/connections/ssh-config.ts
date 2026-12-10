/**
 * The host aliases in the user's OpenSSH client config, for the SSH host field: every `Host`
 * pattern without wildcards or negation, in file order, following `Include` (relative paths are
 * under `~/.ssh`, globs in the last path part expanded) up to 8 levels deep. Read only.
 */

import { readdirSync, readFileSync } from 'node:fs'
import { basename, dirname, isAbsolute, join } from 'node:path'

const directives = (text: string, name: string): string[] =>
  text
    .split('\n')
    .map(line => line.trim())
    .filter(line => line !== '' && !line.startsWith('#'))
    .flatMap(line => {
      const match = new RegExp(`^${name}(?:\\s*=\\s*|\\s+)(.+)$`, 'i').exec(line)
      return match === null ? [] : (match[1] ?? '').split(/\s+/).filter(token => token !== '')
    })

/** Expands `*` and `?` in the file name part only, as OpenSSH users mostly write them. */
function expand(path: string): string[] {
  const name = basename(path)
  if (!/[*?]/.test(name)) return [path]
  const pattern = new RegExp(
    `^${name
      .replace(/[.+^${}()|[\]\\]/g, '\\$&')
      .replaceAll('*', '.*')
      .replaceAll('?', '.')}$`,
  )
  try {
    return readdirSync(dirname(path))
      .filter(entry => pattern.test(entry))
      .toSorted()
      .map(entry => join(dirname(path), entry))
  } catch {
    return []
  }
}

export function sshHosts(home: string, root = join(home, '.ssh', 'config')): string[] {
  const hosts = new Set<string>()
  const visited = new Set<string>()
  const resolveInclude = (token: string): string =>
    token.startsWith('~/')
      ? join(home, token.slice(2))
      : isAbsolute(token)
        ? token
        : join(home, '.ssh', token)
  const walk = (file: string, depth: number): void => {
    if (depth > 8 || visited.has(file)) return
    visited.add(file)
    let text: string
    try {
      text = readFileSync(file, 'utf8')
    } catch {
      return
    }
    for (const pattern of directives(text, 'host')) {
      if (!/[*?]/.test(pattern) && !pattern.startsWith('!')) hosts.add(pattern)
    }
    for (const token of directives(text, 'include')) {
      for (const path of expand(resolveInclude(token))) walk(path, depth + 1)
    }
  }
  walk(root, 0)
  return [...hosts]
}
