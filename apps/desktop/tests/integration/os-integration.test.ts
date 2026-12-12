/**
 * The login shell's PATH, from real shells: a shell that answers gives its PATH, merged in front
 * of ours without duplicates; one that hangs costs at most 3 s and leaves no process behind.
 * Download names gain an extension from their type when they have none.
 */

import { afterAll, expect, test } from 'bun:test'
import { chmodSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { ChildRegistry, nodeSpawner } from '../../main/children.ts'
import { downloadName, loginShellPath, mergePath } from '../../main/os-integration.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
mkdirSync(TMP, { recursive: true })
const root = mkdtempSync(join(TMP, 'os-'))
afterAll(() => rmSync(root, { recursive: true, force: true }))

test('a login shell that answers gives its PATH', async () => {
  const children = new ChildRegistry(nodeSpawner)
  const path = await loginShellPath(children, '/bin/sh')
  expect(path).not.toBeNull()
  expect(path?.split(':').length).toBeGreaterThan(0)
  expect(children.size).toBe(0)
  expect(mergePath('/opt/a:/usr/bin', '/usr/bin:/home/u/.local/bin:', ':')).toBe(
    '/opt/a:/usr/bin:/home/u/.local/bin',
  )
})

test('a login shell that hangs costs 3 s at most and is stopped', async () => {
  const shell = join(root, 'slow-shell')
  writeFileSync(shell, '#!/bin/sh\nexec sleep 30\n')
  chmodSync(shell, 0o755)
  const children = new ChildRegistry(nodeSpawner)
  const started = performance.now()
  expect(await loginShellPath(children, shell)).toBeNull()
  expect(performance.now() - started).toBeLessThan(4000)
  // The killed shell leaves the registry when its exit is reaped, a moment after the answer.
  for (let i = 0; i < 100 && children.size > 0; i += 1) await Bun.sleep(10)
  expect(children.size).toBe(0)
}, 10_000)

test('download names gain an extension from their type', () => {
  expect(downloadName('chart', 'image/png')).toBe('chart.png')
  expect(downloadName('report.pdf', 'application/pdf')).toBe('report.pdf')
  expect(downloadName('', 'image/jpeg; q=1')).toBe('download.jpg')
  expect(downloadName('blob', 'application/x-unknown')).toBe('blob')
})
