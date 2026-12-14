/** Stage a private recovery copy before touching an existing file. Writing the
 * original inode keeps hard links, ACLs and extended attributes in place. */
import { randomUUID } from 'node:crypto'
import { type BigIntStats, constants } from 'node:fs'
import { type FileHandle, copyFile, link, lstat, open, readlink, unlink } from 'node:fs/promises'
import { dirname, join, resolve } from 'node:path'
import { errnoCode, errorMessage } from '../errors.ts'
import { canonical } from './paths.ts'
import { recoveryPath } from './recovery.ts'

const sameFile = (a: BigIntStats, b: BigIntStats) => a.dev === b.dev && a.ino === b.ino

/** realpath resolves existing links. A dangling final link still names the
 * file to create, even if its destination is relative to another folder. */
export async function saveTarget(
  input: string,
  home: string,
  hops = 0,
): Promise<{
  path: string
  existing: BigIntStats | null
}> {
  const path = await canonical(input, home)
  const existing = await lstat(path, { bigint: true }).catch((error: unknown) => {
    if (errnoCode(error) === 'ENOENT') return null
    throw error
  })
  if (!existing?.isSymbolicLink()) return { path, existing }
  if (hops >= 40) throw new Error('Too many symbolic links.')
  return saveTarget(resolve(dirname(path), await readlink(path)), home, hops + 1)
}

/** Write `data[start, end)` at the same offsets, advancing by the count actually written. */
async function writeRange(handle: FileHandle, data: Buffer, start: number, end: number): Promise<void> {
  if (start >= end) return
  const { bytesWritten } = await handle.write(data, start, end - start, start)
  if (!bytesWritten) throw new Error('No bytes written.')
  return writeRange(handle, data, start + bytesWritten, end)
}

/** False means the original changed. On a late failure preserve the complete
 * staged bytes and tell the user where they are. This is not a crash-atomic edit. */
export async function saveText(
  path: string,
  original: BigIntStats | null,
  text: string,
  expected?: string,
  recoveryDir?: string,
  profile?: string,
) {
  const data = Buffer.from(text)
  const previous = expected === undefined ? null : Buffer.from(expected)
  if (previous && original?.size !== BigInt(previous.length)) return false
  const staged = recoveryDir
    ? await recoveryPath(recoveryDir, path, original, profile, data)
    : join(dirname(path), `.hermes-${randomUUID()}.tmp`)
  const copy = await open(staged, 'wx', 0o600)
  let preserve = false
  try {
    try {
      await copy.writeFile(data)
      await copy.sync()
    } finally {
      await copy.close()
    }
    if (!original) {
      // Exclusive publication. A file created during staging wins.
      try {
        await link(staged, path).catch(async (error: unknown) => {
          // Some removable drives and network shares do not support hard links.
          const code = errnoCode(error)
          if (code !== 'EXDEV' && code !== 'ENOTSUP' && code !== 'EOPNOTSUPP' && code !== 'EPERM') throw error
          await copyFile(staged, path, constants.COPYFILE_EXCL)
        })
        return true
      } catch (error) {
        if (errnoCode(error) === 'EEXIST') return false
        throw error
      }
    }
    const access = previous ? constants.O_RDWR : constants.O_WRONLY
    const file = await open(path, access | constants.O_NONBLOCK | constants.O_NOFOLLOW)
    try {
      const info = await file.stat({ bigint: true })
      if (!info.isFile() || !sameFile(info, original)) return false
      if (previous) {
        if (info.size !== original.size) return false
        const disk = Buffer.alloc(previous.length)
        const { bytesRead } = await file.read(disk, 0, disk.length, 0)
        if (bytesRead !== previous.length || !disk.equals(previous)) return false
      }
      const current = await lstat(path, { bigint: true })
      if (!sameFile(current, info) || current.ctimeNs !== info.ctimeNs) return false
      const size = Number(info.size)
      // Allocate any extra blocks before overwriting a single original byte.
      if (data.length > size) {
        try {
          await writeRange(file, data, size, data.length)
        } catch (error) {
          preserve = true
          await file.truncate(size)
          preserve = false
          throw error
        }
      }
      preserve = true
      await writeRange(file, data, 0, Math.min(data.length, size))
      await file.truncate(data.length)
      await file.sync()
      if (!sameFile(await lstat(path, { bigint: true }), info)) throw new Error('The file moved during save.')
    } finally {
      await file.close()
    }
    preserve = false
    return true
  } catch (error) {
    if (!preserve) throw error
    throw new Error(`${errorMessage(error)} The full text is saved in ${staged}`, { cause: error })
  } finally {
    if (!preserve) await unlink(staged).catch(() => undefined)
  }
}
