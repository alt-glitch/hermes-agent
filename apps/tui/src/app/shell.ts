/**
 * `!cmd` and `{!cmd}` (`INVENTORY.md` §4.7). Main runs them through its gateway's `shell.exec`; the
 * wire has no shell verb and the backend runs on this machine, so the UI runs them itself, with
 * `sh -c` in the session's working directory, under main's limits: 30 s, the last 4000 characters
 * of stdout and 2000 of stderr.
 */

import { spawn } from 'node:child_process'

export interface ShellResult {
  readonly stdout: string
  readonly stderr: string
  readonly code: number
}

const TIMEOUT_MS = 30_000

export function runShell(command: string, cwd: string, timeoutMs = TIMEOUT_MS): Promise<ShellResult> {
  return new Promise((resolve, reject) => {
    const child = spawn('/bin/sh', ['-c', command], { cwd, stdio: ['ignore', 'pipe', 'pipe'] })
    let stdout = ''
    let stderr = ''
    let timedOut = false
    const timer = setTimeout(() => {
      timedOut = true
      child.kill('SIGKILL')
    }, timeoutMs)
    child.stdout.setEncoding('utf8').on('data', (chunk: string) => (stdout += chunk))
    child.stderr.setEncoding('utf8').on('data', (chunk: string) => (stderr += chunk))
    child.on('error', error => {
      clearTimeout(timer)
      reject(error)
    })
    child.on('close', (code, signal) => {
      clearTimeout(timer)
      if (timedOut) reject(new Error(`command timed out (${Math.round(timeoutMs / 1000)}s)`))
      else
        resolve({
          stdout: stdout.slice(-4000),
          stderr: stderr.slice(-2000),
          code: code ?? (signal === null ? 0 : 128),
        })
    })
  })
}

/** What a command printed, as main shows and splices it: stdout and stderr joined, trimmed. */
export function shellOutput(result: ShellResult): string {
  return [result.stdout, result.stderr]
    .filter(text => text !== '')
    .join('\n')
    .trim()
}

const INTERPOLATION = /\{!(.+?)\}/g

export function hasInterpolation(text: string): boolean {
  return /\{!.+?\}/.test(text)
}

/**
 * `text` with every `{!cmd}` replaced by what `run` gave for it, each in its own place. The
 * commands run at once; any failure rejects the whole text (the model never gets a placeholder
 * standing in for output the user expected).
 */
export async function interpolate(text: string, run: (command: string) => Promise<string>): Promise<string> {
  const matches = [...text.matchAll(INTERPOLATION)]
  const outputs = await Promise.all(matches.map(match => run(match[1] ?? '')))
  let out = ''
  let last = 0
  matches.forEach((match, i) => {
    out += text.slice(last, match.index) + (outputs[i] ?? '')
    last = match.index + match[0].length
  })
  return out + text.slice(last)
}
