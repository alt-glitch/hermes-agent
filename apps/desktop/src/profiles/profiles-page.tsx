/**
 * `#/profiles`. Classic: the profile manager (a list of profiles beside the selected one's details:
 * folder, model, skills, SOUL.md; create, rename, delete, set as default). Portal: the Agents
 * directory (every agent as a card, Create agent). Both work on `profiles.*` and re-read the list
 * the whole window shares after every write, so the sidebar's profile rail follows.
 */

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
import {
  Outcome,
  PageHeader,
  PanelAddButton,
  PanelBody,
  PanelDetail,
  PanelEmpty,
  PanelHeader,
  PanelList,
  PanelListRow,
  PanelMeta,
  PanelPill,
  type PageOutcome,
} from '../overlay/panel'
import { usePageRead } from '../overlay/read'
import { Codicon } from '../ui/icon'
import { profileTint } from './appearance'
import { SoulEditor } from './soul-editor'
import { CreateProfileDialog, ProfileIdentity, RenameProfileDialog } from './profile-dialogs'
import { DEFAULT_PROFILE, displayPath, profileColor, profileLabel } from './label'
import './profiles.css'
import { AgentOrb } from '../ui/agent-orb'

/** The page's writes: each re-reads the profile list and reports in main's words. */
const useProfileActions = () => {
  const { t, backends, profiles } = useServices()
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
        async () => (await home()).call('profiles.rename', { name, to }),
        t.t('profiles.renamed'),
        t.t('profiles.failedRename'),
        to,
      ),
    remove: (name: string) =>
      run(
        async () => (await home()).call('profiles.delete', { name }),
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

/** The create, rename and delete dialogs both pages open, on the page's actions. */
const useProfileDialogs = (
  actions: ReturnType<typeof useProfileActions>,
  onDone: (name: string | null) => void = () => undefined,
) => {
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
        showIdentity={bot || t.shell === 'portal'}
        onCreate={async params => {
          if (bot) return bots.create(params)
          await actions.create(params)
          onDone(params.name)
        }}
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
        onRename={async (from, to) => {
          await actions.rename(from, to)
          onDone(to)
        }}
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
          onDone(null)
        }}
        onOpenChange={open => !open && setDeleting(null)}
        open={deleting !== null}
        title={t.t('profiles.deleteTitle')}
      />
    </>
  )
  return { dialogs, create, edit, rename: setRenaming, remove: setDeleting }
}

/** A profile's actions, as its row menu (classic) and its card's menu (portal) list them. */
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
  const { look } = useServices()
  useFreshProfiles()
  const shell = useStore(look, value => value.shell)
  return shell === 'portal' ? <AgentDirectory /> : <ProfileManager />
}

const ProfileGlyph = ({ profile }: { readonly profile: Profile }) => {
  const { prefs } = useServices()
  const color = useStore(prefs, values => profileTint(values, profile.name)) ?? profileColor(profile.name)
  if (color === null)
    return (
      <span aria-hidden className="profile-glyph" data-default>
        <Codicon name="home" />
      </span>
    )
  return (
    <span
      aria-hidden
      className="profile-glyph"
      style={{ color, background: `color-mix(in srgb, ${color} 22%, transparent)` }}
    >
      {profile.name.charAt(0)}
    </span>
  )
}

