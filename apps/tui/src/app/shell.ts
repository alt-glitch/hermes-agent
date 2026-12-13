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

export { hasInterpolation, interpolate, shellOutput } from '../run/shell'
