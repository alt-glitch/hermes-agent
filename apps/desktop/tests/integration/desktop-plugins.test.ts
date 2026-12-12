/** Only the native confirmation and OS trash are substituted. All inspections
 * and changes happen on real files inside one disposable desktop home. */
import { afterAll, expect, test } from 'bun:test'
import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, renameSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { desktopPluginHandlers } from '../../main/desktop-plugins.ts'
import { scratch } from './fixtures/workspace.ts'

const base = scratch('desktop-plugins')
afterAll(() => rmSync(base, { recursive: true, force: true }))
const bytes = 'export default {id:"hike",register(){}}'
const request = { id: 'hike', digest: createHash('sha256').update(bytes).digest('hex') }

function fixture(name: string, linked = false) {
  const root = join(base, name, 'desktop-plugins')
  const path = join(root, request.id)
  const source = linked ? join(base, name, 'checkout') : path
  const removed = join(base, name, 'Trash')
  const sibling = join(root, 'other')
  mkdirSync(sibling, { recursive: true })
  mkdirSync(source, { recursive: true })
  if (linked) symlinkSync(source, path, 'dir')
  const file = join(source, 'plugin.js')
  writeFileSync(file, bytes)
  const forgotten: string[] = []
  const prompts: string[] = []
  const confirm = async (windowId: number, id: string, folder: string) => {
    prompts.push(folder)
    return windowId === 1 && id === request.id && folder === path
  }
  const trash = async (folder: string) => renameSync(folder, removed)
  const forget = async (id: string) => {
    forgotten.push(id)
  }
  const deps = { root, confirm, trash, forget }
  const handler = (override: Partial<typeof deps> = {}) =>
    desktopPluginHandlers({ ...deps, ...override })['desktopPlugins.remove']
  return { path, file, sibling, removed, handler, prompts, forgotten }
}

test('cancellation and trash failure keep the installed plugin and its approval', async () => {
  const f = fixture('cancel')
  expect(await f.handler()(request, { windowId: 2 })).toBe(false)
  expect(f.prompts).toEqual([f.path])
  const remove = f.handler({
    trash: async () => {
      throw new Error('trash unavailable')
    },
  })
  await expect(remove(request, { windowId: 1 })).rejects.toThrow('trash unavailable')
  expect(f.forgotten).toEqual([])
  expect(readFileSync(f.file, 'utf8')).toBe(bytes)
})

test('remove the standalone link only, including when its source checkout has other files', async () => {
  const f = fixture('link', true)
  expect(await f.handler()(request, { windowId: 1 })).toBe(true)
  expect(f.forgotten).toEqual(['hike'])
  expect(existsSync(f.path)).toBe(false)
  expect(existsSync(f.sibling)).toBe(true)
  expect(readFileSync(f.file, 'utf8')).toBe(bytes)
})

test('refuse traversal, stale modules and agent-owned copies before confirmation', async () => {
  const f = fixture('owner')
  const remove = f.handler()
  await expect(remove({ ...request, id: '../checkout' }, { windowId: 1 })).rejects.toThrow('Invalid')
  await expect(remove({ ...request, digest: '0'.repeat(64) }, { windowId: 1 })).rejects.toThrow('changed')
  writeFileSync(join(f.path, '.hermes-package.json'), '{}')
  await expect(remove(request, { windowId: 1 })).rejects.toThrow('agent package')
  expect(f.prompts).toEqual([])
  expect(readFileSync(f.file, 'utf8')).toBe(bytes)
})

for (const replacement of ['module', 'folder', 'owner']) {
  test('recheck ' + replacement + ' after confirmation and refuse concurrent removal', async () => {
    const f = fixture(replacement + '-swap')
    const entered = Promise.withResolvers<void>()
    const decision = Promise.withResolvers<boolean>()
    const remove = f.handler({
      confirm: async () => {
        entered.resolve()
        return decision.promise
      },
    })
    const waiting = remove(request, { windowId: 1 })
    await entered.promise
    await expect(remove(request, { windowId: 2 })).rejects.toThrow('already removing')
    if (replacement === 'module') writeFileSync(f.file, bytes + '// edited')
    else if (replacement === 'owner') writeFileSync(join(f.path, '.hermes-package.json'), '{}')
    else {
      renameSync(f.path, f.path + '-old')
      mkdirSync(f.path)
      writeFileSync(f.file, bytes)
    }
    decision.resolve(true)
    await expect(waiting).rejects.toThrow(replacement === 'owner' ? 'agent package' : 'changed')
    expect(existsSync(f.removed)).toBe(false)
    expect(existsSync(f.file)).toBe(true)
    expect(f.forgotten).toEqual([])
  })
}
