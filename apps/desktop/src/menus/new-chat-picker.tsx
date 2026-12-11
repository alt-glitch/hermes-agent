/**
 * The portal's "New chat in" picker beside the New chat button: every agent (profile) on this
 * machine, the one on screen first, and a blank chat with the default agent. A pick is the act:
 * it starts the empty chat with that agent at once (main never holds a selection here).
 */

import { Select } from 'radix-ui'
import { useState, type RefObject } from 'react'

import { useServices } from '../app/services'
import { useCommands } from '../commands/commands'
import { useStore } from '../core/react'
import { NONE } from '../core/store'
import { Codicon } from '../ui/icon'
import './new-chat-picker.css'

const MACHINE = 'settings.gateway.webappHostTitle'
const BLANK = '\u0000blank'

export interface NewChatPickerProps {
  /** How an agent is named (the default profile is "Hermes"). */
  readonly agentName: (profile: string) => string
  /** The split button the list matches in width. */
  readonly anchor: RefObject<HTMLElement | null>
}

export const NewChatPicker = ({ agentName, anchor }: NewChatPickerProps) => {
  const { t, profiles, route: location, backends } = useServices()
  const { draftProfile, newChat } = useCommands()
  const names = useStore(profiles.state, state => state.value?.profiles ?? NONE).map(profile => profile.name)
  const route = useStore(location)
  const draft = useStore(draftProfile)
  const [width, setWidth] = useState<number | undefined>(undefined)
  const home = backends.home()
  const machine = t.t(MACHINE)
  const viewed = (route.kind === 'session' ? route.owner?.profile : draft) ?? home
  const ranked = [...names.filter(name => name === viewed), ...names.filter(name => name !== viewed)]
  const label = t.t('features.newSession.newSessionIn')
  return (
    <Select.Root
      onOpenChange={open => open && setWidth(anchor.current?.getBoundingClientRect().width)}
      onValueChange={value => newChat(value === BLANK ? null : value)}
      value=""
    >
      <Select.Trigger
        aria-label={`${label}: ${agentName(viewed)} · ${machine}`}
        className="portal-new-chat-target"
      >
        <span aria-hidden className="portal-agent-avatar portal-agent-avatar-small" data-agent={viewed} />
        <Codicon name="chevron-down" />
      </Select.Trigger>
      <Select.Portal>
        <Select.Content
          align="end"
          className="new-chat-picker"
          collisionPadding={8}
          position="popper"
          sideOffset={4}
          style={width === undefined ? undefined : { width }}
        >
          <Select.Viewport className="new-chat-picker-viewport">
            <Select.Group>
              <Select.Label className="new-chat-picker-label">{label}</Select.Label>
              {ranked.map(name => (
                <Select.Item
                  aria-label={`${agentName(name)} · ${machine}`}
                  aria-labelledby={undefined}
                  className="new-chat-option"
                  key={name}
                  textValue={agentName(name)}
                  value={name}
                >
                  <span className="new-chat-option-check" />
                  <Select.ItemText>
                    <span
                      aria-hidden
                      className="portal-agent-avatar new-chat-option-avatar"
                      data-agent={name}
                    />
                    <span className="new-chat-option-name">{agentName(name)}</span>
                    <span className="new-chat-option-meta">{machine}</span>
                  </Select.ItemText>
                </Select.Item>
              ))}
              <Select.Separator className="new-chat-picker-separator" />
              <Select.Item
                className="new-chat-option"
                textValue={t.t('features.newSession.blank')}
                value={BLANK}
              >
                <span className="new-chat-option-check" />
                <Select.ItemText>
                  <span aria-hidden className="new-chat-option-tile">
                    <Codicon name="circle-outline" />
                  </span>
                  <span className="new-chat-option-name">
                    {t.t('features.newSession.blank')}
                    <span className="new-chat-option-hint">{t.t('features.newSession.blankHint')}</span>
                  </span>
                </Select.ItemText>
              </Select.Item>
            </Select.Group>
          </Select.Viewport>
        </Select.Content>
      </Select.Portal>
    </Select.Root>
  )
}
