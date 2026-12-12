import { isJsonObject, parseJson, type KanbanBoard, type KanbanTask } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { usePageRead } from '../overlay/read'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '../ui/dropdown-menu'
import { Codicon } from '../ui/icon'

const INTRO = 'hermes.plugin.kanban.introDismissed'
const GROUP = 'hermes.plugin.kanban.lanesByProfile'
const COLLAPSED = 'hermes.plugin.kanban.collapsedLanes'

export const Intro = () => {
  const { t, kv } = useServices()
  const [hidden, setHidden] = useState(() => kv.get(INTRO) === 'true')
  if (hidden) return null
  return (
    <div className="kanban-intro" data-selectable-text="true">
      <p>{t.t('plugins.kanban.introBody')}</p>
      <button
        type="button"
        onClick={() => {
          kv.set(INTRO, 'true')
          setHidden(true)
        }}
      >
        {t.t('plugins.kanban.introGotIt')}
      </button>
    </div>
  )
}

export const useColumns = (board: KanbanBoard | null, shown: readonly KanbanTask[]) => {
  const { kv } = useServices()
  const [byProfile, setByProfile] = useState(() => kv.get(GROUP) === 'true')
  const [overrides, setOverrides] = useState<Record<string, boolean>>(() => {
    const value = parseJson(kv.get(COLLAPSED) ?? '')
    const flags: Record<string, boolean> = {}
    if (isJsonObject(value)) {
      for (const [name, folded] of Object.entries(value)) {
        if (typeof folded === 'boolean') flags[name] = folded
      }
    }
    return flags
  })
  const occupied = new Set(shown.map(task => task.status))
  const phase = board?.columns.map(column => `${column}:${occupied.has(column) ? '1' : '0'}`).join('|')
  const [previous, setPrevious] = useState<string>()
  // An empty column someone expanded should fold automatically once work arrives and leaves again.
  useEffect(() => {
    if (phase === undefined || phase === previous) return
    setPrevious(phase)
    if (previous === undefined) return
    const changed = previous.split('|').filter(entry => !phase.split('|').includes(entry))
    if (!changed.length) return
    const reset = new Set(changed.map(entry => entry.split(':')[0]))
    const next = Object.fromEntries(Object.entries(overrides).filter(([name]) => !reset.has(name)))
    setOverrides(next)
    kv.set(COLLAPSED, JSON.stringify(next))
  }, [phase, previous, overrides, kv])
  const folded = (name: string) => overrides[name] ?? (!!board?.tasks.length && !occupied.has(name))
  const toggle = (name: string) => {
    const next = { ...overrides, [name]: !folded(name) }
    setOverrides(next)
    kv.set(COLLAPSED, JSON.stringify(next))
  }
  const toggleProfiles = () => {
    kv.set(GROUP, JSON.stringify(!byProfile))
    setByProfile(!byProfile)
  }
  return { folded, toggle, byProfile, toggleProfiles }
}

export const tenantOf = (task: KanbanTask) => task.tenant ?? ''

interface FiltersProps {
  readonly tasks: readonly KanbanTask[]
  readonly assignee: string
  readonly tenant: string
  readonly byProfile: boolean
  readonly setAssignee: (name: string) => void
  readonly setTenant: (name: string) => void
  readonly toggleProfiles: () => void
}

const check = (active: boolean) => (active ? <Codicon name="check" /> : null)

