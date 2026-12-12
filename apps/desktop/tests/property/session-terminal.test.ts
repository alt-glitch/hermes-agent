import { expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { existsSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { resumeScript, terminalLaunch } from '../../main/session-terminal.ts'

const find = (name: string) => (['xterm', 'kitty', 'gnome-terminal', 'wt.exe'].includes(name) ? name : null)

const input = { sessionId: 's1', profile: 'work', cwd: '/home' }
test('native terminals receive one launcher and fall back without consulting a shell command string', () => {
  expect(terminalLaunch('linux', 'a.sh', '/tmp/a b', find)).toEqual({
    command: 'gnome-terminal',
    args: ['--', '/bin/sh', '/tmp/a b/a.sh'],
  })
  expect(terminalLaunch('win32', 'a.cmd', 'C:\\x', find).command).toBe('wt.exe')
  expect(terminalLaunch('win32', 'a.cmd', 'C:\\x', () => null).args).toContain('start')
  expect(terminalLaunch('darwin', 'a.command', '/tmp', find).args).toEqual(['/tmp/a.command'])
  expect(() => terminalLaunch('linux', 'a.sh', '/tmp', () => null)).toThrow('No terminal')
})

test('typeable path percent signs survive cmd while unsafe controls and quotes do not reach a batch line', () => {
  const script = resumeScript(true, 'C:\\Hermes 100%\\run.cmd', 'C:\\%home%', { ...input, cwd: 'C:\\A & B' })
  expect(script).toContain('100%%')
  expect(script).toContain('HERMES_HOME=C:\\%%home%%')
  expect(script).toContain('cd /d "C:\\A & B"')
  expect(script).toContain('DisableDelayedExpansion')
  for (const symbol of ['"', '\u0000', '\n', '\r', '\u007f', '\t']) {
    expect(() => resumeScript(true, 'hermes', 'home', { ...input, cwd: 'C:\\work' + symbol })).toThrow()
  }
  expect(() => resumeScript(false, 'hermes', 'home', { ...input, sessionId: 's1\n' })).toThrow()
})

test.skipIf(process.platform === 'win32')(
  'a real POSIX shell passes the exact id, profile, directory, and home and removes its launcher',
  () => {
    const cwd = mkdtempSync(join(tmpdir(), "hermes t'\t$ & "))
    try {
      const command = join(cwd, 'hermes')
      const file = join(cwd, 'resume.command')
      const root = join(cwd, 'data\n# %')
      const sessionId = "a'b&c;$HOME"
      const script = resumeScript(false, command, root, { ...input, cwd, sessionId })
      writeFileSync(command, '#!/bin/sh\nprintf "%s\\0" "$PWD" "$HERMES_HOME" "$@"\n', { mode: 0o700 })
      writeFileSync(file, script, { mode: 0o700 })
      const run = spawnSync('/bin/sh', [file], { encoding: 'utf8' })
      expect(run.status).toBe(0)
      expect(run.stdout.split('\0')).toEqual([
        cwd,
        root,
        '--profile',
        'work',
        '--tui',
        '--resume',
        sessionId,
        '',
      ])
      expect(existsSync(file)).toBe(false)
    } finally {
      rmSync(cwd, { recursive: true, force: true })
    }
  },
)
