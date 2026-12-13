/** The Agents directory and its profile dialogs share the same roster as the chat sidebar. */

import type { CreateProfile, Profile } from '@hermes/wire'
import { ContextMenu } from 'radix-ui'
import { useEffect, useRef, useState } from 'react'

import { useServices } from '../app/services'
import { NONE } from '../core/store'
import { useStore } from '../core/react'
import { useCommands } from '../commands/commands'
import { ConfirmDialog, DialogFrame } from '../menus/dialogs'
import type { MenuEntry } from '../menus/menu'
import { OverlayFrame } from '../overlay/frame'
import { Outcome, PageHeader, PanelEmpty, type PageOutcome } from '../overlay/panel'
import { useGateways } from '../gateways/use-gateways'
import { Button } from '../ui/button'
import { Codicon } from '../ui/icon'
import { PageCard, PageSection, PageSectionHeader } from '../ui/page/page-section'
import { SearchField } from '../ui/search-field'
import { agentChanges, expandedSidebarRow, expandSidebarRow } from '../sessions/agent-list'
import { runAction } from '../menus/session-actions'
import { SoulEditor } from './soul-editor'
import { CreateProfileDialog, ProfileIdentity, RenameProfileDialog } from './profile-dialogs'
import { defaultAgent } from './default'
import { DEFAULT_PROFILE, profileLabel } from './label'
import './profiles.css'
import { AgentOrb } from '../ui/agent-orb'
import { SectionOptions, useAgentSections } from './sections'
import { sectionGroups } from './section-model'
import { appearancePrefs, moveAppearance } from './appearance'

/** The page's writes: each re-reads the profile list and reports in main's words. */
const useProfileActions = () => {
  const services = useServices()
  const { t, backends, profiles } = services
  const updateSidebar = async (updateTabs: () => void, name: string, to?: string) => {
    // The profile mutation already succeeded. Report a local storage error
    // separately so the user does not retry the committed profile change.
    await runAction(services, 'common.error', async () => updateTabs())
    await runAction(services, 'common.error', () => services.choice.change(name, to ?? null))
    const prefs = services.prefs.get()
    const changes = {
      ...agentChanges(prefs, backends.connection, name, to),
      ...moveAppearance(appearancePrefs(prefs, services.kv), backends.connection, name, to),
    }
    const keys = Object.keys(changes)
    if (!keys.length) return
    // The profile write has committed. A competing preference edit must not
    // report a failed rename and invite a duplicate profile mutation.
    const expected = Object.fromEntries(keys.map(key => [key, prefs[key] ?? null]))
    await runAction(services, 'common.error', () => services.writePrefs(changes, expected))
  }
  const { context } = useCommands()
  const [outcome, setOutcome] = useState<PageOutcome | null>(null)
  const reload = () => profiles.load(backends.home())
  const run = async (write: () => Promise<unknown>, done: string, failed: string, detail: string) => {
    try {
      await write()
    } catch (error) {
      setOutcome({ tone: 'error', title: failed, detail: error instanceof Error ? error.message : '' })
      await reload()
      throw error
    }
    await reload()
    setOutcome({ tone: 'success', title: done, detail })
  }
  const home = () => backends.client()
  return {
    outcome,
    transfer: context.transfer,
    create: (params: CreateProfile) =>
      run(
        async () => (await home()).call('profiles.create', params),
        t.t('profiles.created'),
        t.t('profiles.failedCreate'),
        params.name,
      ),
    rename: (name: string, to: string) =>
      run(
        async () => {
          const updateTabs = services.workspace.tabs.prepareProfileChange(name, to)
          await (await home()).call('profiles.rename', { name, to })
          await updateSidebar(updateTabs, name, to)
        },
        t.t('profiles.renamed'),
        t.t('profiles.failedRename'),
        to,
      ),
    remove: (name: string) =>
      run(
        async () => {
          const updateTabs = services.workspace.tabs.prepareProfileChange(name)
          await (await home()).call('profiles.delete', { name })
          await updateSidebar(updateTabs, name)
        },
        t.t('profiles.deleted'),
        t.t('profiles.failedDelete'),
        name,
      ),
    setDefault: (profile: Profile) =>
      run(
        async () => {
          await (await home()).call('profiles.activate', { name: profile.name })
          await services.choice.change(profile.name)
        },
        t.t('profiles.defaultSet', { name: profileLabel(profile) }),
        t.t('profiles.failedSetDefault'),
        '',
      ).then(
        () => true,
        // The page's outcome line already reports the failure.
        () => false,
      ),
  }
}

