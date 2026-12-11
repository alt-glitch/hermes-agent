/**
 * Safety in the portal: the approval mode as three choices, redaction, a way to the saved logins,
 * and the usage-stats switch (`telemetry.shared_metrics.send`). The classic shell draws Safety
 * from config rows.
 */

import { IconCircleOff, IconShield, IconSquareCheck } from '@tabler/icons-react'

import { useServices } from '../../app/services'
import { Button, Card, Disclosure, Section } from '../blocks'
import { Toggle } from '../controls'
import { FieldRow, useConfigReady, useConfigValue, type FieldDef } from '../fields'
import { SettingRow } from '../row'
import { AppliesTo } from '../scope'
import { settingsRoute } from '../tabs'

const METRICS_URL = 'https://hermes-agent.nousresearch.com/docs/developer-guide/relay-shared-metrics'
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

const MetricsRow = () => {
  const { t, bridge } = useServices()
  const { value, set } = useConfigValue('telemetry.shared_metrics.send')
  const label = t.t('sharedMetrics.sendLabel')
  return (
    <SettingRow
      control={<Toggle checked={value === true} label={label} onChange={set} />}
      description={
        <>
          {t.t('sharedMetrics.sendDesc')}{' '}
          <a
            className="s-link"
            href={METRICS_URL}
            onClick={event => {
              event.preventDefault()
              void bridge.invoke('shell.openExternal', { url: METRICS_URL }).catch(() => undefined)
            }}
          >
            {t.t('sharedMetrics.whatIsCollected')}
          </a>
        </>
      }
      label={label}
    />
  )
}

export const SafetyPage = () => {
  const { t, navigate } = useServices()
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
                    onClick={() => navigate(settingsRoute('vault'))}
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
