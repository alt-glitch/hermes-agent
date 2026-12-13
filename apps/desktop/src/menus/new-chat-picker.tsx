/**
 * The portal's "New chat in" picker beside the New chat button: every agent (profile) on this
 * machine, the one on screen first, and a blank chat with the default agent. A pick is the act:
 * it starts the empty chat with that agent at once (main never holds a selection here).
 */

import type { Profile } from '@hermes/wire'
import { Select } from 'radix-ui'
import { useRef, useState } from 'react'

import { useServices } from '../app/services'
import { startAgentChat } from '../commands/actions'
import { useCommands } from '../commands/commands'
import { useStore } from '../core/react'
import { rankAgents } from '../sessions/agent-list'
import { defaultAgent } from '../profiles/default'
import type { ProfileSession } from '../sessions/every-profile'
import { bindingsFrom, chordsOf, KEYBINDS_PREF, showChord } from '../settings/keymap'
import { buttonVariants } from '../ui/button'
import { cn } from '../ui/cn'
import { Codicon } from '../ui/icon'
import { PixelIcon } from '../ui/pixel-icon'
import { NewChatSource } from './new-chat-source'
import { KbdGroup } from '../ui/kbd'
import { AgentOrb } from '../ui/agent-orb'
import './new-chat-picker.css'

const BLANK = '\u0000blank'

interface NewChatPickerProps {
  readonly profiles: readonly Profile[]
  readonly machine: string
  readonly viewed: string
  readonly listed: ReadonlyMap<string, readonly ProfileSession[]>
  readonly now: number
}

export const NewChatPicker = (props: NewChatPickerProps) => {
  const { t, prefs, bridge, choice } = useServices()
  const saved = useStore(choice.state)
  const { context } = useCommands()
  const { profiles, machine, viewed } = props
  const anchor = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState<number | undefined>(undefined)
  const ranked = rankAgents(profiles, viewed, props.listed, props.now)
  const selected = ranked[0]
  const label = t.t('features.newSession.newSessionIn')
  const bindings = useStore(prefs, values => values[KEYBINDS_PREF])
  const shortcut = chordsOf('session.new', bindingsFrom(bindings))[0]
  const keys = shortcut && showChord(shortcut, bridge.boot.platform)
  const pick = (value: string) => {
    const target =
      value === BLANK ? defaultAgent(profiles, saved) : profiles.find(item => item.name === value)
    if (target) startAgentChat(context, target.name)
  }
  return (
    <div className="portal-new-session" data-slot="new-session-split" ref={anchor}>
      <NewChatSource profile={selected?.name ?? viewed}>
        <PixelIcon className="portal-new-session-icon" name="message" />
        <span className="portal-new-session-label">{t.t('sidebar.nav.new-session')}</span>
        {keys?.length ? (
          <KbdGroup
            aria-hidden
            className="portal-kbd"
            data-slot="new-session-shortcut"
            keys={keys}
            size="sm"
            title={keys.join('+')}
          />
        ) : null}
      </NewChatSource>
      {selected && ranked.length > 1 && (
        <Select.Root
          onOpenChange={open => open && setWidth(anchor.current?.getBoundingClientRect().width)}
          onValueChange={pick}
          value=""
        >
          <Select.Trigger
            aria-label={`${label}: ${selected.label} · ${machine}`}
            className={cn(buttonVariants({ variant: 'ghost' }), 'portal-new-session-picker')}
          >
            <AgentOrb className="size-5" profile={selected.name} />
            <PixelIcon className="portal-section-chevron" name="chevron-down" />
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
                  {ranked.map(({ name, label: display }) => (
                    <Select.Item
                      aria-label={`${display} · ${machine}`}
                      aria-labelledby={undefined}
                      className="new-chat-option"
                      key={name}
                      title={`${display} · ${machine}`}
                      textValue={display}
                      value={name}
                    >
                      <span className="new-chat-option-check" />
                      <Select.ItemText>
                        <AgentOrb className="portal-agent-avatar new-chat-option-avatar" profile={name} />
                        <span className="new-chat-option-name">{display}</span>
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
      )}
    </div>
  )
}