export const Filters = ({
  tasks,
  assignee,
  tenant,
  byProfile,
  setAssignee,
  setTenant,
  toggleProfiles,
}: FiltersProps) => {
  const { t } = useServices()
  const profiles = new Set([assignee, ...tasks.map(task => task.assignee ?? '')])
  const tenants = new Set([tenant, ...tasks.map(tenantOf)])
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          className="kanban-icon-button"
          type="button"
          data-active={!!assignee || !!tenant || byProfile}
          aria-label={t.t('plugins.kanban.filters')}
          title={t.t('plugins.kanban.filters')}
        >
          <Codicon name="filter" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start">
        <DropdownMenuItem onSelect={() => setAssignee('')}>
          {t.t('plugins.kanban.allProfiles')}
          {check(!assignee)}
        </DropdownMenuItem>
        {[...profiles]
          .filter(Boolean)
          .toSorted()
          .map(profile => (
            <DropdownMenuItem key={profile} onSelect={() => setAssignee(profile)}>
              {profile}
              {check(assignee === profile)}
            </DropdownMenuItem>
          ))}
        {tenants.size > 1 && (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={() => setTenant('')}>
              {t.t('plugins.kanban.allTenants')}
              {check(!tenant)}
            </DropdownMenuItem>
            {[...tenants]
              .filter(Boolean)
              .toSorted()
              .map(name => (
                <DropdownMenuItem key={name} onSelect={() => setTenant(name)}>
                  {name}
                  {check(tenant === name)}
                </DropdownMenuItem>
              ))}
          </>
        )}
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={toggleProfiles}>
          {t.t('plugins.kanban.groupRunning')}
          {check(byProfile)}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

export const groupRunning = (cards: readonly KanbanTask[], enabled: boolean, unassigned: string) => {
  if (!enabled) return [{ name: null, cards }]
  const groups = new Map<string, KanbanTask[]>()
  for (const card of cards) {
    const key = card.assignee || unassigned
    const group = groups.get(key)
    if (group === undefined) groups.set(key, [card])
    else group.push(card)
  }
  return [...groups]
    .toSorted(([a], [b]) => a.localeCompare(b))
    .map(([name, groupCards]) => ({ name, cards: groupCards }))
}

export type BatchAction =
  | { kind: 'move'; status: string }
  | { kind: 'assign'; profile: string | null }
  | { kind: 'delete' }

interface BatchProps {
  readonly board: KanbanBoard
  readonly selected: readonly KanbanTask[]
  readonly targets: readonly string[]
  readonly label: (target: string) => string
  readonly disabled: boolean
  readonly clear: () => void
  readonly apply: (action: BatchAction) => void
}

export const BatchBar = ({ board, selected, targets, label, disabled, clear, apply }: BatchProps) => {
  const { t, backends } = useServices()
  const activeProfile = useChatProfile()
  const { state } = usePageRead(async () =>
    (await backends.client(activeProfile)).call('kanban.options', { board: board.board }),
  )
  useEffect(() => {
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !event.defaultPrevented && !disabled) clear()
    }
    document.addEventListener('keydown', escape)
    return () => document.removeEventListener('keydown', escape)
  }, [clear, disabled])
  return (
    <div
      className="kanban-batch"
      role="group"
      aria-label={t.t('plugins.kanban.nSelected', { n: selected.length })}
    >
      <span>{t.t('plugins.kanban.nSelected', { n: selected.length })}</span>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button disabled={disabled} type="button">
            {t.t('plugins.kanban.moveToShort')}
            <Codicon name="chevron-down" />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent>
          {targets.map(status => (
            <DropdownMenuItem key={status} onSelect={() => apply({ kind: 'move', status })}>
              {label(status)}
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button disabled={disabled || !state.value} type="button">
            {t.t('plugins.kanban.assign')}
            <Codicon name="chevron-down" />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent>
          {state.value?.profiles.map(profile => (
            <DropdownMenuItem key={profile} onSelect={() => apply({ kind: 'assign', profile })}>
              {profile}
            </DropdownMenuItem>
          ))}
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={() => apply({ kind: 'assign', profile: null })}>
            {t.t('plugins.kanban.unassignAction')}
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      {selected.every(task => task.status === 'archived') ? (
        <button type="button" disabled={disabled} onClick={() => apply({ kind: 'delete' })}>
          <Codicon name="trash" />
          {t.t('plugins.kanban.delete')}
        </button>
      ) : (
        <button type="button" disabled={disabled} onClick={() => apply({ kind: 'move', status: 'archived' })}>
          <Codicon name="archive" />
          {t.t('plugins.kanban.archive')}
        </button>
      )}
      <button
        disabled={disabled}
        type="button"
        aria-label={t.t('plugins.kanban.clearSelection')}
        onClick={clear}
      >
        <Codicon name="close" />
      </button>
    </div>
  )
}
