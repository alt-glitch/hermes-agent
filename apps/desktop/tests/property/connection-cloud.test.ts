import { expect, test } from 'bun:test'
import { CloudStopped, confirmMachine, parseListing, requireRunning } from '../../main/connections/cloud.ts'
import { disconnect, syncCloud } from '../../main/connections/cloud-sync.ts'
import { LOCAL_ID, parseRegistry, saveEntry } from '../../main/connections/registry.ts'

const token =
  'head.' + Buffer.from(JSON.stringify({ sub: 'tester', org_id: 'team' })).toString('base64url') + '.sig'
const owl = {
  id: 'owl',
  name: 'Lab',
  status: 'RUNNING',
  dashboardUrl: 'https://team.example/Owner/',
  isSleeping: true,
}
const directory = (agents: unknown[]) => parseListing({ agents, org: { name: 'Research' } }, token)

test('Cloud directory exposes public status, never arbitrary provider fields or a nonsecure address', () => {
  const list = directory([
    { ...owl, secrets: 'redact' },
    { id: 'plain', dashboardUrl: 'http://remote.invalid' },
    { id: 'loopback', dashboardUrl: 'http://127.0.0.1:62001' },
    { id: 'password', dashboardUrl: 'https://example:user@remote.invalid' },
  ])
  expect(list.accountId).toBe('tester:team')
  expect(list.machines.map(machine => machine.url)).toEqual([
    'https://team.example/Owner',
    null,
    'http://127.0.0.1:62001',
    null,
  ])
  expect(list.machines[0]?.sleeping).toBe(true)
  expect(JSON.stringify(list)).not.toContain('redact')
  expect(JSON.stringify(list)).not.toContain(token)
  expect(() => parseListing({ agents: null }, token)).toThrow()
  expect(() => directory([owl, { ...owl, id: 'another' }])).toThrow()
})

test('exchange accepts only the directory URL, id, and team together, including the exact prefix', () => {
  const list = directory([owl])
  expect(confirmMachine(list, owl.dashboardUrl, 'owl', 'tester:team').id).toBe('owl')
  expect(confirmMachine(list, owl.dashboardUrl, null).id).toBe('owl')
  expect(() => confirmMachine(list, 'https://team.example/owner', 'owl')).toThrow()
  expect(() => confirmMachine(list, owl.dashboardUrl, 'fox')).toThrow()
  expect(() => confirmMachine(list, owl.dashboardUrl, 'owl', 'tester:foreign')).toThrow()
})

test('Cloud refresh preserves user labels, follows a moved dashboard, and respects an explicit disconnect', () => {
  const registry = saveEntry(parseRegistry(null), {
    kind: 'remote',
    label: 'Lab',
    url: 'https://elsewhere.example',
    token: 'private',
  }).registry
  const list = directory([owl, { id: 'young', status: 'STARTING', dashboardUrl: 'https://new.example' }])
  const discovered = syncCloud(registry, list)
  expect(discovered.connections.map(c => c.label)).toEqual(['This device', 'Lab', 'Lab (Research)'])
  expect(syncCloud(discovered, list)).toBe(discovered)
  const renamed = saveEntry(discovered, {
    kind: 'cloud',
    id: 'lab-research',
    label: 'Night owl',
    headers: [{ name: 'X-Access', value: 'secret' }],
  }).registry
  const moved = directory([{ ...owl, dashboardUrl: 'https://else.example' }])
  const updated = syncCloud(renamed, moved)
  expect(updated.connections[2]).toMatchObject({
    id: 'lab-research',
    label: 'Night owl',
    url: 'https://else.example',
  })
  expect(updated.connections[2]?.rest['headers']).toBeUndefined()
  const removed = disconnect(updated, 'lab-research')
  expect(syncCloud(removed, moved).connections).toHaveLength(2)
  expect(removed.rest['disconnectedCloudMachines']).toEqual([{ accountId: 'tester:team', machineId: 'owl' }])
  expect(() => syncCloud(removed, directory([]), 'owl')).toThrow()
  const restored = syncCloud(removed, moved, 'owl')
  expect(restored.connections).toHaveLength(3)
  expect(restored.rest['disconnectedCloudMachines']).toBeUndefined()
  expect(restored.primary).toBe(LOCAL_ID)
})

test('a matching manual cloud entry is linked without taking over a separate gateway token', () => {
  const registry = saveEntry(parseRegistry(null), {
    kind: 'cloud',
    label: 'Visit',
    url: owl.dashboardUrl,
  }).registry
  const adopted = syncCloud(registry, directory([owl]))
  expect(adopted.connections[1]).toMatchObject({
    id: 'visit',
    label: 'Visit',
    rest: { cloudMachineId: 'owl' },
  })
  expect(syncCloud(adopted, directory([])).connections).toHaveLength(2)
  const manual = saveEntry(parseRegistry(null), {
    kind: 'remote',
    label: 'Visit',
    url: owl.dashboardUrl,
    token: 'private',
  }).registry
  expect(syncCloud(manual, directory([owl]))).toBe(manual)
})

test('a sleeping machine can wake but stopped and failed machines fail without a dial', () => {
  const machine = confirmMachine(directory([owl]), owl.dashboardUrl, 'owl')
  expect(() => requireRunning(machine)).not.toThrow()
  for (const status of ['FAILED', 'ERROR', 'STOPPING', 'STOPPED']) {
    expect(() => requireRunning({ ...machine, status })).toThrow(CloudStopped)
  }
})