const useProfileDialogs = (actions: ReturnType<typeof useProfileActions>, machine: string) => {
  const { t, profiles, route, navigate, backends } = useServices()
  const { bots } = useCommands()
  const query = useStore(route, value => (value.kind === 'page' ? value.query : null))
  const bot = query?.['create'] === 'bot'
  const editing = useStore(profiles.state, state =>
    state.value?.profiles.find(p => p.name === query?.['edit']),
  )
  const close = () => navigate({ kind: 'page', page: 'profiles', query: {} })
  const edit = (profile: Profile) =>
    navigate({ kind: 'page', page: 'profiles', query: { edit: profile.name } })
  const create = () => navigate({ kind: 'page', page: 'profiles', query: { create: '1' } })
  const [renaming, setRenaming] = useState<string | null>(null)
  const [deleting, setDeleting] = useState<Profile | null>(null)
  const dialogs = (
    <>
      <CreateProfileDialog
        key={backends.connection}
        remoteTarget={backends.connection === 'local' ? undefined : machine}
        initialCloneFrom={query?.['clone'] ?? (bot ? backends.home() : undefined)}
        onCreate={bot ? bots.create : actions.create}
        onOpenChange={open => {
          if (!open && route.get().kind === 'page') close()
        }}
        open={query?.['create'] !== undefined}
      />
      {editing !== undefined && (
        <DialogFrame
          open
          title={profileLabel(editing)}
          onOpenChange={open => {
            if (!open) close()
          }}
        >
          <div key={editing.name}>
            <ProfileIdentity profile={editing} />
            <SoulEditor name={editing.name} />
            <div className="app-dialog-footer">
              <button type="button" className="app-dialog-button" onClick={close}>
                {t.t('common.close')}
              </button>
            </div>
          </div>
        </DialogFrame>
      )}
      <RenameProfileDialog
        current={renaming}
        onOpenChange={open => !open && setRenaming(null)}
        onRename={actions.rename}
      />
      <ConfirmDialog
        busyLabel={t.t('profiles.deleting')}
        confirmLabel={t.t('common.delete')}
        description={
          deleting === null
            ? ''
            : `${t.t('profiles.deleteDescPrefix')}${deleting.name}${t.t('profiles.deleteDescMid')}${deleting.path}${t.t('profiles.deleteDescSuffix')}`
        }
        failedLabel={t.t('profiles.failedDelete')}
        onConfirm={async () => {
          if (deleting === null) return
          await actions.remove(deleting.name)
        }}
        onOpenChange={open => !open && setDeleting(null)}
        open={deleting !== null}
        title={t.t('profiles.deleteTitle')}
      />
    </>
  )
  return { dialogs, create, edit, rename: setRenaming, remove: setDeleting }
}

