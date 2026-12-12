/** The Agents directory and its profile dialogs share the same roster as the chat sidebar. */

import type { CreateProfile, Profile } from '@hermes/wire'
import { ContextMenu } from 'radix-ui'
import { useEffect, useState } from 'react'

import { useServices } from '../app/services'
import { NONE } from '../core/store'
import { useStore } from '../core/react'
import { useCommands } from '../commands/commands'
import { ConfirmDialog, DialogFrame } from '../menus/dialogs'
import type { MenuEntry } from '../menus/menu'
import { OverlayFrame } from '../overlay/frame'
import { Outcome, PageHeader, type PageOutcome } from '../overlay/panel'
import { useGateways } from '../gateways/use-gateways'
import { Codicon } from '../ui/icon'
import { agentChanges } from '../sessions/agent-list'
import { runAction } from '../menus/session-actions'
import { SoulEditor } from './soul-editor'
import { CreateProfileDialog, ProfileIdentity, RenameProfileDialog } from './profile-dialogs'
import { DEFAULT_PROFILE, profileLabel } from './label'
import './profiles.css'
import { AgentOrb } from '../ui/agent-orb'

/** The page's writes: each re-reads the profile list and reports in main's words. */
const useProfileActions = () => {
  const services = useServices()
  const { t, backends, profiles } = services
  const updateSidebar = async (name: string, to?: string) => {
    const prefs = services.prefs.get()
    const changes = agentChanges(prefs, backends.connection, name, to)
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
          await (await home()).call('profiles.rename', { name, to })
          await updateSidebar(name, to)
        },
        t.t('profiles.renamed'),
        t.t('profiles.failedRename'),
        to,
      ),
    remove: (name: string) =>
      run(
        async () => {
          await (await home()).call('profiles.delete', { name })
          await updateSidebar(name)
        },
        t.t('profiles.deleted'),
        t.t('profiles.failedDelete'),
        name,
      ),
    setDefault: (profile: Profile) =>
      run(
        async () => (await home()).call('profiles.activate', { name: profile.name }),
        t.t('profiles.defaultSet', { name: profileLabel(profile) }),
        t.t('profiles.failedSetDefault'),
        '',
      ).catch(() => undefined),
  }
}

const useProfileDialogs = (actions: ReturnType<typeof useProfileActions>) => {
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
): MenuEntry[] => [
  {
    kind: 'item',
    key: 'default',
    label: t.t('profiles.setAsDefault'),
    icon: 'star-empty',
    disabled: profile.active,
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

export const ProfilesPage = () => {
  useFreshProfiles()
  const { t, profiles, navigate, backends, bridge } = useServices()
  const state = useStore(profiles.state)
  const [query, search] = useState('')
  const needle = query.trim().toLocaleLowerCase()
  const list = (state.value?.profiles ?? NONE).filter(profile =>
    [profile.name, profileLabel(profile), profile.model].some(value =>
      value?.toLocaleLowerCase().includes(needle),
    ),
  )
  const { view } = useGateways(bridge)
  const machine =
    view?.connections.find(row => row.id === backends.connection)?.label ??
    (backends.connection === 'local' ? t.t('settings.gateway.webappHostTitle') : backends.connection)
  const actions = useProfileActions()
  const dialogs = useProfileDialogs(actions)
  return (
    <OverlayFrame closeLabel={t.t('profiles.close')} hideClose>
      <div className="panel agent-directory">
        <PageHeader
          actions={
            <div className="agent-directory-actions">
              <button className="agent-directory-button" disabled type="button">
                <Codicon name="new-folder" />
                {t.t('features.agentDirectory.addSection')}
              </button>
              <button
                className="agent-directory-button"
                onClick={() => void actions.transfer.pickImport()}
                type="button"
              >
                <Codicon name="cloud-download" />
                {t.t('features.agentDirectory.importAgent')}
              </button>
              <button className="agent-directory-button" onClick={dialogs.create} type="button">
                <Codicon name="add" />
                {t.t('features.agentDirectory.createAgent')}
              </button>
            </div>
          }
          description={t.t('features.pageFrame.agentsDescription')}
          title={t.t('profiles.title')}
        />
        <Outcome outcome={actions.outcome} />
        {state.status === 'failed' && (
          <div role="alert">
            {t.t('profiles.failedLoad')}
            <button
              className="agent-directory-link"
              type="button"
              onClick={() => void profiles.load(backends.home())}
            >
              {t.t('common.retry')}
            </button>
          </div>
        )}
        <input
          className="app-dialog-input"
          type="search"
          aria-label={t.t('profiles.search')}
          placeholder={t.t('profiles.search')}
          value={query}
          onChange={event => search(event.target.value)}
        />
        <section className="agent-directory-section">
          <div className="agent-directory-section-head">
            <h2>{machine}</h2>
            <span>{list.length}</span>
          </div>
          <div className="agent-directory-card">
            <div className="agent-directory-grid">
              {list.map(profile => {
                const label = profileLabel(profile)
                const subtitle = profile.active ? `${t.t('profiles.defaultBadge')} · ${machine}` : machine
                return (
                  <ContextMenu.Root key={profile.name}>
                    <ContextMenu.Trigger asChild>
                      <button
                        aria-label={`${label} · ${machine}`}
                        className="agent-directory-agent"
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
                        <span className="agent-directory-copy">
                          <span className="agent-directory-name">{label}</span>
                          <span className="agent-directory-meta">{subtitle}</span>
                        </span>
                        <Codicon className="agent-directory-chevron" name="chevron-right" />
                      </button>
                    </ContextMenu.Trigger>
                    <ContextMenu.Portal>
                      <ContextMenu.Content className="menu agent-directory-menu">
                        {profileMenu(t, profile, actions, dialogs).flatMap(entry =>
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
                      </ContextMenu.Content>
                    </ContextMenu.Portal>
                  </ContextMenu.Root>
                )
              })}
            </div>
          </div>
        </section>
        <section className="agent-directory-section">
          <div className="agent-directory-section-head">
            <h2>{t.t('profiles.allProfiles')}</h2>
          </div>
          <div className="agent-directory-card">
            <div className="agent-directory-shared">
              <div className="agent-directory-copy">
                <span className="agent-directory-name">{t.t('features.agentOverview.providers')}</span>
                <span className="agent-directory-meta">
                  {t.t('features.agentOverview.providersDescription')}
                </span>
              </div>
              <button
                className="agent-directory-link"
                onClick={() => navigate({ kind: 'page', page: 'settings', query: { tab: 'providers' } })}
                type="button"
              >
                {t.t('features.agentOverview.openInSettings')}
              </button>
            </div>
          </div>
        </section>
      </div>
      {dialogs.dialogs}
    </OverlayFrame>
  )
}

/** Reads the shared profile list again when the page opens, so a profile made elsewhere shows. */
export const useFreshProfiles = (): void => {
  const { profiles, backends } = useServices()
  useEffect(() => void profiles.load(backends.home()), [profiles, backends])
}
