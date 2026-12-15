/** The same concrete profile owns every scoped read, draft and write across settings pages. */
import { composing } from '../core/ime'
import type { Profile } from '@hermes/wire'
import { IconChevronDown, IconSearch } from '@tabler/icons-react'
import { Popover } from 'radix-ui'
import { useEffect, useId, useState, type KeyboardEvent } from 'react'

import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { NONE } from '../core/store'
import { useStore } from '../core/react'
import { profileLabel as displayName, DEFAULT_PROFILE } from '../profiles/label'
import { AgentOrb } from '../ui/agent-orb'
import { fallbackCount } from './fallbacks'
import { settingsRoute, type SettingsTab } from './tabs'
import './scope.css'

/** Preserve the selected agent and machine when following a settings link or changing tabs. */
export const useOpenSettings = () => {
  const { route, navigate } = useServices()
  return (tab: SettingsTab, page?: string) => {
    const from = route.get()
    const to = settingsRoute(tab, page)
    if (from.kind !== 'page' || from.page !== 'settings') return navigate(to)
    const query = { ...to.query }
    for (const key of ['agentProfile', 'connection']) {
      const value = from.query[key]
      if (value !== undefined) query[key] = value
    }
    navigate({ ...to, query })
  }
}

/** A short name for views that have only the profile ID. */
export const profileLabel = (profile: string): string =>
  profile === 'default' ? 'Hermes' : profile.charAt(0).toUpperCase() + profile.slice(1)

export const useScopedConfig = (): string => {
  const { settings } = useServices()
  const profile = useStore(settings.scope)
  useEffect(() => settings.open(profile), [settings, profile])
  return profile
}

const Label = ({ profile }: { readonly profile: Profile }) => (
  <>
    <AgentOrb profile={profile.name} className="s-scope-avatar" />
    <span className="s-scope-name">{displayName(profile)}</span>
  </>
)

/** The badge is cached information. Opening the list never starts another profile's backend. */
const FallbackBadge = ({ profile }: { readonly profile: string }) => {
  const { settings } = useServices()
  const config = useStore(settings.config(profile).state, state => state.value)
  if (!config) return null
  const count = fallbackCount(config.values['fallback_providers'])
  return <small>{count > 0 ? count + ' fb' : 'no fb'}</small>
}

