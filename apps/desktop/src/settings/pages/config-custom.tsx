/**
 * Config-page rows that are not one config key: the memory explainer, the read-aloud switch
 * (a machine preference), the browser
 * profile switch (only on a machine with a Chromium default browser), and the desktop rows of
 * Advanced (main's own settings, Quick Entry, onboarding).
 */

import { useEffect } from 'react'
import { useStore } from '../../core/react'
import { useServices } from '../../app/services'
import { Toggle, TextBox } from '../controls'
import { useConfigValue } from '../fields'
import { AUTO_SPEAK } from '../../voice/options'
import { useDesktopSettings, usePrefFlag, useQuickEntry } from '../machine'
import { SettingRow } from '../row'
import type { KeepAwake } from '@hermes/desktop-ipc'

/** The agent being configured may differ from the Command Center's host profile. */
export const MemoryLayers = ({ summary = false }: { readonly summary?: boolean }) => {
  const { t, settings, backends } = useServices()
  const selected = useStore(settings.scope)
  const owner = summary ? backends.home() : selected
  useEffect(() => settings.open(owner), [settings, owner])
  const agent = useConfigValue('memory.memory_enabled', owner).value !== false
  const user = useConfigValue('memory.user_profile_enabled', owner).value !== false
  const external = useConfigValue('memory.provider', owner).value
  const provider = typeof external === 'string' ? external.trim() : ''
  const state =
    agent && user
      ? t.t(summary ? 'settings.memoryLayers.onByDefault' : 'settings.memoryLayers.on')
      : !agent && !user
        ? t.t('settings.memoryLayers.off')
        : t.t('settings.memoryLayers.onlyFile', { file: agent ? 'MEMORY.md' : 'USER.md' })
  return (
    <>
      <SettingRow
        control={<span className="s-value">{provider || t.t('settings.memoryLayers.noProvider')}</span>}
        description={
          provider
            ? t.t('settings.memoryLayers.providerUnknownDesc', { name: provider })
            : t.t('settings.memoryLayers.noProviderDesc')
        }
        label={t.t('settings.memoryLayers.activeProvider')}
      />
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

export const RerunOnboardingRow = () => {
  const { t } = useServices()
  return (
    <SettingRow
      control={
        <button className="s-button" type="button">
          {t.t('firstRun.rerun.action')}
        </button>
      }
      description={t.shell === 'portal' ? t.t('firstRun.guide.intro') : t.t('firstRun.rerun.description')}
      label={t.t('firstRun.rerun.title')}
    />
  )
}

/** Advanced › Desktop & startup, the rows that are this machine's. */
export const DesktopRows = () => {
  const { t } = useServices()
  return (
    <>
      {t.shell === 'classic' && <KeepAwakeRow />}
      {t.shell === 'classic' && <DisableF12Row />}
      <ExternalLinksRow />
      <QuickEntryRows />
      <RerunOnboardingRow />
    </>
  )
}

export { useConfigValue }
