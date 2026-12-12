/** Submenus mount lazily. In particular, listing another profile's projects must leave the
 * active composer's project list alone. */
import type { Projects, Session } from '@hermes/wire'
import { DropdownMenu } from 'radix-ui'
import { useEffect, useMemo } from 'react'
import { useServices } from '../app/services'
import { owner } from '../core/ids'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { changeColor, override, SWATCHES } from '../sessions/appearance'
import { Codicon } from '../ui/icon'
import { projectAt } from '../workspace/state'
import { moveChat, runAction, type ChatRef } from './session-actions'

export const SessionColors = ({ chat }: { readonly chat: ChatRef }) => {
  const services = useServices()
  const ref = { owner: owner(services.backends.connection, chat.profile), sessionId: chat.session }
  const current = useStore(services.prefs, prefs => override(prefs, ref))
  const change = (color: string | null) =>
    void runAction(services, 'common.error', () =>
      services.writePrefs(changeColor(services.prefs.get(), ref, color)),
    )
  return (
    <DropdownMenu.RadioGroup value={current ?? ''} onValueChange={value => change(value || null)}>
      <div className="session-swatches">
        {SWATCHES.map(color => (
          <DropdownMenu.RadioItem
            key={color}
            value={color}
            aria-label={color}
            className="menu-item session-swatch"
            style={{ backgroundColor: color }}
          >
            <DropdownMenu.ItemIndicator>
              <Codicon name="check" />
            </DropdownMenu.ItemIndicator>
          </DropdownMenu.RadioItem>
        ))}
      </div>
      <DropdownMenu.RadioItem value="" className="menu-item">
        {services.t.t('sidebar.projects.noColor')}
        <DropdownMenu.ItemIndicator>
          <Codicon name="check" />
        </DropdownMenu.ItemIndicator>
      </DropdownMenu.RadioItem>
    </DropdownMenu.RadioGroup>
  )
}

export const SessionProjects = ({
  chat,
  row,
  create,
}: {
  readonly chat: ChatRef
  readonly row: Session
  readonly create: () => void
}) => {
  const services = useServices()
  const { t, backends } = services
  const resource = useMemo(
    () => createResource<Projects>(async profile => (await backends.client(profile)).call('projects.list')),
    [backends],
  )
  const state = useStore(resource.state)
  useEffect(() => {
    void resource.load(chat.profile)
  }, [resource, chat.profile])
  if (state.status === 'failed')
    return (
      <DropdownMenu.Item
        className="menu-item"
        onSelect={event => {
          event.preventDefault()
          void resource.load(chat.profile)
        }}
      >
        {t.t('common.retry')}
      </DropdownMenu.Item>
    )
  if (state.scope !== chat.profile || !state.value)
    return (
      <DropdownMenu.Item disabled className="menu-item">
        {t.t('sidebar.loading')}
      </DropdownMenu.Item>
    )
  const portal = t.shell === 'portal'
  const active = state.value.projects.filter(project => !project.archived)
  const folder = row.cwd ? projectAt(active, row.cwd)?.id : null
  const current = portal ? (row.project ?? folder) : folder
  const choices = portal ? active : active.filter(project => project.id !== current && project.primary_path)
  const move = (target: string, name: string | null) =>
    void moveChat(services, chat, { project: { expected: row.project, target } }, name)
  return (
    <>
      {choices.map(project => (
        <DropdownMenu.Item
          className="menu-item"
          key={project.id}
          onSelect={() => {
            if (portal) {
              if (project.id !== current) move(project.id, project.name)
            } else if (project.primary_path)
              void moveChat(services, chat, { cwd: project.primary_path }, project.name)
          }}
        >
          <Codicon className="menu-icon" name="folder" />
          <span className="menu-label" style={{ color: project.color ?? undefined }}>
            {project.name}
          </span>
          {current === project.id && <Codicon name="check" />}
        </DropdownMenu.Item>
      ))}
      {portal && current ? (
        <DropdownMenu.Item className="menu-item" onSelect={() => move('', null)}>
          <Codicon className="menu-icon" name="remove" />
          Remove from project
        </DropdownMenu.Item>
      ) : (
        !portal &&
        !choices.length && (
          <DropdownMenu.Item className="menu-item" disabled>
            {t.t('sidebar.projects.moveNoProjects')}
          </DropdownMenu.Item>
        )
      )}
      {portal && (
        <DropdownMenu.Item className="menu-item" onSelect={create}>
          <Codicon className="menu-icon" name="add" />
          New project…
        </DropdownMenu.Item>
      )}
    </>
  )
}
