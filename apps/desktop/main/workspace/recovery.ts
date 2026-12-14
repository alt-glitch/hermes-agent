/** Keep partial saves out of source control. The name binds a complete copy
 * to a profile and an existing file without persisting either name. */
import { createHash, randomUUID } from 'node:crypto'
import { type BigIntStats, constants } from 'node:fs'
import { lstat, mkdir, open, readdir } from 'node:fs/promises'
import { join } from 'node:path'

const hash = (value: string | Buffer) => createHash('sha256').update(value).digest('hex')
const identity = (path: string, original: BigIntStats) =>
  hash([path, original.dev, original.ino, original.birthtimeNs].join('\0')) + '-'

// Revealing a recovery copy should open a folder with only this profile's drafts.
const folderFor = (root: string, profile: string) => root + '-' + hash(profile)

const privateToUser = (stat: BigIntStats) =>
  process.platform === 'win32' ||
  (process.getuid !== undefined && stat.uid === BigInt(process.getuid()) && (stat.mode & 0o077n) === 0n)

async function trusted(dir: string) {
  const folder = await lstat(dir, { bigint: true })
  return folder.isDirectory() && privateToUser(folder)
}

export async function recoveryPath(
  root: string,
  path: string,
  original: BigIntStats | null,
  profile: string | undefined,
  bytes: Buffer,
) {
  const dir = profile ? folderFor(root, profile) : root
  await mkdir(dir, { mode: 0o700, recursive: true })
  if (!(await trusted(dir))) throw new Error('The recovery folder must be private.')
  const prefix = original && profile ? identity(path, original) + hash(bytes) + '-' : ''
  return join(dir, prefix + randomUUID() + '.tmp')
}

export async function recoveryCopy(root: string, path: string, original: BigIntStats, profile: string) {
  const dir = folderFor(root, profile)
  const prefix = identity(path, original)
  try {
    if (!(await trusted(dir))) return
    const names = (await readdir(dir)).filter(
      name => name.startsWith(prefix) && /^[a-f0-9]{64}-[a-f0-9-]{36}\.tmp$/.test(name.slice(prefix.length)),
    )
    // Only one recovery file is open at a time.
    type Copy = { path: string; modified: number; text: string }
    const newest = async (rest: readonly string[], best: Copy | undefined): Promise<Copy | undefined> => {
      const [name, ...others] = rest
      if (name === undefined) return best
      const copy = await readCopy(join(dir, name), name.slice(prefix.length, prefix.length + 64)).catch(
        () => undefined,
      )
      return newest(others, copy && (!best || copy.modified > best.modified) ? copy : best)
    }
    return await newest(names, undefined)
  } catch {
    // A missing or inaccessible recovery folder must never block a preview.
    return
  }
}

async function readCopy(path: string, digest: string) {
  const before = await lstat(path, { bigint: true })
  // fs.writeText accepts up to one million UTF-16 code units.
  if (!before.isFile() || before.size > 3_000_000n || before.nlink !== 1n || !privateToUser(before)) return
  const handle = await open(path, constants.O_RDONLY | constants.O_NONBLOCK | constants.O_NOFOLLOW)
  try {
    const info = await handle.stat({ bigint: true })
    if (info.ino !== before.ino || info.dev !== before.dev || info.ctimeNs !== before.ctimeNs) return
    const bytes = Buffer.alloc(Number(info.size))
    const { bytesRead } = await handle.read(bytes, 0, bytes.length, 0)
    if (bytesRead !== bytes.length || hash(bytes) !== digest || bytes.includes(0)) return
    const text = bytes.toString('utf8')
    if (text.length > 1_000_000 || text.includes('\uFFFD')) return
    return { path, modified: Number(info.mtimeMs), text }
  } finally {
    await handle.close()
  }
}
