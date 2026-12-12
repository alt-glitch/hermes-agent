import { expect, test } from 'bun:test'
import { createStore } from '../../core/store'
import { createRemoteTabs, gatewayPath } from '../../workspace/remote-tabs'
import { fileStrip } from '../../workspace/file-tabs'

test('remote file previews survive hiding within one chat, and expire on a profile disconnect or folder change', () => {
  const work = createStore(true)
  const home = createStore(true)
  const tabs = createRemoteTabs({ attached: profile => (profile === 'work' ? work : home) })
  const first = { profile: 'home', key: 'session' }
  const second = { profile: 'home', key: 'sibling' }
  const peer = { profile: 'work', key: 'session' }
  const root = '/project'
  const one = tabs(first, root)
  one.files.open(first, 'one.txt')
  one.files.open(first, 'two.txt')
  const here = () => fileStrip(tabs(first, root).files.state.get(), first)
  expect(here().active?.path).toBe('two.txt')
  expect(tabs(second, root).files.state.get().tabs).toHaveLength(0)
  const elsewhere = tabs(peer, root)
  expect(elsewhere.files.state.get().tabs).toHaveLength(0)
  elsewhere.files.open(peer, 'report.md')
  expect(one.current()).toBe(true)
  home.set(false)
  home.set(true)
  expect(one.current()).toBe(false)
  expect(elsewhere.current()).toBe(true)
  expect(here().tabs).toHaveLength(0)
  expect(tabs(peer, root)).toBe(elsewhere)
  expect(tabs(peer, '/unrelated').files.state.get().tabs).toHaveLength(0)
  expect(elsewhere.current()).toBe(false)
  expect(tabs(peer, root).files.state.get().tabs).toHaveLength(0)
})

test('Copy path uses the gateway folder and separator, preserving literal filenames', () => {
  expect(gatewayPath('/', 'Doc #1.md')).toBe('/Doc #1.md')
  expect(gatewayPath('/host/notes/', 'sub/Read?Me')).toBe('/host/notes/sub/Read?Me')
  expect(gatewayPath('C:\\Users\\Test\\', 'sub/report.md')).toBe('C:\\Users\\Test\\sub\\report.md')
  expect(gatewayPath('C:/', 'notes #2.txt')).toBe('C:\\notes #2.txt')
})
