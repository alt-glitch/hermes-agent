/**
 * A shell that ends by itself releases its pseudo-terminal (`main/workspace/pty-host.ts`), as main
 * 6abf5f0232 fixed (#128942): node-pty keeps the /dev/ptmx master open until `kill()` runs, so a
 * host that only forgot the session leaked one descriptor per exited shell until macOS could not
 * allocate a PTY. Counted on the real terminal host with node-pty, through /proc.
 */

import { afterAll, expect, test } from 'bun:test'
import { readdirSync, readFileSync, readlinkSync, rmSync } from 'node:fs'
import { ChildRegistry, nodeSpawner } from '../../main/children.ts'
import { Terminals } from '../../main/workspace/terminal.ts'
import { eventually, HOST_SCRIPT, nodeHost, scratch, silent } from './fixtures/workspace.ts'

const dir = scratch('terminal-exit')
afterAll(() => rmSync(dir, { recursive: true, force: true }))

/** The terminal host this test process started. */
const hostPid = (): number | null => {
  for (const entry of readdirSync('/proc')) {
    if (!/^\d+$/.test(entry)) continue
    try {
      const stat = readFileSync(`/proc/${entry}/stat`, 'utf8')
      const ppid = Number(stat.slice(stat.lastIndexOf(')') + 2).split(' ')[1])
      if (ppid === process.pid && readFileSync(`/proc/${entry}/cmdline`, 'utf8').includes(HOST_SCRIPT))
        return Number(entry)
    } catch {
      // Gone while listed.
    }
  }
  return null
}

/** How many pseudo-terminal masters the process holds open. */
const ptyMasters = (pid: number): number =>
  readdirSync(`/proc/${pid}/fd`).filter(fd => {
    try {
      return readlinkSync(`/proc/${pid}/fd/${fd}`) === '/dev/ptmx'
    } catch {
      return false
    }
  }).length

test('five shells that exit by themselves leave the terminal host holding no pseudo-terminal', async () => {
  const children = new ChildRegistry(nodeSpawner, { graceMs: 500 })
  let exits = 0
  const terminals = new Terminals({
    children,
    launch: nodeHost(),
    home: dir,
    shell: () => ({ file: '/bin/sh', args: ['-c', 'exit 3'], name: 'sh' }),
    env: () => ({ PATH: process.env['PATH'] ?? '' }),
    output: () => undefined,
    exited: () => {
      exits += 1
    },
    log: silent,
  })
  try {
    const started = await Promise.all(
      Array.from({ length: 5 }, () => terminals.start(1, { cols: 80, rows: 24 })),
    )
    expect(started.map(result => result.ok)).toEqual([true, true, true, true, true])
    // A tab that shows the terminal (its exit is held until one does).
    for (const result of started) if (result.ok) terminals.attach(1, result.id)
    expect(await eventually(() => exits === 5, 5000)).toBe(true)
    const host = hostPid()
    expect(host).not.toBeNull()
    await eventually(() => ptyMasters(host ?? -1) === 0, 2000)
    expect(ptyMasters(host ?? -1)).toBe(0)
  } finally {
    await terminals.close()
    await children.drain()
  }
})
