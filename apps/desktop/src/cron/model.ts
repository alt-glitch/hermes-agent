/**
 * A scheduled job as the pages read it: its title, its state, its schedule in words, and the
 * blueprints a new job can start from. Pure functions over `@hermes/wire`'s `CronJob`.
 */

import type { CronJob, CronOptions } from '@hermes/wire'

import type { MessageArgs } from '../i18n/format'
import type { MessageKey } from '../i18n/types'
/** What the page says a job is doing. */
export type JobState = 'scheduled' | 'paused' | 'running' | 'error'

export const jobState = (job: CronJob): JobState =>
  job.last_status === 'running'
    ? 'running'
    : !job.enabled
      ? 'paused'
      : job.last_status === 'error'
        ? 'error'
        : 'scheduled'

export const STATE_LABEL: Readonly<Record<JobState, MessageKey>> = {
  scheduled: 'cron.states.scheduled',
  paused: 'cron.states.paused',
  running: 'cron.states.running',
  error: 'cron.states.error',
}

export const STATE_TONE: Readonly<Record<JobState, 'good' | 'warn' | 'bad'>> = {
  scheduled: 'good',
  paused: 'warn',
  running: 'good',
  error: 'bad',
}

/** main's label for a job: its name, else the start of its prompt, else its id. */
export const jobTitle = (job: Pick<CronJob, 'name' | 'prompt' | 'id'>): string => {
  const name = job.name.trim()
  if (name !== '') return name
  const prompt = job.prompt.trim()
  if (prompt !== '') return prompt.length > 60 ? `${prompt.slice(0, 60)}…` : prompt
  return job.id
}

/** The frequency choices of main's editor; `custom` takes any schedule the backend understands. */
export const FREQUENCIES = [
  { value: 'daily', expr: '0 9 * * *' },
  { value: 'weekdays', expr: '0 9 * * 1-5' },
  { value: 'weekly', expr: '0 9 * * 1' },
  { value: 'monthly', expr: '0 9 1 * *' },
  { value: 'hourly', expr: '0 * * * *' },
  { value: 'every-15-minutes', expr: '*/15 * * * *' },
  { value: 'custom', expr: null },
] as const

export type Frequency = (typeof FREQUENCIES)[number]['value']

const isInteger = (value: string): boolean => /^\d+$/.test(value)

const cronParts = (expr: string): readonly [string, string, string, string, string] | null => {
  const parts = expr.trim().split(/\s+/)
  const [minute, hour, day, month, weekday] = parts
  if (parts.length !== 5 || minute === undefined || hour === undefined || day === undefined) return null
  if (month === undefined || weekday === undefined) return null
  return [minute, hour, day, month, weekday]
}

/** Which of main's frequency choices a schedule is (main's `scheduleOptionForExpr`). */
export const frequencyOf = (expr: string): Frequency => {
  const normalized = expr.trim().replaceAll(/\s+/g, ' ')
  const exact = FREQUENCIES.find(option => option.expr === normalized)
  if (exact !== undefined) return exact.value
  const parts = cronParts(normalized)
  if (parts === null) return 'custom'
  const [minute, hour, day, month, weekday] = parts
  const timed = isInteger(minute) && isInteger(hour)
  if (day === '*' && month === '*' && weekday === '*' && timed) return 'daily'
  if (day === '*' && month === '*' && weekday === '1-5' && timed) return 'weekdays'
  if (day === '*' && month === '*' && isInteger(weekday) && timed) return 'weekly'
  if (month === '*' && weekday === '*' && isInteger(day) && timed) return 'monthly'
  if (hour === '*' && day === '*' && month === '*' && weekday === '*' && isInteger(minute)) return 'hourly'
  return 'custom'
}

const DAYS: Readonly<Record<string, MessageKey>> = {
  '0': 'cron.days.0',
  '1': 'cron.days.1',
  '2': 'cron.days.2',
  '3': 'cron.days.3',
  '4': 'cron.days.4',
  '5': 'cron.days.5',
  '6': 'cron.days.6',
  '7': 'cron.days.7',
}

type Words = { t(key: MessageKey, args?: MessageArgs): string }

const dayName = (value: string, t: Words): string => {
  const key = DAYS[value]
  return key === undefined ? t.t('cron.dayFallback', { value }) : t.t(key)
}

