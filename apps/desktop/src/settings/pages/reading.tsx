/** Text, display and window controls on the Appearance page. */
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import type { MessageKey } from '../../i18n/types'
import { toggleRail, useProfileRail } from '../../panes/visibility'
import { Button } from '../blocks'
import { Choice, TextBox, Toggle } from '../controls'
import { FieldRow, useConfigValue } from '../fields'
import { useDesktopSettings, usePrefFlag, usePrefText } from '../machine'
import { chatScale, DIRECTION_KEY, REASONING_KEY, SCALE_KEY, SCALES } from '../presentation'
import type { SettingId } from '../targets'
import { SettingRow } from '../row'
import { useScopedConfig } from '../scope'

const Percentages = ({
  current,
  choices,
  change,
}: {
  readonly current: number
  readonly choices: readonly number[]
  readonly change: (value: number) => void
}) => (
  <div className="s-segments">
    {choices.map(step => (
      <button
        aria-pressed={current === step}
        className="s-segment"
        key={step}
        onClick={() => change(step)}
        type="button"
      >
        {step}%
      </button>
    ))}
  </div>
)

export const ChatSize = () => {
  const { t } = useServices()
  const [scale, set] = usePrefText(SCALE_KEY, '110')
  return (
    <SettingRow
      setting="appearance.chat-text-scale"
      control={<Percentages current={chatScale(scale)} choices={SCALES} change={next => set(String(next))} />}
      description={t.t('features.appearanceOverview.sizeDescription')}
      label={t.t('features.appearanceOverview.size')}
    />
  )
}

const AppSize = () => {
  const { t } = useServices()
  const [settings, set] = useDesktopSettings()
  if (!settings) return null
  const percent = Math.round(100 * 1.2 ** settings.zoomLevel)
  return (
    <SettingRow
      setting="appearance.ui-scale"
      label={t.t('settings.appearance.uiScaleTitle')}
      description={t.t('settings.appearance.uiScaleDesc', { percent })}
      control={
        <Percentages
          current={percent}
          choices={[80, 90, 100, 110, 125, 150]}
          change={next => set({ zoomLevel: Math.log(next / 100) / Math.log(1.2) })}
        />
      }
    />
  )
}

const Font = ({ kind }: { readonly kind: 'chat' | 'terminal' }) => {
  const { t } = useServices()
  const profile = useScopedConfig()
  const field = useConfigValue(kind === 'chat' ? 'desktop.font_family' : 'terminal.font_family', profile)
  const family = typeof field.value === 'string' ? field.value : ''
  const label = t.t(`settings.appearance.${kind}FontTitle`)
  return (
    <SettingRow
      setting={`appearance.${kind}-font`}
      label={label}
      description={t.t(`settings.appearance.${kind}FontDesc`)}
      status={
        <span style={{ fontFamily: family || (kind === 'terminal' ? 'var(--font-mono)' : 'inherit') }}>
          {kind === 'terminal' ? '~/hermes ❯ echo 0123456789' : t.t('settings.appearance.chatFontSample')}
        </span>
      }
      control={
        <div className="s-font-controls">
          <TextBox
            label={label}
            value={family}
            onCommit={value => field.set(value.trim())}
            placeholder={t.t(`settings.appearance.${kind}FontPlaceholder`)}
          />
          <Button size="sm" disabled={!family} onClick={() => field.set('')}>
            {t.t(`settings.appearance.${kind}FontReset`)}
          </Button>
        </div>
      }
    />
  )
}

export const Typography = () => (
  <>
    <AppSize />
    <Font kind="chat" />
    <Font kind="terminal" />
  </>
)

const LayoutRow = ({
  setting,
  label,
  checked,
  change,
}: {
  readonly setting?: SettingId
  readonly label: MessageKey
  readonly checked: boolean
  readonly change: (value: boolean) => void
}) => {
  const { t } = useServices()
  const name = t.t(label)
  return (
    <SettingRow
      setting={setting}
      label={name}
      control={<Toggle label={name} checked={checked} onChange={change} />}
    />
  )
}

export const WindowLayout = () => {
  const services = useServices()
  const { layout } = services.workspace
  const visible = useProfileRail()
  const tabs = useStore(layout.tabs)
  const chats = useStore(layout.dockedChats)
  const flipped = useStore(layout.flipped)
  const status = useStore(layout.status)
  return (
    <>
      <LayoutRow
        label="keybinds.actions.view.toggleSidebar"
        checked={chats}
        change={layout.dockedChats.set}
      />
      <LayoutRow
        setting="appearance.tab-strip"
        label="keybinds.actions.view.toggleTabStrip"
        checked={tabs}
        change={layout.tabs.set}
      />
      <LayoutRow label="keybinds.actions.view.toggleStatusbar" checked={status} change={layout.status.set} />
      <LayoutRow
        label="keybinds.actions.view.toggleProfileRail"
        checked={visible}
        change={() => toggleRail(services)}
      />
      <LayoutRow label="keybinds.actions.view.flipPanes" checked={flipped} change={layout.flipped.set} />
    </>
  )
}

export const ChatDisplay = () => {
  const { t } = useServices()
  useScopedConfig()
  const [direction, set] = usePrefText(DIRECTION_KEY, 'auto')
  const [collapsed, setCollapsed] = usePrefFlag(REASONING_KEY, true)
  const label = t.t('settings.appearance.reasoningCollapsedTitle')
  const title = t.t('settings.appearance.textDirectionTitle')
  return (
    <>
      <FieldRow field={{ kind: 'switch', key: 'display.show_reasoning' }} />
      <SettingRow
        setting="appearance.reasoning-collapsed"
        label={label}
        description={t.t('settings.appearance.reasoningCollapsedDesc')}
        control={<Toggle checked={collapsed} label={label} onChange={setCollapsed} />}
      />
      <SettingRow
        setting="appearance.text-direction"
        label={title}
        description={t.t('settings.appearance.textDirectionDesc')}
        control={
          <Choice
            label={title}
            value={direction}
            onChange={set}
            options={(['auto', 'rtl', 'ltr'] as const).map(value => ({
              value,
              label: t.t(`settings.appearance.textDirection.${value}`),
            }))}
          />
        }
      />
    </>
  )
}
