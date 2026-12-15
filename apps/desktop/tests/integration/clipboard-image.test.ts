/**
 * The clipboard's image (main/clipboard-image.ts), main's saveClipboardImage: Electron 44's async
 * clipboard, then under WSL the Windows clipboard through PowerShell. PowerShell is stood in for by
 * real programs (shell scripts run with execFile), so the child-process boundary is the real one.
 */

import { afterAll, describe, expect, test } from 'bun:test'
import { chmodSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import {
  pngFromBase64,
  readClipboardPng,
  runProgram,
  type ClipboardSource,
} from '../../main/clipboard-image.ts'

const dir = mkdtempSync(join(process.env['DESKTOP_TEST_TMP'] ?? tmpdir(), 'clipboard-'))
afterAll(() => rmSync(dir, { recursive: true, force: true }))

const PNG = Uint8Array.of(0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1, 2, 3)
const base64 = Buffer.from(PNG).toString('base64')

/** A stand-in for powershell.exe: prints `out`, exits `code`, and logs its arguments to `log`. */
const program = (name: string, out: string, code = 0): string => {
  const path = join(dir, name)
  writeFileSync(
    path,
    `#!/bin/sh\necho "$@" >> ${join(dir, `${name}.args`)}\nprintf '%s' '${out}'\nexit ${code}\n`,
  )
  chmodSync(path, 0o755)
  return path
}
/** The argument lines the stand-in `name` was run with, one per run. */
const runs = (name: string): string[] => {
  const log = join(dir, `${name}.args`)
  return existsSync(log) ? readFileSync(log, 'utf8').trim().split('\n') : []
}

const blob = (bytes: Uint8Array): Blob => new Blob([bytes], { type: 'image/png' })
const clipboard = (
  ...items: { types: string[]; data?: Uint8Array; vanished?: boolean }[]
): ClipboardSource => ({
  read: async () =>
    items.map(item => ({
      types: item.types,
      getType: async () => {
        if (item.vanished) throw new Error('the type vanished')
        return blob(item.data ?? new Uint8Array())
      },
    })),
})
const empty = clipboard()
const windows = (...candidates: string[]) => ({ run: runProgram, candidates })

describe('the clipboard image', () => {
  test("the clipboard's PNG, past items without one, a vanished type and an empty payload", async () => {
    const png = await readClipboardPng(
      clipboard(
        { types: ['text/plain'] },
        { types: ['image/png'], vanished: true },
        { types: ['image/png'], data: new Uint8Array() },
        { types: ['image/png'], data: PNG },
      ),
      null,
    )
    expect(png).toEqual(PNG)
  })

  test('a read that rejects is no image, not an error', async () => {
    const busy: ClipboardSource = { read: () => Promise.reject(new Error('owner mid-write')) }
    expect(await readClipboardPng(busy, null)).toBeNull()
  })

  test('outside WSL nothing else is asked', async () => {
    expect(await readClipboardPng(empty, null)).toBeNull()
  })

  test("under WSL, an empty Linux clipboard reads the Windows one through PowerShell's encoded command", async () => {
    const ps = program('ps-image', base64)
    expect(await readClipboardPng(empty, { run: runProgram, candidates: [ps] })).toEqual(PNG)
    const [args = ''] = runs('ps-image')
    expect(args).toContain('-STA')
    const encoded = args.split(' ').at(-1) ?? ''
    expect(Buffer.from(encoded, 'base64').toString('utf16le')).toContain(
      '[System.Windows.Forms.Clipboard]::GetImage()',
    )
    // An empty payload on Linux still falls through to Windows (main ed68bf3c57's guard).
    const emptyPng = clipboard({ types: ['image/png'], data: new Uint8Array() })
    expect(await readClipboardPng(emptyPng, { run: runProgram, candidates: [ps] })).toEqual(PNG)
  })

  test('a missing powershell.exe tries the next; empty output stops; garbage tries the next', async () => {
    const good = program('ps-good', base64)
    const none = program('ps-none', '')
    const garbage = program('ps-garbage', 'not a png at all')
    const broken = program('ps-broken', base64, 3)
    expect(await readClipboardPng(empty, windows(join(dir, 'absent.exe'), good))).toEqual(PNG)
    expect(await readClipboardPng(empty, windows(none, good))).toBeNull()
    expect(runs('ps-good')).toHaveLength(1)
    expect(await readClipboardPng(empty, windows(garbage, good))).toEqual(PNG)
    expect(await readClipboardPng(empty, windows(broken, garbage))).toBeNull()
  })

  test('only a whole PNG is accepted from PowerShell', () => {
    expect(pngFromBase64(base64)).toEqual(PNG)
    expect(pngFromBase64(`  ${base64}\n`)).toEqual(PNG)
    expect(pngFromBase64(Buffer.from('GIF89a....').toString('base64'))).toBeNull()
    expect(pngFromBase64(Buffer.from(PNG.slice(0, 7)).toString('base64'))).toBeNull()
  })
})
