/**
 * Config-page rows that are not one config key: the memory explainer, the read-aloud switch
 * (a machine preference), the browser
 * profile switch (only on a machine with a Chromium default browser), and the desktop rows of
 * Advanced (main's own settings, Quick Entry, onboarding).
 */

import { SetupGuide } from '../../onboarding/guide'
import { useEffect, useState } from 'react'
import type { Json, Result } from '@hermes/wire'
import { useStore } from '../../core/react'
import { useServices } from '../../app/services'
import { Choice, Toggle, TextBox } from '../controls'
import { fieldLabel, useConfigValue } from '../fields'
import { AUTO_SPEAK } from '../../voice/options'
import { useDesktopSettings, usePrefFlag, useQuickEntry } from '../machine'
import { SettingRow } from '../row'
import type { KeepAwake } from '@hermes/desktop-ipc'

type MemoryStatus = Result<'memory.status'>
type ProviderStatus = MemoryStatus['providers'][number]['status']

/** main's STATUS_TONE: ready reads green; a provider that adds no recall reads amber or red. */
const TONE: Readonly<Record<ProviderStatus, 'good' | 'warn' | 'bad' | undefined>> = {
  ready: 'good',
  installed: undefined,
  disabled: 'warn',
  remote: undefined,
  unavailable: 'bad',
  not_in_version: 'warn',
}

/** The profile's `memory.status`, read again whenever its saved provider changes (main refetches GET
 *  /api/memory on every config save). `failed` until a read answers. */
const useMemoryStatus = (owner: string, saved: string) => {
  const { backends } = useServices()
  const [state, setState] = useState<{ readonly status: MemoryStatus | null; readonly failed: boolean }>({
    status: null,
    failed: false,
  })
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    backends
      .client(owner)
      .then(client => client.call('memory.status'))
      .then(
        status => active && setState({ status, failed: false }),
        () => active && setState(previous => ({ status: previous.status, failed: true })),
      )
    return () => {
      active = false
    }
  }, [backends, owner, saved, attempt])
  return { ...state, retry: () => setAttempt(previous => previous + 1) }
}

const savedProvider = (value: Json | undefined): string => (typeof value === 'string' ? value.trim() : '')

/** The agent being configured may differ from the Command Center's host profile. A saved provider this
 *  version cannot run (SPEC-v1: external memory providers are left out of v1.0 unless a plugin provides one)
 *  is named as such, with built-in memory in its place; its setting is never rewritten here. */
export const MemoryLayers = ({ summary = false }: { readonly summary?: boolean }) => {
  const { t, settings, backends } = useServices()
  const selected = useStore(settings.scope)
  const owner = summary ? backends.home() : selected
  useEffect(() => settings.open(owner), [settings, owner])
  const agent = useConfigValue('memory.memory_enabled', owner).value !== false
  const user = useConfigValue('memory.user_profile_enabled', owner).value !== false
  const saved = savedProvider(useConfigValue('memory.provider', owner).value)
  const { status, failed, retry } = useMemoryStatus(owner, saved)
  const active = status === null ? null : status.active
  const row = active ? status?.providers.find(provider => provider.name === active) : undefined
  const state =
    agent && user
      ? t.t(summary ? 'settings.memoryLayers.onByDefault' : 'settings.memoryLayers.on')
      : !agent && !user
        ? t.t('settings.memoryLayers.off')
        : t.t('settings.memoryLayers.onlyFile', { file: agent ? 'MEMORY.md' : 'USER.md' })
  const description = !active
    ? t.t('settings.memoryLayers.noProviderDesc')
    : row === undefined
      ? t.t('settings.memoryLayers.providerUnknownDesc', { name: active })
      : row.status === 'ready'
        ? t.t('settings.memoryLayers.providerDesc', { name: active })
        : row.status === 'not_in_version'
          ? t.t('settings.memoryLayers.notInVersionDesc', { name: active })
          : t.t('settings.memoryLayers.providerNotReadyDesc', { name: active })
  return (
    <>
      {status === null ? null : (
        <SettingRow
          control={
            active ? (
              <span className="s-memory-provider">
                <span className="s-value">{active}</span>
                {row === undefined ? null : (
                  <span className="s-pill" data-tone={TONE[row.status]}>
                    {t.t(`settings.memoryLayers.status.${row.status}`)}
                  </span>
                )}
              </span>
            ) : (
              <span className="s-value">{t.t('settings.memoryLayers.noProvider')}</span>
            )
          }
          description={description}
          label={t.t('settings.memoryLayers.activeProvider')}
        />
      )}
      {failed ? (
        <SettingRow
          control={
            <button className="s-button" onClick={retry} type="button">
              {t.t('settings.memoryLayers.retry')}
            </button>
          }
          description={t.t('settings.memoryLayers.statusUnavailableDesc')}
          label={t.t('settings.memoryLayers.statusUnavailable')}
        />
      ) : null}
      <SettingRow
        control={
          <span className="s-pill" data-tone={agent || user ? 'good' : undefined}>
            {state}
          </span>
        }
        description={t.t('settings.memoryLayers.builtinDesc')}
        label={t.t('settings.memoryLayers.builtinLayer')}
      />
    </>
  )
}

/** `memory.provider` as main draws it: a select of "Built-in only" and the providers this build can run
 *  (main serves them as the schema's options, #49513), plus the saved one when it cannot run it, so a
 *  left-out provider is shown, never silently blanked. */
