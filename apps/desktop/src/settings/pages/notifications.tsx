/**
 * Notifications: which OS notifications this machine shows, and the interface sounds. One JSON
 * preference holds the switches (main keeps them per device); a test notification goes through
 * `notify.show`. The portal shows the common kinds and folds the rest under Advanced.
 */

import { IconBell } from '@tabler/icons-react'
import { useState } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { Button, Card, Disclosure, Section } from '../blocks'
import { Choice, Toggle } from '../controls'
import { usePrefFlag, usePrefText } from '../machine'
import { notificationField } from '../targets'
import { SettingRow } from '../row'
import { playSound, soundId, sounds, SOUND_KEY } from '../../notify/sounds'

import {
  ALERTS_KEY,
  LEGACY_ALERTS,
  MUTED_KEY,
  COMMON,
  MORE,
  readAlerts,
  type Alerts,
  type Kind,
} from '../../notify/preferences'

const useAlerts = (): [Alerts, (change: Alerts) => void] => {
  const { prefs, writePrefs, kv } = useServices()
  const raw = useStore(prefs, values => values[ALERTS_KEY])
  const alerts = readAlerts(raw, kv.get(LEGACY_ALERTS))
  return [alerts, change => void writePrefs({ [ALERTS_KEY]: JSON.stringify({ ...alerts, ...change }) })]
}

const AlertRows = ({ kinds }: { readonly kinds: readonly Kind[] }) => {
  const { t } = useServices()
  const [alerts, set] = useAlerts()
  const all = alerts.all ?? true
  const enable = t.t('settings.notifications.enableAll')
  return (
    <>
      {kinds === COMMON && (
        <SettingRow
          setting="notifications.enable-all"
          control={<Toggle checked={all} label={enable} onChange={on => set({ all: on })} />}
          description={t.t('settings.notifications.enableAllDesc')}
          label={enable}
        />
      )}
      {kinds.map(kind => {
        const label = t.t(`settings.notifications.kinds.${kind}.label`)
        return (
          <SettingRow
            setting={notificationField(kind)}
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
  const [raw, setSound] = usePrefText(SOUND_KEY, '1')
  const sound = soundId(raw)
  const title = t.t('features.settingsPages.notifications.completionSound')
  const mute = t.t('settings.notifications.muteSoundsTitle')
  return (
    <>
      <SettingRow
        setting="notifications.mute-sounds"
        control={<Toggle checked={muted} label={mute} onChange={setMuted} />}
        description={t.t('settings.notifications.muteSoundsDesc')}
        label={mute}
      />
      <SettingRow
        setting="notifications.completion-sound"
        control={
          <>
            <Choice onChange={setSound} options={sounds} value={String(sound)} />
            <Button disabled={sound === 0} onClick={() => void playSound(sound)}>
              {t.t('settings.notifications.completionSoundPreview')}
            </Button>
          </>
        }
        description={t.t('settings.notifications.completionSoundDesc')}
        label={title}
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

const TestNotification = () => {
  const { t, bridge, prefs } = useServices()
  const [sent, setSent] = useState<boolean | null>(null)
  const test = () =>
    void bridge
      .invoke('notify.show', {
        id: `test-${Date.now()}`,
        title: t.t('settings.notifications.testTitle'),
        body: t.t('settings.notifications.testBody'),
        silent: prefs.get()[MUTED_KEY] === 'true',
      })
      .then(setSent, () => setSent(false))
  return (
    <SettingRow
      label={t.t('settings.notifications.title')}
      description={t.t('settings.notifications.focusedHint')}
      status={
        sent === null ? null : (
          <span role="status">
            {t.t(sent ? 'settings.notifications.testSent' : 'settings.notifications.testUnsupported')}
          </span>
        )
      }
      control={
        <Button onClick={test}>
          <IconBell aria-hidden size={14} />
          {t.t('settings.notifications.test')}
        </Button>
      }
    />
  )
}

export const NotificationsPage = () => {
  const { t } = useServices()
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
          // main counts the extra alert kinds and the phone row, not the test button.
          count={MORE.length + 1}
          description={t.t('features.settingsPages.notifications.advancedDesc')}
          title={t.t('settings.sections.advanced')}
        >
          <AlertRows kinds={MORE} />
          <PhonePresenceRow />
          <TestNotification />
        </Disclosure>
      </Section>
    </div>
  )
}
