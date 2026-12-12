import { expect, test } from 'bun:test'
import { Readable } from 'node:stream'
import { ChildRegistry } from '../../main/children.ts'
import { shellDirectory, Terminals } from '../../main/workspace/terminal.ts'
import type { FromHost } from '../../main/workspace/pty-protocol.ts'
import { silent } from '../integration/fixtures/workspace.ts'

test('a shell that exits before its gateway disconnects still reports one exit on late attach', async () => {
  const target = new AbortController()
  const child = Promise.withResolvers<number>()
  const children = new ChildRegistry(() => ({ pid: 2, exited: child.promise, kill: () => child.resolve(0) }))
  const actions: string[] = []
  let receive: (event: FromHost) => void = silent.flush
  const terminals = new Terminals({
    children,
    log: silent,
    home: '/device',
    launch: registry => ({
      child: registry.spawn('fake host', 'host', [], {}),
      port: {
        onMessage: fn => {
          receive = fn
        },
        post: ({ type, id }) => {
          actions.push(type)
          if (type === 'kill') receive({ type: 'killed', id })
          if (type !== 'start') return
          receive({ type: 'started', id, pid: 3 })
          receive({ type: 'data', id, data: 'from the old connection' })
          receive({ type: 'exit', id, code: 255, signal: null })
        },
      },
    }),
    shell: () => ({ name: 'sh', file: '/bin/sh', args: [] }),
    env: () => ({}),
    output: () => actions.push('data'),
    exited: () => actions.push('exit'),
  })
  const shell = await terminals.start(1, { cols: 80, rows: 24 }, { kind: 'device', signal: target.signal })
  if (!shell.ok) throw new Error(shell.reason)
  target.abort()
  terminals.attach(1, shell.id)
  terminals.attach(1, shell.id)
  expect(actions).toEqual(['start', 'kill', 'exit'])
  expect(terminals.size).toBe(0)
  await terminals.close()
  await children.drain()
})

test('terminal cwd uses the OS for the specific local process, preserving full paths', async () => {
  let output = 'p42\0\nn/a folder/line\nbreak \0\n'
  const calls: string[][] = []
  const children = new ChildRegistry((command, args) => {
    calls.push([command, ...args])
    return {
      pid: 3,
      kill: () => undefined,
      stdout: Readable.from([Buffer.from(output)]),
      exited: Promise.resolve(0),
    }
  })
  if (process.platform === 'linux')
    expect(await shellDirectory(children, process.pid, 'linux')).toBe(process.cwd())
  expect(await shellDirectory(children, 42, 'win32')).toBeNull()
  expect(await shellDirectory(children, 0, 'darwin')).toBeNull()
  expect(calls).toHaveLength(0)
  expect(await shellDirectory(children, 42, 'darwin')).toBe('/a folder/line\nbreak ')
  expect(calls).toEqual([['/usr/sbin/lsof', '-nP', '-a', '-p', '42', '-d', 'cwd', '-Fn0']])
  for (output of ['p42\0\nnrelative\0', 'p42\0\nn/truncated', '']) {
    // oxlint-disable-next-line no-await-in-loop -- one simulated process at a time
    expect(await shellDirectory(children, 42, 'darwin')).toBeNull()
  }
  await children.drain()
  expect(await shellDirectory(children, 42, 'darwin')).toBeNull()
  expect(children.size).toBe(0)
})
