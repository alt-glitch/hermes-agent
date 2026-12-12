import { expect, test } from 'bun:test'
import { Readable } from 'node:stream'
import { ChildRegistry } from '../../main/children.ts'
import { shellDirectory } from '../../main/workspace/terminal.ts'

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