export const MemoryProviderRow = () => {
  const { t, settings } = useServices()
  const owner = useStore(settings.scope)
  const { value, set } = useConfigValue('memory.provider', owner)
  const saved = savedProvider(value)
  const { status } = useMemoryStatus(owner, saved)
  const names = status?.providers.map(provider => provider.name) ?? []
  const options = [
    { value: '', label: t.t('settings.config.builtinOnly') },
    ...[...new Set(saved && !isCoreProvider(saved) ? [...names, saved] : names)].map(name => ({
      value: name,
      label: name,
    })),
  ]
  const label = fieldLabel(t, { key: 'memory.provider' })
  return (
    <SettingRow
      control={<Choice onChange={set} options={options} value={isCoreProvider(saved) ? '' : saved} />}
      description="Memory provider plugin"
      kind="select"
      label={label}
    />
  )
}

/** main's CORE_MEMORY_PROVIDER_SENTINELS: names that mean no external provider. */
const isCoreProvider = (name: string): boolean =>
  ['', 'default', 'builtin', 'built-in', 'none'].includes(name.trim().toLowerCase())

export const ReadAloudRow = () => {
  const { t } = useServices()
  const label = t.t('settings.config.desktopReadAloudTitle')
  const [on, set] = usePrefFlag(AUTO_SPEAK, false)
  return (
    <SettingRow
      control={<Toggle checked={on} label={label} onChange={set} />}
      description={t.t('settings.config.desktopReadAloudDesc')}
      label={label}
    />
  )
}

export const VoiceShortcutHint = () => {
  const { t } = useServices()
  return (
    <SettingRow
      control={null}
      description={t.t('settings.config.voiceShortcutHintDesc')}
      label={t.t('settings.config.voiceShortcutHintTitle')}
    />
  )
}

/** Main offers the real profile only when the backend found a Chromium default browser. */
export const BrowserProfileRow = () => {
  const { t } = useServices()
  const label = t.t('settings.fieldLabels.browser.useRealProfile')
  return (
    <SettingRow
      control={<Toggle checked={false} disabled label={label} onChange={() => undefined} />}
      description={t.t('settings.toolsets.browserRealProfile.unavailable')}
      kind="switch"
      label={label}
    />
  )
}

const EXTERNAL_LINKS = 'hermes.desktop.alwaysExternalLinks.v1'

export const KeepAwakeRow = () => {
  const { t } = useServices()
  const [desktop, set] = useDesktopSettings()
  const current = desktop?.keepAwake ?? 'while-working'
  const choices: readonly [KeepAwake, string][] = [
    ['off', t.t('settings.config.keepAwakeOff')],
    ['while-working', t.t('settings.config.keepAwakeWhileWorking')],
    ['always', t.t('settings.config.keepAwakeAlways')],
  ]
  return (
    <SettingRow
      setting="advanced.keep-awake"
      control={
        <div className="s-segments">
          {choices.map(([id, name]) => (
            <button
              aria-pressed={current === id}
              className="s-segment"
              key={id}
              onClick={() => set({ keepAwake: id })}
              type="button"
            >
              {name}
            </button>
          ))}
        </div>
      }
      description={t.t('settings.config.keepAwakeDesc')}
      label={t.t('settings.config.keepAwakeTitle')}
    />
  )
}

export const DisableF12Row = () => {
  const { t } = useServices()
  const [desktop, set] = useDesktopSettings()
  const label = t.t('settings.config.disableF12Title')
  return (
    <SettingRow
      setting="advanced.disable-f12"
      control={
        <Toggle
          checked={desktop?.disableF12 ?? false}
          label={label}
          onChange={next => set({ disableF12: next })}
        />
      }
      description={t.t('settings.config.disableF12Desc')}
      label={label}
    />
  )
}

export const ExternalLinksRow = () => {
  const { t } = useServices()
  const label = t.t('settings.config.alwaysExternalLinksTitle')
  const [on, set] = usePrefFlag(EXTERNAL_LINKS, false)
  return (
    <SettingRow
      setting="advanced.external-links"
      control={<Toggle checked={on} label={label} onChange={set} />}
      description={t.t('settings.config.alwaysExternalLinksDesc')}
      label={label}
    />
  )
}

export const QuickEntryRows = () => {
  const { t } = useServices()
  const [state, set] = useQuickEntry()
  const enabledLabel = t.t('settings.quickEntry.enabledTitle')
  const shortcutLabel = t.t('settings.quickEntry.shortcutTitle')
  const status = state?.registered === true ? t.t('settings.quickEntry.active') : null
  return (
    <>
      <SettingRow
        setting="advanced.quick-entry"
        control={
          <Toggle
            checked={state?.enabled ?? true}
            label={enabledLabel}
            onChange={next => set({ enabled: next })}
          />
        }
        description={t.t('settings.quickEntry.enabledDesc')}
        label={enabledLabel}
      />
      <SettingRow
        setting="advanced.quick-entry-shortcut"
        control={
          <TextBox
            label={shortcutLabel}
            onCommit={next => set({ shortcut: next })}
            placeholder="CommandOrControl+Shift+Space"
            value={state?.shortcut ?? ''}
          />
        }
        description={t.t('settings.quickEntry.shortcutDesc')}
        label={shortcutLabel}
        status={status}
      />
    </>
  )
}

/** Advanced › Desktop & startup. */
export const DesktopRows = () => (
  <>
    <KeepAwakeRow />
    <DisableF12Row />
    <ExternalLinksRow />
    <QuickEntryRows />
    <SetupGuide />
  </>
)
