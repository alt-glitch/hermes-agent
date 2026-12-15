/**
 * Settings > Advanced > "Execution backend" (`terminal.backend`), main's `TerminalBackendField`
 * (settings/host-gated-config-field.tsx, 447ca80288). It reads the same probes as the terminal toolset's picker
 * (`tools.terminal.backends`) for the profile being configured, so a backend that cannot run on that machine
 * (Docker inside a container with no engine) is dimmed and named with its reason. The backend already in use is
 * never dimmed, so a person on it can still read and change the row. The options are main's schema list plus the
 * installed plugins' backends, and the saved value when it is neither (never blanked); `singularity` is a catalogue
 * plugin in main (left core) and is offered here only when it is the saved value (the toolset picker does not list
 * it at all, and reads a saved singularity as local, as main's picker does). Until the probes
 * answer, or when the profile runs elsewhere and refuses them, the row is the plain list; another failure is reported.
 */
import { RpcError, type Json, type TerminalBackend, type TerminalBackends } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { catalogLabel } from '../../capabilities/market/entries'
import { useStore } from '../../core/react'
import { reportFailure } from '../../notify/toasts'
import { Choice } from '../controls'
import { fieldDescription, fieldLabel, useConfigValue } from '../fields'
import { SettingRow } from '../row'

/** main's CONFIG_SCHEMA `terminal.backend` options (hermes_cli/web_server_config.py), in its order. */
const SCHEMA_OPTIONS = ['local', 'docker', 'ssh', 'modal', 'daytona', 'vercel_sandbox'] as const

/** The backends to dim: the probe says they cannot run there, and none is the one in use. */
export const blockedBackends = (backends: readonly TerminalBackend[], current: string): TerminalBackend[] =>
  backends.filter(backend => backend.status === 'unavailable' && backend.name !== current)

/** The dropdown's options: main's schema list, then each probed backend it lacks (a plugin's), then the saved
 *  value when it is still missing. */
export const backendOptions = (backends: readonly TerminalBackend[], current: string): string[] => {
  const options: string[] = [...SCHEMA_OPTIONS]
  for (const name of [...backends.map(backend => backend.name), current])
    if (name !== '' && !options.includes(name)) options.push(name)
  return options
}

const asName = (value: Json | undefined): string =>
  typeof value === 'string' ? value.trim().toLowerCase() : ''

/** The profile's probes, read once per profile; null until they answer or when they are refused. */
const useProbes = (profile: string): TerminalBackends | null => {
  const { backends, t, toasts } = useServices()
  const [probes, setProbes] = useState<TerminalBackends | null>(null)
  useEffect(() => {
    let active = true
    setProbes(null)
    backends
      .client(profile)
      .then(client => client.call('tools.terminal.backends'))
      .then(
        answer => active && setProbes(answer),
        error => {
          // A profile run on another machine refuses (its probes are not this machine's), and a backend without
          // the method has none: the plain list stands, silently, as main's row does.
          if (
            !active ||
            (error instanceof RpcError && ['unsupported', 'method_not_found'].includes(error.kind))
          )
            return
          reportFailure(toasts, t.t('settings.toolsets.terminalBackend.failedLoad'))(error)
        },
      )
    return () => {
      active = false
    }
  }, [backends, profile, t, toasts])
  return probes
}

export const TerminalBackendRow = () => {
  const { t, settings } = useServices()
  const profile = useStore(settings.scope)
  const { value, set } = useConfigValue('terminal.backend', profile)
  const current = asName(value)
  const rows = useProbes(profile)?.backends ?? []
  const blocked = blockedBackends(rows, current)
  const labels = new Map(rows.map(backend => [backend.name, backend.label]))
  const field = { key: 'terminal.backend' }
  const label = fieldLabel(t, field)
  return (
    <SettingRow
      control={
        <Choice
          onChange={set}
          options={backendOptions(rows, current).map(name => ({
            value: name,
            label: labels.get(name) ?? catalogLabel(name),
            disabled: blocked.some(backend => backend.name === name),
          }))}
          value={current}
        />
      }
      description={fieldDescription(t, field)}
      kind="select"
      label={label}
      status={
        blocked.length === 0 ? null : (
          <span className="grid gap-0.5" data-slot="blocked-backends">
            {blocked.map(backend => (
              <span key={backend.name}>
                {backend.label}: {backend.detail}
              </span>
            ))}
          </span>
        )
      }
    />
  )
}
