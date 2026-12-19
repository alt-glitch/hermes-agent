/** The agent menu and the room editor change the same gateway roster.
 * Only legacy groups without a hosted room rely on profile.yaml membership. */
import { newRequestId, type Group, type Profile } from '@hermes/wire'
import { useEffect, useState } from 'react'
import { useServices } from '../app/services'
import { useCommands } from '../commands/commands'
import { useStore } from '../core/react'
import { NONE } from '../core/store'
import { DialogFrame } from '../menus/dialogs'
import { profileLabel } from '../profiles/label'
import { groupMember, observed } from './group-editor'
import './group.css'

export const AgentGroups = ({ agent, close }: { readonly agent: Profile; readonly close: () => void }) => {
  const { backends, profiles, t, navigate } = useServices()
  const { bots } = useCommands()
  const people = useStore(profiles.state, page => page.value?.profiles ?? NONE)
  const page = useStore(bots.groups.state)
  const rooms = page.value?.groups ?? NONE
  const hosted = new Set(rooms.map(group => group.name))
  const legacy = [...new Set(people.flatMap(person => person.groups))].filter(name => !hosted.has(name))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const home = backends.home()
  useEffect(() => {
    void bots.groups.load(home)
  }, [bots, home])
  const toggle = async (group: Group | string, join: boolean) => {
    if (saving || page.status !== 'ready') return
    setSaving(true)
    setError('')
    try {
      const client = await backends.client()
      if (typeof group === 'string') {
        const groups = join ? [...agent.groups, group] : agent.groups.filter(name => name !== group)
        await client.call('profiles.update', { name: agent.name, revision: agent.revision, groups })
      } else {
        const members = join
          ? [...group.members, groupMember(agent)]
          : group.members.filter(m => m.peer || m.profile !== agent.name)
        await client.call('groups.members.update', {
          observed: observed(group),
          request: newRequestId(),
          members,
        })
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      // An interrupted acknowledgement is ambiguous. Read the affected roster
      // before allowing another edit, including when the previous one failed.
      if (typeof group === 'string') await profiles.load(home)
      else await bots.groups.load(home)
      setSaving(false)
    }
  }
  const label = profileLabel(agent)
  return (
    <DialogFrame
      open
      title={t.t('plugins.hermesBots.group.manageTitle') + ' · ' + label}
      description={t.t('plugins.hermesBots.group.manageDesc')}
      onOpenChange={open => {
        if (!open && !saving) close()
      }}
    >
      <fieldset className="agent-memberships" disabled={saving || page.status !== 'ready'}>
        {rooms.map(group => {
          const checked = group.members.some(member => !member.peer && member.profile === agent.name)
          const limit = checked ? group.members.length <= 2 : group.members.length >= 6
          return (
            <label key={group.room_id}>
              <input
                type="checkbox"
                checked={checked}
                disabled={!group.local || limit}
                onChange={() => void toggle(group, !checked)}
              />
              <span>{group.name}</span>
              <small>{group.members.length}</small>
            </label>
          )
        })}
        {legacy.map(name => (
          <label key={'legacy:' + name}>
            <input
              type="checkbox"
              checked={agent.groups.includes(name)}
              onChange={event => void toggle(name, event.currentTarget.checked)}
            />
            <span>{name}</span>
          </label>
        ))}
      </fieldset>
      {rooms.length > 0 && (
        <p className="app-dialog-description">
          {t.t('plugins.hermesBots.group.memberSizeError', { max: 6 })}
        </p>
      )}
      {error && (
        <p role="alert" className="app-dialog-error">
          {error}
        </p>
      )}
      {page.status === 'failed' && (
        <button className="app-dialog-button" type="button" onClick={() => void bots.groups.load(home)}>
          {t.t('common.retry')}
        </button>
      )}
      <div className="app-dialog-footer">
        <button className="app-dialog-button" type="button" disabled={saving} onClick={close}>
          {t.t('common.close')}
        </button>
        <button
          className="app-dialog-button"
          data-variant="primary"
          type="button"
          disabled={saving}
          onClick={() => {
            close()
            navigate({ kind: 'page', page: 'groups', query: { member: agent.name } })
          }}
        >
          {t.t('plugins.hermesBots.group.newGroup')}
        </button>
      </div>
    </DialogFrame>
  )
}
