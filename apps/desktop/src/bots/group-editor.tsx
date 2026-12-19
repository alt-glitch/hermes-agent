import {
  newRequestId,
  parseId,
  type Group,
  type GroupMember,
  type GroupVersion,
  type Profile,
} from '@hermes/wire'
import { useEffect, useMemo, useState } from 'react'
import { useServices } from '../app/services'
import { useCommands } from '../commands/commands'
import { useStore } from '../core/react'
import { NONE } from '../core/store'
import { profileLabel } from '../profiles/label'
import { AgentOrb } from '../ui/agent-orb'
import { Codicon } from '../ui/icon'
import { memberId } from './group-history'
import { peerCandidates, peerMember, seatPeers, type PeerCandidate } from './group-peers'
import { windowRelayHost } from './relay-host'
import type { Translator } from '../i18n/load'

export const observed = ({ room_id, epoch, revision, latest }: Group): GroupVersion => ({
  room_id,
  epoch,
  revision,
  latest,
})

export const groupMember = (agent: Profile): GroupMember => ({
  profile: agent.name,
  handle: agent.name,
  display_name: profileLabel(agent),
})

const peerLabel = (candidate: PeerCandidate) => `${candidate.label} (${candidate.connectionLabel})`

/** Why another computer's gateway cannot lend its agent yet, in main's words (canonical-group-locales). */
const setupText = (t: Translator, candidate: PeerCandidate) => {
  const reason = candidate.link.enabled ? null : candidate.link.reason
  const why =
    reason === 'api_server_required'
      ? t.t('plugins.hermesBots.canonical.peerSetupApiServer')
      : reason === 'gateway_roomlink_secret_unavailable'
        ? t.t('plugins.hermesBots.canonical.peerSetupRoomKey')
        : reason === 'execution_policy_unsupported'
          ? t.t('plugins.hermesBots.canonical.peerSetupApprovals')
          : reason === 'endpoint_required'
            ? t.t('plugins.hermesBots.canonical.peerSetupAddress')
            : t.t('plugins.hermesBots.canonical.peerSetupGeneric')
  return t.t('plugins.hermesBots.canonical.peerTargetSetup', {
    connection: candidate.connectionLabel,
    reason: why,
  })
}

interface Edit {
  readonly group: Group
  close(): void
}

