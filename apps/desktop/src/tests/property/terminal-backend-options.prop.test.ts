/** Settings' Execution backend options over generated probe answers and saved values (main's TerminalBackendField,
 *  host-gated-config-field.tsx, and its test): the backend in use is never dimmed, a saved value no probe or schema
 *  names is kept, every other unavailable backend is dimmed, and nothing is offered twice. */
import type { TerminalBackend } from '@hermes/wire'
import { expect, test } from 'bun:test'
import fc from 'fast-check'

import { backendOptions, blockedBackends } from '../../settings/pages/terminal-backend-row'

const SCHEMA = ['local', 'docker', 'ssh', 'modal', 'daytona', 'vercel_sandbox']
const backendName = fc.constantFrom(...SCHEMA, 'singularity', 'my-plugin-box', 'other_box')
const backendStatus = fc.constantFrom<TerminalBackend['status']>('ready', 'needs_setup', 'unavailable')
const probe = fc
  .record({ name: backendName, status: backendStatus, detail: fc.string() })
  .map(({ name, status, detail }): TerminalBackend => ({
    name,
    label: name.toUpperCase(),
    description: '',
    active: false,
    status,
    detail,
  }))
const probes = fc.uniqueArray(probe, { selector: row => row.name, maxLength: 8 })
const saved = fc.oneof(backendName, fc.constant(''))

test('the backend in use is never dimmed; every other unavailable one is', () => {
  fc.assert(
    fc.property(probes, saved, (rows, current) => {
      const blocked = blockedBackends(rows, current).map(row => row.name)
      expect(blocked).not.toContain(current)
      for (const row of rows)
        expect(blocked.includes(row.name)).toBe(row.status === 'unavailable' && row.name !== current)
    }),
  )
})

test("main's schema list first, then probed plugin backends, then the saved value; none twice, none blank", () => {
  fc.assert(
    fc.property(probes, saved, (rows, current) => {
      const options = backendOptions(rows, current)
      expect(options.slice(0, SCHEMA.length)).toEqual(SCHEMA)
      expect(new Set(options).size).toBe(options.length)
      expect(options).not.toContain('')
      for (const row of rows) expect(options).toContain(row.name)
      if (current !== '') expect(options).toContain(current)
      // Nothing is offered that neither the schema, a probe nor the saved value names (singularity on a fresh home).
      for (const option of options)
        expect(SCHEMA.includes(option) || rows.some(row => row.name === option) || option === current).toBe(
          true,
        )
    }),
  )
})

test('docker unavailable in a container: dimmed while local is in use, choosable once it is the saved value', () => {
  const docker: TerminalBackend = {
    name: 'docker',
    label: 'Docker / Podman',
    description: '',
    active: false,
    status: 'unavailable',
    detail: 'Hermes runs inside a container with no Docker engine attached.',
  }
  expect(blockedBackends([docker], 'local').map(row => row.name)).toEqual(['docker'])
  expect(blockedBackends([docker], 'docker')).toEqual([])
})
