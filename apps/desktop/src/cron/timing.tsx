/** Pick the clock and date independently of the frequency, retaining the user's
 * time while moving from a daily routine to a particular day of the week. */
import { useServices } from '../app/services'
import { FREQUENCIES, frequencyOf, scheduleSummary, type Frequency } from './model'

type Choice = Frequency | 'once'

export interface Timing {
  readonly frequency: Choice
  readonly time: string
  readonly date: string
  readonly weekday: string
  readonly monthDay: string
  readonly custom: string
  readonly original: string
}

const pad = (n: number) => String(n).padStart(2, '0')

export const timingFor = (original: string, now = new Date()): Timing => {
  const tomorrow = new Date(now)
  tomorrow.setDate(tomorrow.getDate() + 1)
  const date = [tomorrow.getFullYear(), pad(tomorrow.getMonth() + 1), pad(tomorrow.getDate())].join('-')
  const once = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})$/.exec(original)
  const frequency = !original ? 'daily' : once ? 'once' : frequencyOf(original)
  const [minute, hour, day, , weekday] = original.trim().split(/\s+/)
  const timed = ['daily', 'weekdays', 'weekly', 'monthly'].includes(frequency) && original !== ''
  const time = timed ? pad(Number(hour)) + ':' + pad(Number(minute)) : '09:00'
  return {
    frequency,
    time: once?.[2] ?? time,
    date: once?.[1] ?? date,
    weekday: frequency === 'weekly' ? String(Number(weekday) % 7) : '1',
    monthDay: frequency === 'monthly' ? (day ?? '1') : '1',
    custom: frequency === 'custom' ? original : '',
    original,
  }
}

export const expression = (pick: Timing): string => {
  if (pick.original) return pick.original
  switch (pick.frequency) {
    case 'custom':
      return pick.custom.trim()
    case 'hourly':
      return '0 * * * *'
    case 'every-15-minutes':
      return '*/15 * * * *'
    case 'once':
      return pick.date && pick.time ? pick.date + 'T' + pick.time : ''
    default: {
      if (!pick.time) return ''
      const [hour, minute] = pick.time.split(':').map(Number)
      const day = pick.frequency === 'monthly' ? pick.monthDay : '*'
      const weekday = pick.frequency === 'weekly' ? pick.weekday : pick.frequency === 'weekdays' ? '1-5' : '*'
      return [minute, hour, day, '*', weekday].join(' ')
    }
  }
}

export const TimingFields = ({
  value,
  disabled,
  change,
}: {
  readonly value: Timing
  readonly disabled: boolean
  readonly change: (value: Timing) => void
}) => {
  const { t } = useServices()
  const edit = (patch: Partial<Timing>) => change({ ...value, ...patch, original: '' })
  const frequency = value.frequency
  const when = expression(value)
  return (
    <div className="cron-field">
      <label className="cron-field">
        <span className="cron-field-label">{t.t('cron.frequencyLabel')}</span>
        <select
          className="app-dialog-input cron-frequency"
          disabled={disabled}
          value={frequency}
          onChange={event => {
            const picked = event.currentTarget.value
            if (picked === 'once') edit({ frequency: picked })
            else {
              const option = FREQUENCIES.find(row => row.value === picked)
              if (option) edit({ frequency: option.value })
            }
          }}
        >
          <option value="once">{t.t('features.routines.frequencies.once')}</option>
          {FREQUENCIES.map(option => (
            <option key={option.value} value={option.value}>
              {t.t(`cron.scheduleLabels.${option.value}`)}
            </option>
          ))}
        </select>
      </label>
      {frequency === 'once' && (
        <input
          className="app-dialog-input"
          required
          disabled={disabled}
          type="date"
          aria-label={t.t('features.routines.frequencies.once')}
          value={value.date}
          onChange={e => edit({ date: e.currentTarget.value })}
        />
      )}
      {frequency === 'weekly' && (
        <select
          className="app-dialog-input cron-weekday"
          disabled={disabled}
          aria-label={t.t('features.routines.onDay')}
          value={value.weekday}
          onChange={e => edit({ weekday: e.currentTarget.value })}
        >
          {(['1', '2', '3', '4', '5', '6', '0'] as const).map(day => (
            <option key={day} value={day}>
              {t.t(`cron.days.${day}`)}
            </option>
          ))}
        </select>
      )}
      {frequency === 'monthly' && (
        <select
          className="app-dialog-input"
          disabled={disabled}
          aria-label={t.t('features.routines.onDay')}
          value={value.monthDay}
          onChange={e => edit({ monthDay: e.currentTarget.value })}
        >
          {Array.from({ length: 31 }, (_, i) => (
            <option key={i} value={i + 1}>
              {i + 1}
            </option>
          ))}
        </select>
      )}
      {!['custom', 'hourly', 'every-15-minutes'].includes(frequency) && (
        <input
          type="time"
          required
          disabled={disabled}
          aria-label={t.t('features.routines.at')}
          className="app-dialog-input"
          value={value.time}
          onChange={e => edit({ time: e.currentTarget.value })}
        />
      )}
      {when && frequency !== 'once' && <span className="cron-field-hint">{scheduleSummary(when, t)}</span>}
    </div>
  )
}
