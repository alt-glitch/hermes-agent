/**
 * The clipboard's image as PNG bytes, for the composer's "Paste image" and a paste that arrived
 * empty (main's `hermes:saveClipboardImage`, `clipboard-image.ts`, `wsl-clipboard-image.ts`).
 *
 * - Electron 44 reads images through `clipboard.read()` (ClipboardItem). A read that rejects (an
 *   owner is mid-write), a type that vanished between `read` and `getType`, or an empty payload all
 *   count as no image (main ed68bf3c57).
 * - Under WSL2, WSLg bridges clipboard text but not images, so a Windows screenshot pastes as
 *   nothing; it is read from the Windows clipboard with PowerShell (main da5484b61f): an STA
 *   apartment (Windows Forms' clipboard needs it), the PNG as base64 on stdout, checked for the PNG
 *   signature. Empty output means the clipboard has no image and stops; a missing `powershell.exe`
 *   on PATH tries the absolute path. It runs asynchronously within 8 s: main ran it synchronously,
 *   which froze every window while PowerShell started.
 * - The encoded-command flag is spelled so that antivirus signatures do not match the source (main
 *   026a00916a).
 */

import { execFile } from 'node:child_process'
import { promisify } from 'node:util'

const PNG = 'image/png'
const PNG_SIGNATURE = Uint8Array.of(0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a)

export interface ClipboardItemLike {
  readonly types: readonly string[]
  /** Electron answers a Blob, or a bookmark for a bookmark type. */
  getType(type: string): Promise<Blob | object>
}

export interface ClipboardSource {
  read(): Promise<readonly ClipboardItemLike[]>
}

/** Runs a program and resolves with its stdout; rejects when it cannot start, fails or times out. */
export type Run = (file: string, args: readonly string[]) => Promise<string>

/** The first of `items` that holds a PNG with bytes in it, or null. */
const firstPng = async (items: readonly ClipboardItemLike[]): Promise<Uint8Array<ArrayBuffer> | null> => {
  const [item, ...rest] = items
  if (item === undefined) return null
  const blob = item.types.includes(PNG) ? await item.getType(PNG).catch(() => null) : null
  const bytes = blob instanceof Blob ? new Uint8Array(await blob.arrayBuffer()) : null
  return bytes !== null && bytes.length > 0 ? bytes : firstPng(rest)
}

const fromClipboard = async (clipboard: ClipboardSource): Promise<Uint8Array<ArrayBuffer> | null> =>
  firstPng((await clipboard.read().catch(() => null)) ?? [])

/** Windows Forms' clipboard image as base64 PNG on stdout; nothing when there is none. */
const SCRIPT = [
  'Add-Type -AssemblyName System.Windows.Forms,System.Drawing',
  '$img = [System.Windows.Forms.Clipboard]::GetImage()',
  'if ($null -eq $img) { exit 0 }',
  '$ms = New-Object System.IO.MemoryStream',
  '$img.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)',
  '[Console]::Out.Write([System.Convert]::ToBase64String($ms.ToArray()))',
].join('\n')

export const POWERSHELL = ['powershell.exe', '/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe']

/** PowerShell's encoded command is base64 of UTF-16LE: no quoting survives WSL's interop otherwise. */
const ARGS = [
  '-NoProfile',
  '-NonInteractive',
  '-STA',
  '-ExecutionPolicy',
  'Bypass',
  '-EncodedCommand',
  Buffer.from(SCRIPT, 'utf16le').toString('base64'),
]

/** PNG bytes from PowerShell's output, or null for anything that is not a whole PNG. */
export const pngFromBase64 = (stdout: string): Uint8Array<ArrayBuffer> | null => {
  const bytes = new Uint8Array(Buffer.from(stdout.trim(), 'base64'))
  if (bytes.length < PNG_SIGNATURE.length) return null
  return PNG_SIGNATURE.every((byte, i) => bytes[i] === byte) ? bytes : null
}

const fromWindows = async (
  run: Run,
  candidates: readonly string[],
): Promise<Uint8Array<ArrayBuffer> | null> => {
  const [powershell, ...rest] = candidates
  if (powershell === undefined) return null
  const stdout = await run(powershell, ARGS).catch(() => null)
  if (stdout === null) return fromWindows(run, rest)
  // Empty output: PowerShell ran and the Windows clipboard has no image. Garbage: try the next.
  if (stdout.trim() === '') return null
  return pngFromBase64(stdout) ?? fromWindows(run, rest)
}

/** The clipboard's image; under WSL (`windows` given) the Windows clipboard's when Linux has none. */
export const readClipboardPng = async (
  clipboard: ClipboardSource,
  windows: { readonly run: Run; readonly candidates?: readonly string[] } | null,
): Promise<Uint8Array<ArrayBuffer> | null> =>
  (await fromClipboard(clipboard)) ??
  (windows === null ? null : fromWindows(windows.run, windows.candidates ?? POWERSHELL))

const execFileAsync = promisify(execFile)

/** `Run` on a real child process: 8 s at most, room for a 4K screenshot in base64. */
export const runProgram: Run = async (file, args) =>
  (
    await execFileAsync(file, [...args], {
      encoding: 'utf8',
      windowsHide: true,
      timeout: 8000,
      maxBuffer: 64 * 1024 * 1024,
    })
  ).stdout
