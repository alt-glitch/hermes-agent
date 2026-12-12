import { useServices } from '../app/services'
import { Choice } from '../settings/controls'
import { SettingRow } from '../settings/row'
import { useEmbedSettings } from './preferences'

export const EmbedSettings = () => {
  const { t } = useServices()
  const { mode, setMode, allowed, reset } = useEmbedSettings()
  const label = t.t('settings.appearance.embedsTitle')
  return (
    <SettingRow
      setting="appearance.embeds"
      label={label}
      description={t.t('settings.appearance.embedsDesc')}
      status={
        allowed.length > 0 ? (
          <button type="button" className="text-primary hover:underline" onClick={reset}>
            {t.t('settings.appearance.embedsReset', { count: allowed.length })}
          </button>
        ) : null
      }
      control={
        <Choice
          label={label}
          value={mode}
          onChange={setMode}
          width="min"
          options={[
            { value: 'ask', label: t.t('settings.appearance.embedsAsk') },
            { value: 'always', label: t.t('settings.appearance.embedsAlways') },
            { value: 'off', label: t.t('settings.appearance.embedsOff') },
          ]}
        />
      }
    />
  )
}
