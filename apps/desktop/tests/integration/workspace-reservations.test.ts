import { expect, test } from 'bun:test'
import { parse, resolve, sep } from 'node:path'
import { PathBusy, reservePaths } from '../../main/workspace/reservations.ts'

test('roots and folders with trailing separators protect their descendants', () => {
  const child = resolve('first', 'child.txt')
  for (const path of [resolve('first') + sep, parse(child).root]) {
    const release = reservePaths(path)
    try {
      expect(() => reservePaths(child)).toThrow(PathBusy)
    } finally {
      release()
    }
  }
})

test('a move reserves both paths while unrelated siblings remain writable', () => {
  const from = resolve('first')
  const to = resolve('other', 'final')
  const release = reservePaths(from, to)
  try {
    expect(() => reservePaths(from)).toThrow(PathBusy)
    expect(() => reservePaths(resolve('first', 'child.txt'))).toThrow(PathBusy)
    expect(() => reservePaths(resolve('other'))).toThrow(PathBusy)
    expect(() => reservePaths(resolve('other', 'final', 'draft.txt'))).toThrow(PathBusy)
    if (process.platform === 'win32' || process.platform === 'darwin')
      expect(() => reservePaths(to.toUpperCase())).toThrow(PathBusy)
    reservePaths(from + '-copy', resolve('other', 'nearby'))()
  } finally {
    release()
  }
  const next = reservePaths(to)
  try {
    release()
    expect(() => reservePaths(to)).toThrow(PathBusy)
  } finally {
    next()
  }
})
