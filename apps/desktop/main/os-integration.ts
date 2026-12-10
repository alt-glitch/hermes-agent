/**
 * Small pieces of fitting into the operating system, each a function the composition root calls:
 * where downloads go, and the PATH a login shell would have.
 */

import type { Session } from 'electron'
import { extname, join } from 'node:path'
import type { ChildRegistry } from './children.ts'

const EXTENSIONS: Readonly<Record<string, string>> = {
  'image/png': '.png',
  'image/jpeg': '.jpg',
  'image/gif': '.gif',
  'image/webp': '.webp',
  'image/svg+xml': '.svg',
  'application/pdf': '.pdf',
  'text/plain': '.txt',
  'text/markdown': '.md',
  'application/json': '.json',
  'audio/mpeg': '.mp3',
  'audio/wav': '.wav',
  'video/mp4': '.mp4',
  'video/webm': '.webm',
}

/** A download's file name, with an extension from its type when the name has none. */
export function downloadName(name: string, mime: string): string {
  const base = name.trim() === '' ? 'download' : name
  const extension = EXTENSIONS[mime.split(';')[0]?.trim().toLowerCase() ?? '']
  return extname(base) === '' && extension !== undefined ? `${base}${extension}` : base
}

/** Every download (a link, a blob, a media player's Download) offers to save into Downloads. */
export function installDownloads(session: Session, downloads: string): void {
  session.on('will-download', (_event, item) => {
    item.setSaveDialogOptions({
      defaultPath: join(downloads, downloadName(item.getFilename(), item.getMimeType())),
    })
  })
}

const MARK = '__HERMES_PATH__'

/**
 * The PATH the user's login shell sets up. An app started from the Dock, Finder or a desktop
 * entry inherits a minimal PATH without the user's tools (`~/.local/bin`, Homebrew), which the
 * `hermes` launcher and the installer need. Null when the shell does not answer in 3 s.
 */
export async function loginShellPath(
  children: ChildRegistry,
  shell: string | undefined,
): Promise<string | null> {
  if (shell === undefined || shell === '' || process.platform === 'win32') return null
  let child
  try {
    child = children.spawn('login shell PATH', shell, ['-ilc', `printf '${MARK}%s${MARK}' "$PATH"`], {
      stdio: ['ignore', 'pipe', 'ignore'],
    })
  } catch {
    return null
  }
  let out = ''
  child.process.stdout?.on('data', (chunk: Buffer) => {
    if (out.length < 1 << 16) out += chunk.toString('utf8')
  })
  const timer = setTimeout(() => child.process.kill('SIGKILL'), 3000)
  await child.process.exited
  clearTimeout(timer)
  const match = new RegExp(`${MARK}(.*?)${MARK}`, 's').exec(out)
  return match?.[1]?.trim() || null
}

/** The login shell's entries first, then any of ours it lacks. */
export function mergePath(login: string, current: string, delimiter: string): string {
  const seen = new Set<string>()
  return [...login.split(delimiter), ...current.split(delimiter)]
    .filter(entry => entry !== '' && !seen.has(entry) && seen.add(entry))
    .join(delimiter)
}
