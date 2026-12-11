/**
 * `#/profiles`. Classic: the profile manager (a list of profiles beside the selected one's details:
 * folder, model, skills, SOUL.md; create, rename, delete, set as default). Portal: the Agents
 * directory (every agent as a card, Create agent). Both work on `profiles.*` and re-read the list
 * the whole window shares after every write, so the sidebar's profile rail follows.
 *
 * Waiting on the wire (drawn disabled): the default profile's display name (rpc), profile import
 * (rpc), Bot Mode's agent sections (not built).
 */

import type { Profile } from '@hermes/wire'
import { ContextMenu } from 'radix-ui'
import { useEffect, useState } from 'react'

import { useServices } from '../app/services'
import { NONE } from '../core/store'
import { useStore } from '../core/react'
import { ConfirmDialog } from '../menus/dialogs'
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
  PanelSectionLabel,
  type PageOutcome,
} from '../overlay/panel'
import { usePageRead } from '../overlay/read'
import { Codicon } from '../ui/icon'
import { CreateProfileDialog, RenameProfileDialog } from './profile-dialogs'
import { DEFAULT_PROFILE, displayPath, profileColor, profileLabel } from './label'
import './profiles.css'
import { AgentOrb } from '../ui/agent-orb'
import { CodeEditor } from '../ui/code-editor'

/** The page's writes: each re-reads the profile list and reports in main's words. */
const useProfileActions = () => {
  const { t, backends, profiles } = useServices()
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
    create: (name: string) =>
      run(
        async () => (await home()).call('profiles.create', { name }),
        t.t('profiles.created'),
        t.t('profiles.failedCreate'),
        name,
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
  const { t } = useServices()
  const [creating, setCreating] = useState(false)
  const [renaming, setRenaming] = useState<string | null>(null)
  const [deleting, setDeleting] = useState<Profile | null>(null)
  const dialogs = (
    <>
      <CreateProfileDialog
        onCreate={async name => {
          await actions.create(name)
          onDone(name)
        }}
        onOpenChange={setCreating}
        open={creating}
      />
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
  return { dialogs, create: () => setCreating(true), rename: setRenaming, remove: setDeleting }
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
    // The default profile keeps its folder; main names it instead (no verb yet).
    disabled: profile.name === DEFAULT_PROFILE,
    onSelect: () => dialogs.rename(profile.name),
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
  const color = profileColor(profile.name)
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
      <SoulSection key={profile.name} profile={profile.name} />
    </PanelDetail>
  )
}

/**
 * SOUL.md, the profile's persona (main's `SoulEditor`): read through `memory.get` from that
 * profile's backend, edited in the code editor, saved with the button or Mod+S through
 * `memory.set`. The save waits for an edit; a failed read or save says why under the editor.
 */
const SoulSection = ({ profile }: { readonly profile: string }) => {
  const { t, backends, look, toasts } = useServices()
  const dark = useStore(look, value => value.theme === 'dark')
  const soul = usePageRead(async () => (await backends.client(profile)).call('memory.get'))
  const [saved, setSaved] = useState<string | null>(null)
  const [content, setContent] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const loaded = soul.state.value?.soul ?? null
  const original = saved ?? loaded
  const text = content ?? original
  const dirty = text !== null && text !== original
  const save = async (): Promise<void> => {
    if (text === null || !dirty || saving) return
    setSaving(true)
    setError(null)
    try {
      const memory = await (
        await backends.client(profile)
      ).call('memory.set', { target: 'soul', content: text })
      setSaved(memory.soul)
      setContent(null)
      toasts.show({ kind: 'success', title: t.t('profiles.soulSaved'), message: profile })
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : t.t('profiles.failedSaveSoul'))
    } finally {
      setSaving(false)
    }
  }
  const readError = soul.state.status === 'failed' ? t.t('profiles.failedLoadSoul') : null
  return (
    <section className="profile-soul">
      <div className="profile-soul-head">
        <PanelSectionLabel>SOUL.md</PanelSectionLabel>
        <p>{t.t('profiles.soulDesc')}</p>
        {dirty && <span className="profile-muted">{t.t('profiles.unsavedChanges')}</span>}
      </div>
      <div className="profile-soul-editor">
        {original === null ? (
          <p className="profile-muted" role="status">
            {readError ?? t.t('profiles.loadingSoul')}
          </p>
        ) : (
          <CodeEditor
            dark={dark}
            disabled={saving}
            filePath="SOUL.md"
            framed
            initialValue={original}
            onChange={setContent}
            onSave={() => void save()}
          />
        )}
      </div>
      {error !== null && (
        <p
          className="flex items-start gap-2 rounded bg-destructive/10 px-3 py-2 text-xs text-destructive"
          role="alert"
        >
          {error}
        </p>
      )}
      <div className="profile-soul-actions">
        <button
          className="panel-action"
          data-primary
          disabled={!dirty || saving}
          onClick={() => void save()}
          type="button"
        >
          <svg aria-hidden={false} fill="none" height="14" role="img" viewBox="0 0 24 24" width="14">
            <path
              d="M5 3h11l3 3v13a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V3z M8 3v5h7V3 M8 21v-7h8v7"
              stroke="currentColor"
              strokeWidth="2"
            />
          </svg>
          {saving ? t.t('profiles.saving') : t.t('profiles.saveSoul')}
        </button>
      </div>
    </section>
  )
}

/** The portal's Agents page: every agent as a card that opens its settings. */
const AgentDirectory = () => {
  const { t, profiles, navigate } = useServices()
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
              <button className="agent-directory-button" disabled type="button">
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
                          navigate({ kind: 'page', page: 'settings', query: { agentProfile: profile.name } })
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
