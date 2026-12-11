/**
 * Notifications: which OS notifications this machine shows, and the interface sounds. One JSON
 * preference holds the switches (main keeps them per device); a test notification goes through
 * `notify.show`. The portal shows the common kinds and folds the rest under Advanced.
 */

import { IconBell } from '@tabler/icons-react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { Button, Card, Disclosure, Section } from '../blocks'
import { Choice, Toggle } from '../controls'
import { usePrefFlag, usePrefText } from '../machine'
import { SettingRow } from '../row'
import type { PageViewProps } from './views'

const ALERTS_KEY = 'hermes.desktop.nativeNotifications.v1'
const MUTED_KEY = 'hermes.desktop.hapticsMuted'
const SOUND_KEY = 'hermes.desktop.completionSoundVariantId'

const COMMON = ['approval', 'input', 'turnDone', 'turnError'] as const
const MORE = ['backgroundDone', 'inbox', 'credits', 'plugin'] as const
type Kind = (typeof COMMON)[number] | (typeof MORE)[number]

/** Main's completion-sound presets, by its English names (not in the catalog). */
const SOUNDS = [
  ['two-note', 'Two-note comfort'],
  ['soft-chime', 'Soft chime'],
  ['bell', 'Bell'],
] as const

type Alerts = Readonly<Partial<Record<Kind | 'all', boolean>>>

const useAlerts = (): [Alerts, (change: Alerts) => void] => {
  const { prefs, writePrefs } = useServices()
  const raw = useStore(prefs, values => values[ALERTS_KEY])
  let alerts: Alerts = {}
  try {
    alerts = raw === undefined ? {} : (JSON.parse(raw) as Alerts)
  } catch {
    alerts = {}
  }
  return [alerts, change => void writePrefs({ [ALERTS_KEY]: JSON.stringify({ ...alerts, ...change }) })]
}

const AlertRows = ({ kinds }: { readonly kinds: readonly Kind[] }) => {
  const { t } = useServices()
  const [alerts, set] = useAlerts()
  const all = alerts.all ?? true
  const enable = t.t('settings.notifications.enableAll')
  return (
    <>
      <SettingRow
        control={<Toggle checked={all} label={enable} onChange={on => set({ all: on })} />}
        description={t.t('settings.notifications.enableAllDesc')}
        label={enable}
      />
      {kinds.map(kind => {
        const label = t.t(`settings.notifications.kinds.${kind}.label`)
        return (
          <SettingRow
            control={
              <Toggle
                checked={alerts[kind] ?? true}
                disabled={!all}
                label={label}
                onChange={on => set({ [kind]: on })}
              />
            }
            description={t.t(`settings.notifications.kinds.${kind}.description`)}
            key={kind}
            label={label}
          />
        )
      })}
    </>
  )
}

const SoundRows = () => {
  const { t } = useServices()
  const [muted, setMuted] = usePrefFlag(MUTED_KEY, false)
  const [sound, setSound] = usePrefText(SOUND_KEY, 'two-note')
  const mute = t.t('settings.notifications.muteSoundsTitle')
  return (
    <>
      <SettingRow
        control={<Toggle checked={muted} label={mute} onChange={setMuted} />}
        description={t.t('settings.notifications.muteSoundsDesc')}
        label={mute}
      />
      <SettingRow
        control={
          <>
            <Choice
              onChange={setSound}
              options={SOUNDS.map(([value, label]) => ({ value, label }))}
              value={sound}
            />
            <Button>{t.t('settings.notifications.completionSoundPreview')}</Button>
          </>
        }
        description={t.t('settings.notifications.completionSoundDesc')}
        label={t.t('features.settingsPages.notifications.completionSound')}
      />
    </>
  )
}

/** Phone presence needs a backend this app does not have; main says so on this row. */
const PhonePresenceRow = () => {
  const { t } = useServices()
  return (
    <SettingRow
      control={null}
      description={`${t.t('settings.notifications.phonePresence.description')} ${t.t('settings.notifications.phonePresence.unsupported')}`}
      label={t.t('settings.notifications.phonePresence.title')}
    />
  )
}

export const NotificationsPage = ({ shell, page }: PageViewProps) => {
  const { t, bridge } = useServices()
  if (shell === 'portal') {
    const saved = <span className="s-muted">{t.t('features.settingsPages.savedHere.device')}</span>
    return (
      <div className="s-stack">
        <Section aside={saved} title={t.t('settings.subpages.notificationAlerts')}>
          <Card>
            <AlertRows kinds={COMMON} />
          </Card>
        </Section>
        <Section title={t.t('settings.subpages.notificationSounds')}>
          <Card>
            <SoundRows />
          </Card>
          <Disclosure
            count={MORE.length + 1}
            description={t.t('features.settingsPages.notifications.advancedDesc')}
            title={t.t('settings.sections.advanced')}
          >
            <AlertRows kinds={MORE} />
            <PhonePresenceRow />
          </Disclosure>
        </Section>
      </div>
    )
  }
  if (page === 'sounds')
    return (
      <div className="sc-rows">
        <SoundRows />
      </div>
    )
  const test = () =>
    void bridge
      .invoke('notify.show', {
        id: `test-${Date.now()}`,
        title: t.t('settings.notifications.testTitle'),
        body: t.t('settings.notifications.testBody'),
      })
      .catch(() => undefined)
  return (
    <div>
      <p className="s-note s-lead">{t.t('settings.notifications.intro')}</p>
      <div className="sc-rows" data-flush>
        <AlertRows kinds={[...COMMON, ...MORE]} />
        <PhonePresenceRow />
      </div>
      <div className="s-toolbar s-toolbar-start s-after-rows">
        <button className="s-button" onClick={test} type="button">
          <IconBell size={14} />
          {t.t('settings.notifications.test')}
        </button>
      </div>
      <p className="s-note">{t.t('settings.notifications.focusedHint')}</p>
    </div>
  )
}
