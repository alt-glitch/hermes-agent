/** The directory and sidebar file agents through the same profile write.
 * A stale membership must not replace edits from another window. */
import type { AgentSection, Profile } from '@hermes/wire'
import { DropdownMenu } from 'radix-ui'
import { useId, useMemo, useState, type FormEvent } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { NONE } from '../core/store'
import { DialogFrame } from '../menus/dialogs'
import { MenuEntries, MenuSurface } from '../menus/menu'
import { runAction } from '../menus/session-actions'
import { Codicon } from '../ui/icon'
import { rosterSections, sectionsKey, sectionsPreference } from './section-model'

export const useRosterSections = () => {
  const { backends, profiles, prefs, kv } = useServices()
  const legacy = sectionsKey(backends.connection)
  const raw = useStore(prefs, values => values[sectionsPreference(backends.connection)])
  const list = useStore(profiles.state, state => state.value?.profiles ?? NONE)
  // Main's plugin used localStorage. Keep it readable until the first edit.
  return useMemo(() => rosterSections(raw ?? kv.get(legacy), list), [raw, kv, legacy, list])
}

export const useAgentSections = () => {
  const services = useServices()
  const { t, profiles, backends, prefs, writePrefs } = services
  const key = sectionsPreference(backends.connection)
  const saved = useStore(prefs, values => values[key] ?? null)
  const sections = useRosterSections()
  const list = useStore(profiles.state, state => state.value?.profiles ?? NONE)
  const [editing, setEditing] = useState<{
    original: string
    submit: (name: string) => Promise<void>
  } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const id = useId()
  const save = (next: AgentSection[], expected = saved) =>
    writePrefs({ [key]: JSON.stringify(next) }, { [key]: expected })
  const members = (section: AgentSection) => list.filter(p => p.section?.id === section.id)
  const assign = async (agents: Profile[], section: AgentSection | null) => {
    if (!agents.length) return []
    try {
      const client = await backends.client()
      // Wait for all profile writes before refreshing, even on a conflict.
      const writes = await Promise.allSettled(
        agents.map(agent =>
          client.call('profiles.update', {
            name: agent.name,
            revision: agent.revision,
            section: section ?? { id: '', name: '' },
          }),
        ),
      )
      return writes.map((result, index) => {
        if (result.status === 'fulfilled') return result.value
        const cause: unknown = result.reason
        throw new Error(`${agents[index]?.name}: ${cause instanceof Error ? cause.message : String(cause)}`)
      })
    } finally {
      await profiles.load(backends.home())
    }
  }
  const perform = async (action: () => Promise<void>) => {
    if (busy) return
    setBusy(true)
    await runAction(services, 'common.error', action)
    setBusy(false)
  }
  const move = async (profile: Profile, target: AgentSection | null) => {
    if (profile.section?.id === target?.id) return
    await perform(async () => {
      // Keep headings adopted from another desktop when the last member moves.
      if (saved !== JSON.stringify(sections)) await save(sections)
      await assign([profile], target)
    })
  }
  const reorder = (index: number, delta: -1 | 1) =>
    perform(async () => {
      const next = sections.slice()
      const [section] = next.splice(index, 1)
      if (!section) return
      next.splice(index + delta, 0, section)
      await save(next)
    })
  const remove = (section: AgentSection) =>
    perform(async () => {
      // Delete the heading last. On a failed write the remaining members must
      // still be reachable under their original name so the user can retry.
      const next = sections.filter(s => s.id !== section.id)
      const cleared = await assign(members(section), null)
      await save(next)
      services.toasts.show({
        kind: 'info',
        message: t.t('plugins.hermesBots.sections.deleted', { name: section.name, count: cleared.length }),
        action: {
          label: t.t('plugins.hermesBots.sections.undo'),
          run: () =>
            void perform(async () => {
              await save(sections, JSON.stringify(next))
              // Use the revisions returned by the clear. An intervening move wins.
              await assign(cleared, section)
            }),
        },
      })
    })
  const create = (agent?: Profile) => {
    setError(null)
    setEditing({
      original: '',
      submit: async name => {
        const section = { id: 'sec-' + crypto.randomUUID(), name }
        await save([...sections, section])
        // A rejected assignment can be retried under the new heading.
        if (agent)
          await runAction(services, 'plugins.hermesBots.sections.moveTo', async () => {
            await assign([agent], section)
          })
      },
    })
  }
  const rename = (section: AgentSection) => {
    setError(null)
    setEditing({
      original: section.name,
      submit: async name => {
        const target = { ...section, name }
        await assign(
          members(section).filter(p => p.section?.name !== name),
          target,
        )
        await save(sections.map(s => (s.id === section.id ? target : s)))
      },
    })
  }
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const name = String(new FormData(event.currentTarget).get('name') ?? '').trim()
    if (!name || !editing || busy) return
    setBusy(true)
    try {
      await editing.submit(name)
      setEditing(null)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure))
    } finally {
      setBusy(false)
    }
  }
  const dialog = editing && (
    <DialogFrame
      open
      onOpenChange={open => !open && !busy && setEditing(null)}
      title={
        editing.original
          ? t.t('plugins.hermesBots.sections.renameTitle')
          : t.t('features.agentDirectory.sectionDialog.title')
      }
      {...(!editing.original && { description: t.t('features.agentDirectory.sectionDialog.helper') })}
    >
      <form className="agent-section-form" onSubmit={event => void submit(event)}>
        <label htmlFor={id}>{t.t('features.agentDirectory.sectionDialog.name')}</label>
        <input
          id={id}
          name="name"
          className="app-dialog-input"
          defaultValue={editing.original}
          required
          disabled={busy}
          pattern=".*\S.*"
        />
        {error && (
          <div className="app-dialog-error" role="alert">
            {error}
          </div>
        )}
        <div className="app-dialog-footer">
          <button
            type="button"
            className="app-dialog-button"
            disabled={busy}
            onClick={() => setEditing(null)}
          >
            {t.t('common.cancel')}
          </button>
          <button className="app-dialog-button" type="submit" data-variant="primary" disabled={busy}>
            {editing.original ? t.t('common.save') : t.t('features.agentDirectory.sectionDialog.create')}
          </button>
        </div>
      </form>
    </DialogFrame>
  )
  return { sections, create, move, busy, dialog, rename, reorder, remove }
}

