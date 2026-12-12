import { expect, test } from 'bun:test'
import { parseRoute } from '../../app/routes'

import { deepLinkAction } from '../../app/deep-links'

const link = (kind: string, params: Record<string, string>, name = 'install') =>
  deepLinkAction({ kind, name, params })

test('a catalog name owns the entire request, including malformed or missing entries', () => {
  const repo = 'owner/repo'
  for (const catalog of ['', '../elsewhere', 'owner/repo', 'one/two/three', 'x'.repeat(65)]) {
    expect(link('plugin', { catalog, repo })).toHaveProperty('error')
  }
  expect(link('plugin', { catalog: 'hermes-tern', repo, force: 'true', profile: 'someone' })).toEqual({
    tab: 'plugins',
    plugin: { catalog: 'hermes-tern' },
  })
  for (const source of [
    'file:///local',
    '/tmp/project',
    '~/project',
    'https://token@host/path',
    'http://host/path',
  ]) {
    expect(link('plugin', { repo: source })).toHaveProperty('error')
  }
  expect(link('plugin-agent', { enable: 'true' }, repo)).toEqual({
    tab: 'plugins',
    plugin: { repo: 'https://github.com/owner/repo', ref: '' },
  })
})

test('MCP URL and stdio payloads become exactly the visible fields, without a switch or target', () => {
  const payload = { command: 'node', args: ['weather.js', 'Göteborg ☀'], env: { ZONE: 'UTC' } }
  for (const format of ['base64url', 'base64'] as const) {
    const config = Buffer.from(JSON.stringify(payload)).toString(format)
    expect(link('mcp', { name: 'weather', config, enabled: 'true', profile: 'other' })).toEqual({
      tab: 'connectors',
      server: { name: 'weather', ...payload },
    })
  }
  const http = { url: 'https://example.invalid/mcp', headers: { Accept: 'text/plain' }, oauth: true }
  expect(link('mcp', { name: 'weather', config: btoa(JSON.stringify(http)) })).toEqual({
    tab: 'connectors',
    server: { name: 'weather', ...http },
  })
  for (const body of [
    { ...http, command: 'node' },
    { ...http, args: ['extra'] },
    { ...http, headers: { 'X-Header': 'one\ntwo' } },
    { url: 'file:///tmp' },
    { url: 'https://user:pass@example.invalid' },
    { url: 'javascript:x' },
    { ...payload, args: ['one\ntwo'] },
    { ...payload, env: { 'LABEL=other': 'value' } },
    { ...payload, cwd: '/tmp' },
    { ...payload, enabled: true },
    { ...payload, args: [''] },
    [],
    null,
  ]) {
    expect(
      link('mcp', { name: 'weather', config: Buffer.from(JSON.stringify(body)).toString('base64url') }),
    ).toHaveProperty('error')
  }
  for (const config of ['', '%', 'A'.repeat(8193), 'AA==']) {
    expect(link('mcp', { name: 'weather', config })).toHaveProperty('error')
  }
})

test('untrusted route and skill parameters cannot choose a profile, confirm an operation, or bypass a scan', () => {
  const external = { profile: 'other', connection: 'remote', force: 'true', status: 'connected' }
  expect(link('skill', { identifier: 'official/writing/trail', ...external })).toEqual({
    tab: 'skills',
    identifier: 'official/writing/trail',
  })
  for (const identifier of ['../x', '/tmp/skill', 'file:///tmp', ' bad ', 'a\nb']) {
    expect(link('skill', { identifier })).toHaveProperty('error')
  }
  expect(link('open', { ...external, tab: 'about' }, 'settings')).toEqual({
    route: { kind: 'page', page: 'settings', query: { tab: 'about' } },
  })
  expect(link('open', external, 'sessions/chat123')).toEqual({
    route: parseRoute('/sessions/chat123'),
  })
  expect(link('connections', external, 'done')).toEqual({
    route: { kind: 'page', page: 'connections', query: {} },
  })
  for (const path of ['../settings', 'sessions/one?connection=two', '/other', 'https://host']) {
    expect(link('open', {}, path)).toBeNull()
  }
})