/** Edits keep the version that was shown when the user opened the form, even while the room polls. */
export const GroupEditor = ({
  edit,
  seed,
}: {
  readonly edit?: Edit
  readonly seed?: Profile | undefined
}) => {
  const { profiles, backends, bridge, t, route, toasts } = useServices()
  const { bots } = useCommands()
  const people = useStore(profiles.state, s => s.value?.profiles ?? NONE)
  const [name, setName] = useState(edit?.group.name ?? '')
  const [members, setMembers] = useState<readonly GroupMember[]>(
    () => edit?.group.members ?? (seed ? [groupMember(seed)] : []),
  )
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [request, setRequest] = useState(newRequestId)
  const [room] = useState(() => edit?.group.room_id ?? parseId('RoomId', crypto.randomUUID()))
  // Agents on the other saved connections: a new group can seat them through their own gateways.
  const sockets = useMemo(() => windowRelayHost(bridge, backends), [bridge, backends])
  useEffect(() => () => sockets.close(), [sockets])
  const [elsewhere, setElsewhere] = useState<readonly PeerCandidate[]>(NONE)
  useEffect(() => {
    if (edit) return
    let live = true
    void (async () => {
      const found = await peerCandidates(sockets, backends.connection)
      if (live) setElsewhere(found)
    })()
    return () => {
      live = false
    }
  }, [edit, sockets, backends])
  const save = async () => {
    if (saving || !room) return
    const before = route.get()
    setSaving(true)
    setError('')
    try {
      const client = await backends.client()
      if (edit)
        await client.call('groups.members.update', { observed: observed(edit.group), request, members })
      else {
        const group = await client.call('groups.create', { room_id: room, name, members })
        // The group exists either way; a member another computer could not seat yet is named, never silent.
        const unjoined = await seatPeers(sockets, client, group, elsewhere)
        if (unjoined.length)
          toasts.show({
            kind: 'warning',
            message: t.t('plugins.hermesBots.canonical.createdNotJoined', {
              names: unjoined.map(({ member, reason }) => `@${member.handle} (${reason})`).join(', '),
            }),
          })
      }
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
          const selected = members.find(m => !m.peer && m.profile === p.name)
          const kept = edit?.group.members.find(m => !m.peer && m.profile === p.name)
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
                      selected ? members.filter(m => m !== selected) : [...members, kept ?? groupMember(p)],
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
          .filter(m => m.peer)
          .map(m => (
            // Seated from another computer when the group was made: it stays (main: peers join only at creation).
            <label className="group-choice" key={memberId(m)}>
              <input type="checkbox" checked disabled />
              <AgentOrb className="group-orb" profile={m.profile} />@{m.handle} (on another computer)
            </label>
          ))}
        {edit?.group.members
          .filter(m => !m.peer && !people.some(p => p.name === m.profile))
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
        {!edit &&
          elsewhere.map(candidate => {
            const key = `${candidate.connection}/${candidate.profile}`
            const chosen = members.find(
              m =>
                m.profile === candidate.profile &&
                candidate.link.enabled &&
                m.peer?.installation_id === candidate.link.installation_id,
            )
            const seat = chosen ?? peerMember(candidate, new Set(members.map(m => m.handle.toLowerCase())))
            return (
              <div className="group-choice group-peer" key={key}>
                <label>
                  <input
                    name="peer"
                    type="checkbox"
                    value={key}
                    checked={!!chosen}
                    disabled={!seat || (!chosen && members.length >= 6)}
                    onChange={() =>
                      setMembers(
                        chosen ? members.filter(m => m !== chosen) : seat ? [...members, seat] : members,
                      )
                    }
                  />
                  <AgentOrb className="group-orb" profile={candidate.profile} />
                  {peerLabel(candidate)}
                </label>
                {!candidate.link.enabled && <small>{setupText(t, candidate)}</small>}
              </div>
            )
          })}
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

export const GroupPreferences = ({ group, close }: Edit) => {
  const { backends } = useServices()
  const [values, setValues] = useState(group.settings)
  const [request, setRequest] = useState(newRequestId)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const bytes = new TextEncoder().encode(values.notes.trim()).length
  const save = async () => {
    setSaving(true)
    setError('')
    try {
      const client = await backends.client()
      await client.call('groups.configure', { observed: observed(group), request, settings: values })
      close()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
      setSaving(false)
    }
  }
  return (
    <form
      className="group-editor group-preferences"
      onChange={() => setRequest(newRequestId())}
      onSubmit={event => {
        event.preventDefault()
        if (!saving) void save()
      }}
    >
      <h2>{group.name} · Group settings</h2>
      <label>
        Purpose
        <input
          name="purpose"
          value={values.purpose}
          disabled={saving}
          onChange={event => setValues({ ...values, purpose: event.target.value })}
        />
      </label>
      <label>
        Shared notes
        <textarea
          rows={5}
          name="notes"
          aria-describedby="notes-limit"
          value={values.notes}
          disabled={saving}
          onChange={event => setValues({ ...values, notes: event.target.value })}
        />
        <small id="notes-limit">Every member sees these notes. {bytes} / 4096 bytes</small>
      </label>
      <label>
        Who answers when nobody is mentioned?
        <select
          name="routing"
          value={values.routing}
          disabled={saving}
          onChange={event => {
            const routing = event.target.value
            if (routing === 'lead' || routing === 'auto' || routing === 'everyone')
              setValues({ ...values, routing })
          }}
        >
          <option value="everyone">Everyone</option>
          <option value="lead">Let a lead agent choose</option>
          <option value="auto">Choose automatically</option>
        </select>
      </label>
      {values.routing === 'lead' && (
        <label>
          Lead agent
          <select
            name="lead"
            required
            value={values.lead_member_id}
            disabled={saving}
            onChange={event => setValues({ ...values, lead_member_id: event.target.value })}
          >
            <option value="">Choose an agent</option>
            {group.members.map(member => (
              <option key={memberId(member)} value={memberId(member)}>
                @{member.handle}
              </option>
            ))}
          </select>
          <small>If the lead cannot choose, only the lead answers.</small>
        </label>
      )}
      {values.routing === 'auto' && (
        <p>
          The hosting profile asks its routing model to choose members. If it cannot decide, everyone answers.
        </p>
      )}
      {error && <div role="alert">{error}</div>}
      <div className="group-settings-actions">
        <button type="button" disabled={saving} onClick={close}>
          Cancel
        </button>
        <button type="submit" className="group-primary" disabled={saving || bytes > 4096}>
          {saving ? 'Saving…' : 'Save settings'}
        </button>
      </div>
    </form>
  )
}