const MoreProfiles = ({
  profiles,
  scope,
  choose,
  model,
  overflow,
}: {
  readonly profiles: readonly Profile[]
  readonly scope: string
  readonly choose: (profile: string) => void
  readonly model: boolean
  readonly overflow: boolean
}) => {
  const { t } = useServices()
  const [open, setOpen] = useState(false)
  const [search, setSearch] = useState('')
  const [highlight, setHighlight] = useState(0)
  const id = useId()
  const selected = profiles.find(profile => profile.name === scope)
  const needle = search.trim().toLocaleLowerCase()
  const filtered = profiles.filter(profile =>
    (profile.name + ' ' + displayName(profile)).toLocaleLowerCase().includes(needle),
  )
  const active = Math.min(highlight, filtered.length - 1)
  const pick = (name: string) => {
    setOpen(false)
    choose(name)
  }
  useEffect(() => {
    if (open && active >= 0) document.getElementById(id + '-' + active)?.scrollIntoView({ block: 'nearest' })
  }, [id, active, open])
  const key = (e: KeyboardEvent<HTMLInputElement>) => {
    if (composing(e.nativeEvent) || !filtered.length) return
    if (e.key === 'ArrowDown') setHighlight((active + 1) % filtered.length)
    else if (e.key === 'ArrowUp') setHighlight((active + filtered.length - 1) % filtered.length)
    else if (e.key === 'Enter' && filtered[active]) pick(filtered[active].name)
    else return
    e.preventDefault()
  }
  const placeholder = 'Search ' + profiles.length + ' agents…'
  return (
    <Popover.Root
      open={open}
      onOpenChange={next => {
        setOpen(next)
        setHighlight(0)
        setSearch('')
      }}
    >
      <Popover.Trigger
        className="s-scope-chip"
        aria-pressed={!!selected}
        data-scope-overflow={overflow || undefined}
        data-slot={overflow ? 'scope-chip' : 'scope-combobox-trigger'}
      >
        {selected ? (
          <>
            <Label profile={selected} />
            {overflow && <span>(+{profiles.length - 1})</span>}
          </>
        ) : (
          <span>+{profiles.length} more</span>
        )}
        <IconChevronDown aria-hidden size={14} />
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content className="s-scope-menu" sideOffset={6} align="start">
          <label className="s-scope-search">
            <IconSearch aria-hidden size={15} />
            <input
              type="text"
              role="combobox"
              autoFocus
              aria-label={placeholder}
              aria-controls={id}
              aria-expanded
              aria-activedescendant={active < 0 ? undefined : id + '-' + active}
              placeholder={placeholder}
              value={search}
              onKeyDown={key}
              onChange={event => {
                setSearch(event.currentTarget.value)
                setHighlight(0)
              }}
            />
          </label>
          <div
            className="s-scope-list"
            role="listbox"
            id={id}
            aria-label={t.t('settings.profileScope.appliesTo')}
          >
            {filtered.map((profile, index) => (
              <button
                key={profile.name}
                role="option"
                type="button"
                id={id + '-' + index}
                aria-selected={profile.name === scope}
                data-highlight={index === active}
                tabIndex={-1}
                onPointerMove={() => setHighlight(index)}
                onClick={() => pick(profile.name)}
              >
                <Label profile={profile} />
                {model && <FallbackBadge profile={profile.name} />}
              </button>
            ))}
            {filtered.length === 0 && (
              <p className="s-note">{t.t('settings.search.noResults', { query: search })}</p>
            )}
          </div>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}

export const AppliesTo = ({
  model = false,
  value,
  onChoose,
  className,
}: {
  readonly model?: boolean
  /** A page that scopes by its own route (Messaging) passes the agent and how to choose another. */
  readonly value?: string
  readonly onChoose?: (name: string) => void
  readonly className?: string
}) => {
  const { t, settings, profiles, route, navigate } = useServices()
  const configured = useScopedConfig()
  const scope = value ?? configured
  const active = useChatProfile()
  const names = useStore(profiles.state, state => state.value?.profiles ?? NONE)
  if (names.length < 2) return null
  const selected = names.find(profile => profile.name === scope)
  const mode = names.length <= 4 ? 'inline' : names.length <= 12 ? 'overflow' : 'combobox'
  const shown = mode === 'inline' ? names.length : mode === 'overflow' ? 3 : 0
  const choose = (name: string) => {
    if (onChoose) return onChoose(name)
    const current = route.get()
    if (current.kind === 'page' && current.page === 'settings' && current.query['agentProfile'] !== undefined)
      navigate({ ...current, query: { ...current.query, agentProfile: name } })
    else settings.scope.set(name)
  }
  return (
    <div className={className ? `s-scope ${className}` : 's-scope'} data-slot="settings-profile-scope">
      <div className="s-scope-label">{t.t('settings.profileScope.appliesTo')}</div>
      <div className="s-scope-chips" data-scope-mode={mode}>
        {names.slice(0, shown).map(profile => (
          <button
            aria-pressed={profile.name === scope}
            className="s-scope-chip"
            data-slot="scope-chip"
            key={profile.name}
            onClick={() => choose(profile.name)}
            type="button"
          >
            <Label profile={profile} />
          </button>
        ))}
        {mode !== 'inline' && (
          <MoreProfiles
            profiles={names.slice(shown)}
            scope={scope}
            model={model}
            overflow={mode === 'overflow'}
            choose={choose}
          />
        )}
      </div>
      {selected && (scope !== DEFAULT_PROFILE || scope !== active) && (
        <p className="s-note" data-scope-loud={scope !== DEFAULT_PROFILE || undefined} role="status">
          {t.t('settings.profileScope.editsProfile', { profile: displayName(selected) })}
        </p>
      )}
    </div>
  )
}
