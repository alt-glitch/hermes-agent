import { newRequestId, parseId, type Group, type GroupMember, type GroupVersion } from '@hermes/wire'
import { useState } from 'react'
import { useServices } from '../app/services'
import { useCommands } from '../commands/commands'
import { useStore } from '../core/react'
import { NONE } from '../core/store'
import { profileLabel } from '../profiles/label'
import { AgentOrb } from '../ui/agent-orb'
import { Codicon } from '../ui/icon'

export const observed = ({ room_id, epoch, revision, latest }: Group): GroupVersion => ({
  room_id,
  epoch,
  revision,
  latest,
})

interface Edit {
  readonly group: Group
  close(): void
}

/** Edits keep the version that was shown when the user opened the form, even while the room polls. */
export const GroupEditor = ({ edit }: { readonly edit?: Edit }) => {
  const { profiles, backends, t, route } = useServices()
  const { bots } = useCommands()
  const people = useStore(profiles.state, s => s.value?.profiles ?? NONE)
  const [name, setName] = useState(edit?.group.name ?? '')
  const [members, setMembers] = useState<readonly GroupMember[]>(edit?.group.members ?? [])
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [request, setRequest] = useState(newRequestId)
  const [room] = useState(() => edit?.group.room_id ?? parseId('RoomId', crypto.randomUUID()))
  const save = async () => {
    if (saving || !room) return
    const before = route.get()
    setSaving(true)
    setError('')
    try {
      const client = await backends.client()
      if (edit)
        await client.call('groups.members.update', { observed: observed(edit.group), request, members })
      else await client.call('groups.create', { room_id: room, name, members })
      void bots.groups.load(backends.home())
      if (route.get() === before) {
        if (edit) edit.close()
        else bots.group(room)
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setSaving(false)
    }
  }
  return (
    <form
      className="group-editor"
      onSubmit={e => {
        e.preventDefault()
        void save()
      }}
    >
      <h2>{t.t(edit ? 'plugins.hermesBots.group.manageMembers' : 'plugins.hermesBots.group.newTitle')}</h2>
      {edit ? (
        <p>{t.t('plugins.hermesBots.group.manageMembersDesc', { max: 6, group: name })}</p>
      ) : (
        <label>
          {t.t('plugins.hermesBots.group.nameLabel')}
          <input
            name="name"
            placeholder={t.t('plugins.hermesBots.group.namePlaceholder')}
            required
            maxLength={200}
            value={name}
            disabled={saving}
            onChange={e => setName(e.target.value)}
          />
        </label>
      )}
      <fieldset disabled={saving} onChange={() => setRequest(newRequestId())}>
        <legend>Choose 2–6 agents</legend>
        {people.map(p => {
          const label = profileLabel(p)
          const selected = members.find(m => m.profile === p.name)
          const kept = edit?.group.members.find(m => m.profile === p.name)
          return (
            <div className="group-choice" key={p.name}>
              <label>
                <input
                  name="member"
                  type="checkbox"
                  value={p.name}
                  checked={!!selected}
                  disabled={!selected && members.length >= 6}
                  onChange={() =>
                    setMembers(
                      selected
                        ? members.filter(m => m !== selected)
                        : [...members, kept ?? { profile: p.name, handle: p.name, display_name: label }],
                    )
                  }
                />
                <AgentOrb className="group-orb" profile={p.name} />
                {label}
              </label>
              {selected && (
                <label>
                  @
                  <input
                    aria-label={'Handle for ' + label}
                    maxLength={128}
                    required
                    readOnly={!!kept}
                    value={selected.handle}
                    onChange={e =>
                      setMembers(members.map(m => (m === selected ? { ...m, handle: e.target.value } : m)))
                    }
                  />
                </label>
              )}
            </div>
          )
        })}
        {edit?.group.members
          .filter(m => !people.some(p => p.name === m.profile))
          .map(m => (
            <label className="group-choice" key={m.profile}>
              <input
                type="checkbox"
                checked={members.includes(m)}
                onChange={() =>
                  setMembers(members.includes(m) ? members.filter(other => other !== m) : [...members, m])
                }
              />
              @{m.handle} (unavailable)
            </label>
          ))}
        {!edit && (
          <button type="button" onClick={bots.startCreation}>
            <Codicon name="add" /> {t.t('plugins.hermesBots.bot.newTitle')}
          </button>
        )}
      </fieldset>
      {error && <p role="alert">{error}</p>}
      <button
        type="submit"
        className="group-primary"
        disabled={saving || members.length < 2 || members.length > 6 || !name.trim()}
      >
        {t.t(edit ? 'common.save' : 'plugins.hermesBots.group.createAction')}
      </button>
      {edit && (
        <button type="button" onClick={edit.close} disabled={saving}>
          {t.t('common.cancel')}
        </button>
      )}
    </form>
  )
}