export const SectionOptions = ({
  filing,
  section,
}: {
  readonly filing: ReturnType<typeof useAgentSections>
  readonly section: AgentSection
}) => {
  const { t } = useServices()
  const index = filing.sections.indexOf(section)
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger
        className="agent-directory-options"
        disabled={filing.busy}
        aria-label={t.t('plugins.hermesBots.sections.options', { name: section.name })}
      >
        <Codicon name="ellipsis" />
      </DropdownMenu.Trigger>
      <MenuSurface className="agent-section-menu" align="end">
        <MenuEntries
          entries={[
            {
              kind: 'item',
              key: 'rename',
              icon: 'edit',
              label: t.t('plugins.hermesBots.sections.rename'),
              onSelect: () => filing.rename(section),
            },
            {
              kind: 'item',
              key: 'up',
              icon: 'arrow-up',
              label: t.t('plugins.hermesBots.sections.moveUp'),
              disabled: index <= 0,
              onSelect: () => void filing.reorder(index, -1),
            },
            {
              kind: 'item',
              key: 'down',
              icon: 'arrow-down',
              label: t.t('plugins.hermesBots.sections.moveDown'),
              disabled: index >= filing.sections.length - 1,
              onSelect: () => void filing.reorder(index, 1),
            },
            {
              kind: 'item',
              key: 'delete',
              icon: 'trash',
              label: t.t('common.delete'),
              tone: 'danger',
              onSelect: () => void filing.remove(section),
            },
          ]}
        />
      </MenuSurface>
    </DropdownMenu.Root>
  )
}