const profileMenu = (
  t: ReturnType<typeof useServices>['t'],
  profile: Profile,
  actions: ReturnType<typeof useProfileActions>,
  dialogs: ReturnType<typeof useProfileDialogs>,
  isDefault: boolean,
): MenuEntry[] => [
  {
    kind: 'item',
    key: 'default',
    label: t.t('profiles.setAsDefault'),
    icon: 'star-empty',
    disabled: isDefault,
    onSelect: () => void actions.setDefault(profile),
  },
  {
    kind: 'item',
    key: 'rename',
    label: t.t('profiles.renameMenu'),
    icon: 'edit',
    onSelect: () => (profile.name === DEFAULT_PROFILE ? dialogs.edit(profile) : dialogs.rename(profile.name)),
  },
  {
    kind: 'item',
    key: 'identity',
    label: t.t('profiles.editSoul'),
    icon: 'file',
    onSelect: () => dialogs.edit(profile),
  },
  {
    kind: 'item',
    key: 'export',
    label: t.t('profiles.exportProfile'),
    icon: 'export',
    onSelect: () => void actions.transfer.pickExport(profile.name),
  },
  ...(profile.name === DEFAULT_PROFILE
    ? []
    : [
        {
          kind: 'item' as const,
          key: 'delete',
          label: t.t('common.delete'),
          icon: 'trash',
          tone: 'danger' as const,
          onSelect: () => dialogs.remove(profile),
        },
      ]),
]

const CARD = 'application/x-hermes-agent-directory-card'

const DirectoryAgent = ({
  profile,
  isDefault,
  machine,
  entries,
  filing,
  start,
  finish,
}: {
  readonly profile: Profile
  readonly isDefault: boolean
  readonly machine: string
  readonly entries: readonly MenuEntry[]
  readonly filing: ReturnType<typeof useAgentSections>
  readonly start: () => void
  readonly finish: () => void
}) => {
  const { t, navigate, backends } = useServices()
  const label = profileLabel(profile)
  const subtitle = isDefault ? `${t.t('profiles.defaultBadge')} · ${machine}` : machine
  return (
    <ContextMenu.Root key={profile.name}>
      <ContextMenu.Trigger asChild>
        <button
          aria-label={`${label} · ${machine}`}
          className="agent-directory-card"
          draggable={filing.sections.length > 0 && !filing.busy}
          onDragStart={event => {
            start()
            event.dataTransfer.effectAllowed = 'move'
            event.dataTransfer.setData(CARD, profile.name)
          }}
          onDragEnd={finish}
          onClick={() =>
            navigate({
              kind: 'page',
              page: 'settings',
              query: { agentProfile: profile.name, connection: backends.connection },
            })
          }
          type="button"
        >
          <AgentOrb className="agent-directory-orb" profile={profile.name} />
          <span className="agent-directory-card-copy">
            <span className="agent-directory-card-name">{label}</span>
            <span className="agent-directory-card-meta">{subtitle}</span>
          </span>
          <Codicon className="agent-directory-card-chevron" name="chevron-right" />
        </button>
      </ContextMenu.Trigger>
      <ContextMenu.Portal>
        <ContextMenu.Content className="menu agent-directory-menu">
          {entries.flatMap(entry =>
            entry.kind === 'item'
              ? [
                  <ContextMenu.Item
                    className="menu-item"
                    data-tone={entry.tone}
                    disabled={entry.disabled === true}
                    key={entry.key}
                    onSelect={() => entry.onSelect?.()}
                  >
                    <span className="menu-label">{entry.label}</span>
                  </ContextMenu.Item>,
                ]
              : [],
          )}
          <ContextMenu.Sub>
            <ContextMenu.SubTrigger className="menu-item" disabled={filing.busy}>
              <span className="menu-label">{t.t('plugins.hermesBots.sections.moveTo')}</span>
              <Codicon className="menu-more" name="chevron-right" />
            </ContextMenu.SubTrigger>
            <ContextMenu.Portal>
              <ContextMenu.SubContent className="menu" collisionPadding={8}>
                {filing.sections.map(target => (
                  <ContextMenu.Item
                    className="menu-item"
                    key={target.id}
                    disabled={profile.section?.id === target.id}
                    onSelect={() => void filing.move(profile, target)}
                  >
                    {target.name}
                  </ContextMenu.Item>
                ))}
                {profile.section && (
                  <ContextMenu.Item className="menu-item" onSelect={() => void filing.move(profile, null)}>
                    {t.t('plugins.hermesBots.sections.removeFromSection')}
                  </ContextMenu.Item>
                )}
                <ContextMenu.Item className="menu-item" onSelect={() => filing.create(profile)}>
                  {t.t('plugins.hermesBots.sections.newSectionEllipsis')}
                </ContextMenu.Item>
              </ContextMenu.SubContent>
            </ContextMenu.Portal>
          </ContextMenu.Sub>
        </ContextMenu.Content>
      </ContextMenu.Portal>
    </ContextMenu.Root>
  )
}

