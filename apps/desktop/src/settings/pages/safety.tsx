/**
 * Safety in the portal: the approval mode as three choices, redaction, a way to the saved logins,
 * and the usage-stats switch (both shared-metrics opt-ins, `telemetry/settings-row.tsx`).
 */

import { IconCircleOff, IconShield, IconSquareCheck } from '@tabler/icons-react'

import { useServices } from '../../app/services'
import { Button, Card, Disclosure, Section } from '../blocks'
import { FieldRow, useConfigReady, useConfigValue, type FieldDef } from '../fields'
import { SettingRow } from '../row'
import { useOpenSettings, AppliesTo } from '../scope'
import { UsageStatsSetting } from '../../telemetry/settings-row'

const MODES = ['smart', 'manual', 'off'] as const
const MODE_ICONS = { smart: IconShield, manual: IconSquareCheck, off: IconCircleOff } as const

/** The rest of main's safety fields, behind Advanced. */
const ADVANCED: readonly FieldDef[] = [
  { kind: 'number', key: 'approvals.timeout' },
  { kind: 'switch', key: 'approvals.mcp_reload_confirm' },
  { kind: 'list', key: 'command_allowlist' },
  { kind: 'switch', key: 'security.allow_private_urls' },
  { kind: 'switch', key: 'checkpoints.enabled' },
]

const ApprovalModes = () => {
  const { t } = useServices()
  const { value, set } = useConfigValue('approvals.mode')
  const current = typeof value === 'string' ? value : 'smart'
  const name = t.t('shell.approvalMode.title')
  return (
    <fieldset className="s-modes">
      <legend className="s-sr">{name}</legend>
      {MODES.map(mode => {
        const label = t.t(`shell.approvalMode.${mode}`)
        const description = t.t(`shell.approvalMode.${mode}Description`)
        const ModeIcon = MODE_ICONS[mode]
        return (
          <label className="s-mode" key={mode}>
            <input
              aria-label={`${label} ${description}`}
              checked={current === mode}
              name="approvals.mode"
              onChange={() => set(mode)}
              type="radio"
            />
            <span aria-hidden className="s-mode-icon">
              <ModeIcon size={16} stroke={1.5} />
            </span>
            <span className="s-mode-name">{label}</span> <span className="s-mode-line">{description}</span>
          </label>
        )
      })}
    </fieldset>
  )
}

/** The usage-stats switch: both opt-ins through `shared_metrics.set` (`telemetry/settings-row.tsx`). */
export const MetricsRow = UsageStatsSetting

export const SafetyPage = () => {
  const { t } = useServices()
  const openSettings = useOpenSettings()
  const ready = useConfigReady()
  const vault = t.t('features.agentSettingsLayout.rows.vault.title')
  return (
    <>
      <AppliesTo />
      {ready && (
        <div className="s-stack">
          <Section title={t.t('shell.approvalMode.title')}>
            <ApprovalModes />
          </Section>
          <Section title={t.t('settings.subpages.safetyPrivacy')}>
            <Card>
              <FieldRow field={{ kind: 'switch', key: 'security.redact_secrets' }} />
              <SettingRow
                control={
                  <Button
                    label={`${t.t('features.settingsPages.gateway.manage')}: ${vault}`}
                    onClick={() => openSettings('vault')}
                  >
                    {t.t('features.settingsPages.gateway.manage')}
                  </Button>
                }
                description={t.t('features.agentSettingsLayout.rows.vault.description')}
                label={vault}
              />
            </Card>
          </Section>
          <Disclosure
            count={ADVANCED.length}
            description={t.t('features.agentSettingsLayout.summaries.safety')}
            title={t.t('settings.sections.advanced')}
          >
            {ADVANCED.map(field => (
              <FieldRow field={field} key={field.key} />
            ))}
          </Disclosure>
          <Card>
            <MetricsRow />
          </Card>
        </div>
      )}
    </>
  )
}