const ProfileManager = () => {
  const { t, profiles } = useServices()
  const list = useStore(profiles.state, state => state.value?.profiles ?? NONE)
  const loaded = useStore(profiles.state, state => state.value !== null)
  const actions = useProfileActions()
  const [selected, setSelected] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const dialogs = useProfileDialogs(actions, setSelected)

  const current =
    list.find(profile => profile.name === selected) ?? list.find(profile => profile.active) ?? list[0] ?? null
  const needle = query.trim().toLowerCase()
  const visible =
    needle === ''
      ? list
      : list.filter(
          profile =>
            profile.name.toLowerCase().includes(needle) ||
            (profile.model ?? '').toLowerCase().includes(needle),
        )

  return (
    <OverlayFrame closeLabel={t.t('profiles.close')}>
      <div className="panel">
        {!loaded ? (
          <PanelEmpty icon="loading" title={t.t('profiles.loading')} />
        ) : list.length === 0 ? (
          <PanelEmpty
            action={
              <button className="panel-action" data-primary onClick={dialogs.create} type="button">
                {t.t('profiles.newProfile')}
              </button>
            }
            description={t.t('profiles.createDesc')}
            icon="organization"
            title={t.t('profiles.noProfiles')}
          />
        ) : (
          <>
            <PanelHeader
              subtitle={t.t('profiles.count', { count: list.length })}
              title={t.t('profiles.title')}
            />
            <PanelBody>
              <PanelList search={{ label: t.t('profiles.search'), value: query, onChange: setQuery }}>
                {visible.map(profile => (
                  <PanelListRow
                    active={current?.name === profile.name}
                    key={profile.name}
                    lead={<ProfileGlyph profile={profile} />}
                    menu={profileMenu(t, profile, actions, dialogs)}
                    menuLabel={profileLabel(profile)}
                    onSelect={() => setSelected(profile.name)}
                    title={profileLabel(profile)}
                  />
                ))}
                <PanelAddButton label={t.t('profiles.newProfile')} onClick={dialogs.create} />
              </PanelList>
              {current === null ? (
                <PanelEmpty description={t.t('profiles.selectPrompt')} icon="account" />
              ) : (
                <ProfileDetail key={current.name} outcome={actions.outcome} profile={current} />
              )}
            </PanelBody>
          </>
        )}
      </div>
      {dialogs.dialogs}
    </OverlayFrame>
  )
}

/** What the profile's own server says about it: its model and its skills. */
const useProfileFacts = (name: string) => {
  const { backends } = useServices()
  const models = usePageRead(async () => (await backends.client(name)).call('models.list'))
  const skills = usePageRead(async () => (await backends.client(name)).call('skills.list'))
  return { model: models.state.value?.current ?? null, skills: skills.state.value?.skills.length ?? null }
}

const ProfileDetail = ({
  profile,
  outcome,
}: {
  readonly profile: Profile
  readonly outcome: PageOutcome | null
}) => {
  const { t } = useServices()
  const facts = useProfileFacts(profile.name)
  const model = facts.model?.model ?? profile.model
  return (
    <PanelDetail>
      <Outcome outcome={outcome} />
      <header className="profile-detail-header">
        <div className="profile-detail-titles">
          <div className="profile-detail-name">
            <h3>{profileLabel(profile)}</h3>
            {profile.active && <PanelPill tone="good">{t.t('profiles.defaultBadge')}</PanelPill>}
          </div>
          <p className="profile-detail-path" title={displayPath(profile.path)}>
            {displayPath(profile.path)}
          </p>
        </div>
        <PanelMeta
          rows={[
            {
              label: t.t('profiles.modelLabel'),
              value:
                model === null ? (
                  <span className="profile-muted">{t.t('profiles.notSet')}</span>
                ) : (
                  <span className="profile-mono">
                    {model}
                    {facts.model !== null && <span className="profile-muted"> · {facts.model.provider}</span>}
                  </span>
                ),
            },
            { label: t.t('profiles.skillsLabel'), value: facts.skills ?? '' },
          ]}
        />
      </header>
      <SoulEditor name={profile.name} />
    </PanelDetail>
  )
}

const AgentDirectory = () => {
  const { t, profiles, navigate, backends } = useServices()
  const list = useStore(profiles.state, state => state.value?.profiles ?? NONE)
  const actions = useProfileActions()
  const dialogs = useProfileDialogs(actions)
  const machine = t.t('settings.gateway.webappHostTitle')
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
        <section className="agent-directory-section">
          <div className="agent-directory-section-head">
            <h2>Your agents</h2>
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
            <h2>All agents</h2>
          </div>
          <div className="agent-directory-card">
            <div className="agent-directory-shared">
              <div className="agent-directory-copy">
                <span className="agent-directory-name">AI accounts &amp; keys</span>
                <span className="agent-directory-meta">Shared by all your agents. Managed in Settings.</span>
              </div>
              <button
                className="agent-directory-link"
                onClick={() => navigate({ kind: 'page', page: 'settings', query: { tab: 'billing' } })}
                type="button"
              >
                Open in Settings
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
