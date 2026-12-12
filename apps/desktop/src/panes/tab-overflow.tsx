import { Popover } from 'radix-ui'
import { useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { useServices } from '../app/services'
import { useTabTitle } from '../sessions/tab-title'
import { Command, CommandEmpty, CommandInput, CommandItem, CommandList } from '../ui/command'
import { Codicon } from '../ui/icon'
import { menuSurfaceClass } from '../ui/menu'
import type { ChatTab, Group } from './tabs'

const Result = ({
  tab,
  selected,
  dismiss,
}: {
  readonly tab: ChatTab
  readonly selected: boolean
  readonly dismiss: () => void
}) => {
  const { t, workspace } = useServices()
  const title = useTabTitle(tab)
  return (
    <CommandItem
      value={tab.key}
      keywords={[title]}
      aria-current={selected}
      onSelect={() => {
        dismiss()
        workspace.tabs.select(tab)
      }}
    >
      <span className="portal-tab-overflow-dot" aria-hidden />
      <span className="portal-tab-title">{title}</span>
      <button
        className="portal-tab-close"
        aria-label={t.t('common.close') + ' ' + title}
        type="button"
        tabIndex={-1}
        onMouseDown={event => event.preventDefault()}
        onClick={event => {
          event.stopPropagation()
          workspace.tabs.close([tab])
        }}
      >
        <Codicon name="close" />
      </button>
    </CommandItem>
  )
}

/** Portal offers a picker after five chats, or sooner in a narrow split.
 * Measure the whole strip so displaying the picker never changes the threshold. */
export const TabOverflow = ({
  group,
  strip,
}: {
  readonly group: Group
  readonly strip: RefObject<HTMLDivElement | null>
}) => {
  const [capacity, setCapacity] = useState(5)
  useLayoutEffect(() => {
    const node = strip.current
    if (!node) return
    const measure = () => {
      // The new-tab control occupies 32px. Tabs shrink to 100px before scrolling.
      const width = node.clientWidth - 32
      const reserve = group.tabs.length * 100 > width ? 56 : 0
      setCapacity(Math.max(1, Math.min(Math.floor((width - reserve) / 100), 5)))
    }
    const observer = new ResizeObserver(measure)
    observer.observe(node)
    return () => observer.disconnect()
  }, [strip, group.tabs.length])
  const hidden = group.tabs.length - capacity
  return hidden > 0 ? <Picker group={group} hidden={hidden} /> : null
}

const Picker = ({ group, hidden }: { readonly group: Group; readonly hidden: number }) => {
  const { t, workspace } = useServices()
  const [open, setOpen] = useState(false)
  const menu = useRef<HTMLDivElement>(null)
  const label = t.t('titlebar.search') + ' · ' + t.t('zones.tabCount', { count: group.tabs.length })
  return (
    <Popover.Root open={open} onOpenChange={setOpen}>
      <Popover.Trigger className="portal-tab-overflow-chip" aria-label={label} title={label} type="button">
        +{hidden}
        <Codicon name="chevron-down" />
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          ref={menu}
          onCloseAutoFocus={event => {
            // Radix defers returning focus to the trigger. Leave a reopened
            // search field alone if it has already mounted in the meantime.
            if (menu.current) event.preventDefault()
          }}
          align="end"
          aria-label={label}
          className={menuSurfaceClass + ' portal-tab-overflow-menu'}
          sideOffset={6}
        >
          <Command
            variant="menu"
            label={label}
            loop
            filter={(_value, query, titles) =>
              titles?.[0]?.toLowerCase().includes(query.trim().toLowerCase()) ? 1 : 0
            }
          >
            <CommandInput placeholder={label} />
            <CommandList>
              <CommandEmpty>{t.t('catalog.noResults')}</CommandEmpty>
              {group.tabs.map(tab => (
                <Result
                  key={tab.key}
                  tab={tab}
                  selected={group.selected === tab}
                  dismiss={() => setOpen(false)}
                />
              ))}
            </CommandList>
          </Command>
          <button
            className="portal-tab-close-all"
            type="button"
            onClick={() => {
              setOpen(false)
              workspace.tabs.close(group.tabs)
            }}
          >
            {t.t('zones.closeAll')}
          </button>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}
