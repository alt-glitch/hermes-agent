/**
 * Main's approval mode menu from the status bar: Manual, Smart or Off for the window's agent, saved
 * to its `approvals.mode` (the trigger shows the mode the config holds).
 */

import { DropdownMenu } from 'radix-ui'
import type { ReactNode } from 'react'

import { useServices } from '../app/services'
import type { MessageKey } from '../i18n/types'
import { Codicon } from '../ui/icon'
import './menu.css'
import './approval-menu.css'

const MODE_ROWS = [
  { id: 'manual', label: 'shell.approvalMode.manual', description: 'shell.approvalMode.manualDescription' },
  { id: 'smart', label: 'shell.approvalMode.smart', description: 'shell.approvalMode.smartDescription' },
  { id: 'off', label: 'shell.approvalMode.off', description: 'shell.approvalMode.offDescription' },
] as const satisfies readonly { id: string; label: MessageKey; description: MessageKey }[]

export const ApprovalMenu = ({
  mode,
  className,
  children,
}: {
  readonly mode: string
  readonly className: string
  readonly children: ReactNode
}) => {
  const { t, settings, backends, config } = useServices()
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <button className={className} type="button">
          {children}
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content align="end" className="menu" collisionPadding={8} side="top" sideOffset={6}>
          <DropdownMenu.Label className="menu-heading">{t.t('shell.approvalMode.title')}</DropdownMenu.Label>
          <DropdownMenu.RadioGroup
            onValueChange={value => {
              const home = backends.home()
              void settings.write(home, 'approvals.mode', value).then(() => config.load(home))
            }}
            value={mode}
          >
            {MODE_ROWS.map(row => (
              <DropdownMenu.RadioItem className="menu-item" key={row.id} value={row.id}>
                <span className="menu-label">
                  {t.t(row.label)}
                  <span className="menu-description">{t.t(row.description)}</span>
                </span>
                {mode === row.id && <Codicon name="check" />}
              </DropdownMenu.RadioItem>
            ))}
          </DropdownMenu.RadioGroup>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  )
}
