import { expect, test } from 'bun:test'
import { worktreeChecks } from '../../main/workspace/worktree-checks.ts'

test('only the addressed window can answer each concurrent worktree check', async () => {
  const requests: string[] = []
  const checks = worktreeChecks(
    () => [1, 2],
    (window, request) => {
      expect(window).toBe(2)
      requests.push(request)
    },
  )
  const first = checks.others(1)
  const next = checks.others(1)
  const [a, b] = requests
  if (!a || !b || a === b) throw new Error('Expected two distinct requests')
  checks.reply(1, a, [])
  checks.reply(2, b, [])
  expect(await next).toEqual([])
  checks.reply(2, b, [])
  const draft = { kind: 'edit', path: '/project/notes' } as const
  checks.reply(2, a, [draft])
  expect(await first).toEqual([draft])
})

test('window changes, remote ownership and missing replies never grant removal', async () => {
  let ids: number[] | null = [1, 2]
  let token = ''
  const checks = worktreeChecks(
    () => ids,
    (_window, request) => {
      token = request
    },
    20,
  )
  const replaced = checks.others(1)
  ids = [1, 3]
  checks.reply(2, token, [])
  await expect(replaced).rejects.toThrow('every chat window')
  const closed = checks.others(1)
  checks.forgetWindow(3)
  await expect(closed).rejects.toThrow('every chat window')
  const timeout = checks.others(1)
  const late = token
  await expect(timeout).rejects.toThrow('every chat window')
  const switched = checks.others(1)
  checks.reply(3, late, [])
  ids = null
  checks.reply(3, token, [])
  await expect(switched).rejects.toThrow('every chat window')
  await expect(checks.others(1)).rejects.toThrow('local')
  ids = [1]
  await expect(checks.others(2)).rejects.toThrow('local')
  expect(await checks.others(1)).toEqual([])
})
