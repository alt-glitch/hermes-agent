/** Fold the portal's verified machine list into the shared registry under its normal lock.
 * A refresh must not wake a machine, change a user's label or undo an explicit disconnect. */
import { isObject } from '../shared-file.ts'
import type { Listing } from './cloud.ts'
import {
  findEntry,
  labelKey,
  normalizeUrl,
  Refusal,
  removeEntry,
  saveEntry,
  uniqueLabel,
  type Entry,
  type Registry,
} from './registry.ts'

const disconnected = (registry: Registry): readonly unknown[] => {
  const entries = registry.rest['disconnectedCloudMachines']
  return Array.isArray(entries) ? entries : []
}

const same = (row: unknown, account: string, machine: string): boolean =>
  isObject(row) && row['accountId'] === account && row['machineId'] === machine

const withDisconnected = (registry: Registry, rows: readonly unknown[]): Registry => {
  const { disconnectedCloudMachines: _prior, ...rest } = registry.rest
  return { ...registry, rest: rows.length ? { ...rest, disconnectedCloudMachines: rows } : rest }
}

export function disconnect(registry: Registry, id: string): Registry {
  const entry = findEntry(registry, id)
  const next = removeEntry(registry, id)
  const accountId = entry?.rest['cloudAccountId']
  const machineId = entry?.rest['cloudMachineId']
  if (typeof accountId !== 'string' || typeof machineId !== 'string') return next
  const rows = disconnected(next)
  return rows.some(item => same(item, accountId, machineId))
    ? next
    : withDisconnected(next, [...rows, { accountId, machineId }])
}

export const atMachine = (entry: Entry, account: string, machine: string) =>
  entry.rest['cloudAccountId'] === account && entry.rest['cloudMachineId'] === machine

function atAddress(entry: Entry, url: string): boolean {
  if (entry.kind !== 'cloud' && entry.kind !== 'remote') return false
  try {
    return normalizeUrl(entry.url) === url
  } catch {
    return false
  }
}

export function syncCloud(before: Registry, list: Listing, reconnect?: string): Registry {
  let registry = before
  const account = list.accountId
  if (reconnect) {
    const rows = disconnected(registry).filter(row => !same(row, account, reconnect))
    registry = withDisconnected(registry, rows)
  }
  const machines = new Set(list.machines.map(machine => machine.id))
  for (const row of before.connections) {
    if (
      row.kind === 'cloud' &&
      row.rest['autoDiscovered'] === true &&
      row.rest['cloudAccountId'] === account &&
      !machines.has(String(row.rest['cloudMachineId'])) &&
      row.id !== before.primary &&
      row.id !== before.lastUsed
    )
      registry = removeEntry(registry, row.id)
  }
  for (const machine of list.machines) {
    const { url, id, name } = machine
    if (!url || machine.status === 'STARTING' || disconnected(registry).some(row => same(row, account, id)))
      continue
    const linked = registry.connections.find(entry => atMachine(entry, account, id))
    const existing = registry.connections.find(entry => atAddress(entry, url))
    if (existing) {
      // Do not take over another account or replace a hand-entered remote credential.
      if (
        linked ||
        existing.kind !== 'cloud' ||
        existing.rest['cloudMachineId'] ||
        existing.authMode !== 'oauth'
      )
        continue
    } else if (linked && (linked.kind !== 'cloud' || linked.rest['autoDiscovered'] !== true)) continue
    const prior = existing ?? linked
    const taken = registry.connections.map(row => row.label)
    const duplicate = taken.some(label => labelKey(label) === labelKey(name))
    const label =
      prior?.label ?? uniqueLabel(duplicate && list.team ? name + ' (' + list.team + ')' : name, taken)
    const saved = saveEntry(registry, { kind: 'cloud', label, url, ...(prior ? { id: prior.id } : {}) })
    const index = saved.registry.connections.findIndex(entry => entry.id === saved.id)
    const entry = saved.registry.connections[index]
    if (!entry) throw new Refusal('This machine could not be saved.')
    const rest = {
      ...entry.rest,
      cloudMachineId: id,
      cloudAccountId: account,
      ...(!existing ? { autoDiscovered: true } : {}),
    }
    registry = {
      ...saved.registry,
      connections: saved.registry.connections.with(index, { ...entry, rest }),
    }
  }
  if (reconnect && !registry.connections.some(row => atMachine(row, account, reconnect)))
    throw new Refusal('This machine is unavailable or the address is already saved for another connection.')
  return registry
}