/** A short roster is scanned, not searched: the field appears once the list outgrows a glance (main). */
const SEARCH_FROM = 9
/* main's directory draws these four in English in every language (agent-settings/directory.tsx). */
const YOUR_AGENTS = 'Your agents'
const ALL_AGENTS = 'All agents'
const ACCOUNTS_AND_KEYS = 'AI accounts & keys'
const ACCOUNTS_AND_KEYS_DESCRIPTION = 'Shared by all your agents. Managed in Settings.'

export const ProfilesPage = () => {
  useFreshProfiles()
  const services = useServices()
  const { t, profiles, navigate, backends, bridge } = services
  const prefs = useStore(services.prefs)
  const state = useStore(profiles.state)
  const [query, search] = useState('')
  const needle = query.trim().toLocaleLowerCase()
  const all = state.value?.profiles ?? NONE
  const saved = defaultAgent(all, useStore(services.choice.state))
  const list = all.filter(profile =>
    [profile.name, profileLabel(profile), profile.model].some(value =>
      value?.toLocaleLowerCase().includes(needle),
    ),
  )
  const { view } = useGateways(bridge)
  const machine =
    view?.connections.find(row => row.id === backends.connection)?.label ??
    (backends.connection === 'local' ? t.t('settings.gateway.webappHostTitle') : backends.connection)
  const actions = useProfileActions()
  const dialogs = useProfileDialogs(actions, machine)
  const filing = useAgentSections()
  const groups = sectionGroups(list, filing.sections, profile => profile)
  const drag = useRef<Profile | null>(null)
  const [hover, setHover] = useState<string | null>(null)
  const finish = () => {
    drag.current = null
    setHover(null)
  }
  const cards = (items: readonly Profile[]) => (
    <PageCard>
      <div className="agent-directory-grid">
        {items.map(profile => (
          <DirectoryAgent
            key={profile.name}
            profile={profile}
            machine={machine}
            isDefault={profile === saved}
            entries={profileMenu(t, profile, actions, dialogs, profile === saved)}
            filing={filing}
            start={() => {
              drag.current = profile
            }}
            finish={finish}
          />
        ))}
      </div>
    </PageCard>
  )
  const grouped = filing.sections.length > 0
  return (
    <OverlayFrame closeLabel={t.t('profiles.close')} hideClose>
      <div className="management-panel agent-directory page-stage">
        <div className="agent-directory-scroll" data-scrolls="">
          <PageHeader
            actions={
              <div className="flex flex-wrap items-center gap-3">
                <Button disabled={filing.busy} onClick={() => filing.create()} variant="secondary">
                  <Codicon name="new-folder" />
                  {t.t('features.agentDirectory.addSection')}
                </Button>
                <Button onClick={() => void actions.transfer.pickImport()} variant="secondary">
                  <Codicon name="cloud-download" />
                  {t.t('features.agentDirectory.importAgent')}
                </Button>
                <Button onClick={dialogs.create} variant="secondary">
                  <Codicon name="add" />
                  {t.t('features.agentDirectory.createAgent')}
                </Button>
              </div>
            }
            className="agent-directory-header"
            description={t.t('features.pageFrame.agentsDescription')}
            title={t.t('profiles.title')}
          />
          <Outcome outcome={actions.outcome} />
          {state.status === 'failed' && (
            <div role="alert">
              {t.t('profiles.failedLoad')}
              <Button onClick={() => void profiles.load(backends.home())} size="sm" variant="secondary">
                {t.t('common.retry')}
              </Button>
            </div>
          )}
          {all.length >= SEARCH_FROM && (
            <SearchField
              aria-label={t.t('profiles.title')}
              containerClassName="mb-6"
              escapeClears
              onChange={search}
              placeholder={t.t('titlebar.search')}
              value={query}
              variant="box"
            />
          )}
          <div className="agent-directory-sections">
            <PageSection meta={list.length} title={YOUR_AGENTS}>
              {needle && !list.length ? (
                <PanelEmpty title={t.t('commandCenter.noResults')} />
              ) : grouped ? (
                groups.map(({ section, items }) => {
                  if (!items.length && (!section || needle)) return null
                  const name = section?.name ?? t.t('plugins.hermesBots.sections.unassigned')
                  const key = section?.id ?? ''
                  const disclosure = JSON.stringify([
                    'agents-page-section',
                    section?.id ?? null,
                    ...(backends.connection === 'local' ? [] : [backends.connection]),
                  ])
                  const open = !!needle || expandedSidebarRow(prefs, disclosure)
                  return (
                    <div
                      aria-label={name}
                      className="agent-directory-group"
                      data-drop-hover={hover === key ? 'true' : undefined}
                      key={key}
                      onDragLeave={event => {
                        if (
                          !(event.relatedTarget instanceof Node) ||
                          !event.currentTarget.contains(event.relatedTarget)
                        )
                          setHover(null)
                      }}
                      onDragOver={event => {
                        if (!drag.current || !event.dataTransfer.types.includes(CARD) || filing.busy) return
                        event.preventDefault()
                        event.dataTransfer.dropEffect = 'move'
                        setHover(key)
                      }}
                      onDrop={event => {
                        const current = drag.current
                        finish()
                        if (current && current.name === event.dataTransfer.getData(CARD)) {
                          event.preventDefault()
                          void filing.move(current, section)
                        }
                      }}
                      role="group"
                    >
                      <PageSectionHeader
                        action={section && <SectionOptions filing={filing} section={section} />}
                        heading="h3"
                        meta={items.length}
                        title={
                          <button
                            aria-expanded={open}
                            aria-label={`${open ? t.t('common.collapse') : t.t('common.expand')}: ${name}`}
                            className="agent-directory-group-toggle"
                            disabled={!!needle}
                            onClick={() => expandSidebarRow(services, disclosure, !open)}
                            type="button"
                          >
                            <span className="agent-directory-group-name">{name}</span>
                            <Codicon className="agent-directory-group-chevron" name="chevron-down" />
                          </button>
                        }
                      />
                      {open &&
                        (items.length > 0 ? (
                          cards(items)
                        ) : (
                          <span className="agent-directory-empty">
                            {t.t('plugins.hermesBots.sections.emptyHint')}
                          </span>
                        ))}
                    </div>
                  )
                })
              ) : (
                cards(list)
              )}
            </PageSection>
            <PageSection title={ALL_AGENTS}>
              <PageCard>
                <div className="agent-directory-shared-row">
                  <div className="agent-directory-card-copy">
                    <span className="agent-directory-card-name">{ACCOUNTS_AND_KEYS}</span>
                    <span className="agent-directory-card-meta">{ACCOUNTS_AND_KEYS_DESCRIPTION}</span>
                  </div>
                  <button
                    className="agent-directory-settings-link"
                    onClick={() => navigate({ kind: 'page', page: 'settings', query: { tab: 'billing' } })}
                    type="button"
                  >
                    {t.t('features.agentOverview.openInSettings')}
                  </button>
                </div>
              </PageCard>
            </PageSection>
          </div>
        </div>
      </div>
      {dialogs.dialogs}
      {filing.dialog}
    </OverlayFrame>
  )
}

/** Reads the shared profile list again when the page opens, so a profile made elsewhere shows. */
export const useFreshProfiles = (): void => {
  const { profiles, backends } = useServices()
  useEffect(() => void profiles.load(backends.home()), [profiles, backends])
}