/** A clock time as the user's locale writes it. */
const clock = (minute: string, hour: string): string =>
  isInteger(minute) && isInteger(hour)
    ? new Date(2000, 0, 1, Number(hour), Number(minute)).toLocaleTimeString(undefined, {
        hour: 'numeric',
        minute: '2-digit',
      })
    : `${hour}:${minute}`

/** The schedule in words, as main's editor summarises it under the frequency. */
export const scheduleSummary = (expr: string, t: Words): string => {
  const frequency = frequencyOf(expr)
  const parts = cronParts(expr)
  const hint = (): string => t.t(`cron.scheduleHints.${frequency}`)
  if (parts === null) return hint()
  const [minute, hour, day, , weekday] = parts
  switch (frequency) {
    case 'daily':
      return t.t('cron.everyDayAt', { time: clock(minute, hour) })
    case 'weekdays':
      return t.t('cron.weekdaysAt', { time: clock(minute, hour) })
    case 'weekly':
      return t.t('cron.everyDayOfWeekAt', {
        day: dayName(weekday, t),
        time: clock(minute, hour),
      })
    case 'monthly':
      return t.t('cron.monthlyOnDayAt', { dayOfMonth: day, time: clock(minute, hour) })
    case 'hourly':
      return minute === '0'
        ? t.t('cron.topOfHour')
        : t.t('cron.everyHourAt', { minute: minute.padStart(2, '0') })
    case 'every-15-minutes':
    case 'custom':
      return hint()
    default: {
      const unreachable: never = frequency
      return unreachable
    }
  }
}

export const routineSchedule = (job: CronJob, t: Words): string =>
  frequencyOf(job.schedule) === 'custom' ? job.schedule : scheduleSummary(job.schedule, t)

/** A time the backend gave in Unix seconds, in the user's locale; main's dash when there is none. */
export const formatRunTime = (seconds: number | null): string =>
  seconds === null ? '—' : new Date(seconds * 1000).toLocaleString()

export const ROUTINE_GROUPS = ['attention', 'scheduled', 'paused', 'finished'] as const
type Group = (typeof ROUTINE_GROUPS)[number]
type Routine = {
  readonly job: CronJob
  readonly status: JobState | 'finished' | 'delivery' | 'overdue'
}

export const runIssue = (job: CronJob, saved?: CronOptions) => {
  if (saved?.cancelled || job.last_status === 'running') return null
  if (saved?.last_error) return 'error'
  if (saved?.delivery_error) return 'delivery'
  return job.last_status === 'error' ? 'error' : null
}

export const routineGroups = (
  jobs: readonly CronJob[],
  options: readonly CronOptions[],
  search: string,
  now = Date.now(),
  agent = '',
  schedule: (job: CronJob) => string = job => job.schedule,
): Record<Group, Routine[]> => {
  const extras = new Map(options.map(row => [row.id, row]))
  const groups: Record<Group, Routine[]> = { attention: [], scheduled: [], paused: [], finished: [] }
  const needle = search.trim().toLocaleLowerCase()
  const words = needle.split(/\s+/)
  for (const job of jobs) {
    if (needle && !job.schedule.toLocaleLowerCase().includes(needle)) {
      const text = [jobTitle(job), job.prompt, agent, schedule(job), job.deliver]
        .join(' ')
        .toLocaleLowerCase()
      // Match a numeric word exactly so "0" in a name does not also match every clock ending in :00.
      if (
        !words.every(word => (/^\d+$/.test(word) ? text.match(/\d+/g)?.includes(word) : text.includes(word)))
      )
        continue
    }
    const saved = extras.get(job.id)
    const live = job.last_status === 'running'
    const overdue = job.enabled && job.next_run_at !== null && now - job.next_run_at * 1000 > 15 * 60_000
    const status = live
      ? 'running'
      : (runIssue(job, saved) ?? (saved?.completed ? 'finished' : overdue ? 'overdue' : jobState(job)))
    const group =
      status === 'error' || status === 'delivery' || status === 'overdue'
        ? 'attention'
        : status === 'running'
          ? 'scheduled'
          : status
    groups[group].push({ job, status })
  }
  for (const group of ROUTINE_GROUPS)
    groups[group].sort((one, two) => jobTitle(one.job).localeCompare(jobTitle(two.job)))
  return groups
}
