/** The same date, state, owner and project divisions serve both history lists.
 * None of these regroup the live conversation or change its server. */
import type { Project } from '@hermes/wire'
import { useEffect, useMemo } from 'react'
import { useServices } from '../app/services'
import { owner, ownerKey } from '../core/ids'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { combine, derive, NONE } from '../core/store'
import type { Translator } from '../i18n/load'
import { shownStatus } from '../transcript/view'
import { projectAt } from '../workspace/state'
import { groupByRecency, weekStart, type Bucket } from './date-groups'
import { rowKey, type ProfileSession } from './every-profile'
import { useSessionOrder } from './order'
import { branchGroups, type BranchGroup } from './branches'
import type { SessionView } from './view'

const BUCKET_KEYS = {
  today: 'sidebar.dateDivider.today',
  yesterday: 'sidebar.dateDivider.yesterday',
  thisWeek: 'sidebar.dateDivider.thisWeek',
  lastWeek: 'sidebar.dateDivider.lastWeek',
  thisMonth: 'sidebar.dateDivider.thisMonth',
} as const

const bucketLabel = (t: Translator, bucket: Bucket): string => {
  if (bucket.kind === 'month') return new Intl.DateTimeFormat(t.locale, { month: 'long' }).format(bucket.at)
  if (bucket.kind === 'monthYear') {
    return new Intl.DateTimeFormat(t.locale, { month: 'long', year: 'numeric' }).format(bucket.at)
  }
  return t.t(BUCKET_KEYS[bucket.kind])
}

type Item = { readonly kind: 'row'; readonly item: ProfileSession }
type Divider = {
  readonly kind: 'divider'
  readonly key: string
  readonly label: string
  readonly profile?: string
  readonly directory?: string | null
}
type Entry = Item | Divider
type Projects = ReadonlyMap<string, readonly Project[]>

export const divisions = (
  input: readonly ProfileSession[],
  view: SessionView,
  t: Translator,
  connection: string,
  now: number,
  working: ReadonlySet<string>,
  projects: Projects,
  scoped: boolean,
): Entry[] => {
  const grouping = view.grouping
  const rows =
    view.ordering === 'status'
      ? input.toSorted(
          (a, b) => Number(working.has(rowKey(connection, b))) - Number(working.has(rowKey(connection, a))),
        )
      : input
  if (grouping === 'date' || (grouping === 'profile' && scoped)) {
    if (
      view.archived ||
      view.ordering === 'tokens' ||
      view.ordering === 'cost' ||
      view.ordering === 'status' ||
      grouping === 'profile'
    )
      return rows.map(item => ({ kind: 'row', item }))
    return groupByRecency(
      rows,
      row => (view.ordering === 'created' ? row.session.started_at : row.session.last_active_at) * 1000,
      now,
      weekStart(t.locale),
    ).map(entry =>
      entry.kind === 'row'
        ? entry
        : { kind: 'divider', label: bucketLabel(t, entry.bucket), key: entry.bucket.key },
    )
  }
  const groups = new Map<string, { divider: Divider; rows: Item[] }>()
  for (const item of rows) {
    const { profile, session } = item
    const key = ownerKey(owner(connection, profile))
    let divider: Divider
    if (grouping === 'status') {
      const active = working.has(rowKey(connection, item))
      divider = {
        kind: 'divider',
        key: active ? 'working' : 'done',
        label: t.t(active ? 'sidebar.statusDivider.working' : 'sidebar.statusDivider.done'),
      }
    } else if (grouping === 'project') {
      const available = projects.get(profile) ?? NONE
      const project =
        session.project !== null
          ? available.find(p => p.id === session.project)
          : session.cwd
            ? projectAt(available, session.cwd)
            : null
      const title = project?.name ?? t.t('sidebar.projects.home')
      divider = {
        kind: 'divider',
        key: key + '/' + (project?.id ?? ''),
        label: scoped ? title : profile + ' · ' + title,
        profile,
        directory: project?.primary_path ?? null,
      }
    } else {
      divider = { kind: 'divider', key, profile, label: profile }
    }
    const group = groups.get(divider.key) ?? { divider, rows: [] }
    group.rows.push({ kind: 'row', item })
    groups.set(divider.key, group)
  }
  const sections = [...groups.values()]
  if (grouping === 'status')
    sections.sort((a, b) => Number(b.divider.key === 'working') - Number(a.divider.key === 'working'))
  const result: Entry[] = []
  for (const section of sections) result.push(section.divider, ...section.rows)
  return result
}

export const useDivisions = (rows: readonly ProfileSession[], profiles: readonly string[], now: number) => {
  const { t, sessionView, backends, workspace, conversations } = useServices()
  const view = useStore(sessionView)
  const projectScope = view.grouping === 'project' ? profiles.join('\n') : ''
  const projects = useMemo(
    () =>
      createResource<Projects>(
        async names =>
          new Map(
            await Promise.all(
              names.split('\n').map(async profile => {
                const client = await backends.client(profile)
                const list = await client.call('projects.list')
                return [profile, list.projects.filter(p => !p.archived)] as const
              }),
            ),
          ),
      ),
    [backends],
  )
  const latest = useStore(workspace.projects.state, state => state.value)
  useEffect(() => {
    if (projectScope) void projects.load(projectScope)
  }, [projects, projectScope, latest])
  const available = useStore(projects.state, state => (state.scope === projectScope ? state.value : null))
  const states = useMemo(() => {
    const live =
      view.grouping !== 'status' && view.ordering !== 'status'
        ? []
        : rows.flatMap(item => {
            const active = conversations.peek(item.profile, item.session.id)
            return active
              ? [
                  derive(active.transcript, s =>
                    shownStatus(s).running || s.prompts.length ? rowKey(backends.connection, item) : '',
                  ),
                ]
              : []
          })
    return combine(live)
  }, [view.grouping, view.ordering, rows, conversations, backends])
  const active = useStore(states, list => list.filter(Boolean).join('\n'))
  // A user may file a branch in a different project or filter by live state. Group related
  // conversations only where it does not move a match out of the section it belongs to.
  const groups =
    view.grouping === 'status' ||
    view.ordering === 'status' ||
    view.grouping === 'project' ||
    view.status.length
      ? null
      : branchGroups(rows)
  const entries = divisions(
    groups ? [...groups.keys()] : rows,
    view,
    t,
    backends.connection,
    now,
    new Set(active.split('\n')),
    available ?? new Map(),
    profiles.length === 1,
  )
  const grouped = entries.map((entry): Divider | (BranchGroup & { kind: 'row' }) => {
    if (entry.kind === 'divider') return entry
    const group = groups?.get(entry.item)
    return { kind: 'row', item: group?.item ?? entry.item, branches: group?.branches ?? NONE }
  })
  return useSessionOrder(grouped, profiles[0])
}
