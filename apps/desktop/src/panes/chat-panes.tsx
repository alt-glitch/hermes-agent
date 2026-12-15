/** Each split has its own tab strip and active chat. */
import { ContextMenu } from 'radix-ui'
import { useEffect, useRef, type ReactNode } from 'react'
import { useCommands } from '../commands/commands'
import { ChatPane } from '../app/chat-profile'
import { useServices } from '../app/services'
import { hasPageView, PageHost } from '../app/pages'
import { placementOf } from '../app/routes'
import { NEW_SESSION_TITLE } from '../sessions/tab-title'
import { NewChat, OpenChat, type ComposerSlot } from '../conversation/chat-view'
import { useStore } from '../core/react'
import { DialogFrame } from '../menus/dialogs'
import { useTabTitle } from '../sessions/tab-title'
import { Codicon } from '../ui/icon'
import { TabOverflow } from './tab-overflow'
import type { Group, ChatTab } from './tabs'
import { leaves, type Split } from './split'
import { SplashCover, useSplashCovering } from '../onboarding/splash-layer'
import './chat-panes.css'

const TAB_DRAG = 'application/x-hermes-chat-tab'

const Tab = ({ tab, group }: { readonly tab: ChatTab; readonly group: Group }) => {
  const { t, workspace } = useServices()
  const { tabs } = workspace
  const { pinDrag } = useCommands()
  const title = useTabTitle(tab)
  const selected = group.selected === tab
  const button = useRef<HTMLDivElement>(null)
  const position = group.tabs.indexOf(tab)
  const right = group.tabs.slice(position + 1)
  useEffect(() => {
    const node = button.current
    if (!selected || !node?.parentElement) return
    const reveal = () => node.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    const observer = new ResizeObserver(reveal)
    observer.observe(node.parentElement)
    return () => observer.disconnect()
  }, [selected])
  return (
    <ContextMenu.Root>
      <ContextMenu.Trigger asChild>
        <div
          ref={button}
          aria-label={
            // main registers a draft's tab under the bare placeholder and only draws the live draft
            // title (session-tile.tsx tileTitle vs tabTitle).
            tab.route.kind === 'new-chat' ? NEW_SESSION_TITLE : title
          }
          title={title}
          aria-selected={selected}
          className="portal-tab"
          role="tab"
          tabIndex={selected ? 0 : -1}
          draggable
          onDragStart={event => {
            if (tab.route.kind === 'session')
              pinDrag.start(event, { profile: tab.profile, session: tab.route.session }, tab)
            event.dataTransfer.setData(TAB_DRAG, tab.key)
            event.dataTransfer.effectAllowed = 'move'
          }}
          onDrop={event => {
            if (!event.dataTransfer.types.includes(TAB_DRAG)) return
            event.preventDefault()
            event.stopPropagation()
            const rect = event.currentTarget.getBoundingClientRect()
            const before = event.clientX < (rect.left + rect.right) / 2 ? tab : group.tabs[position + 1]
            tabs.move(event.dataTransfer.getData(TAB_DRAG), group, before)
          }}
          onClick={() => tabs.select(tab)}
          onAuxClick={event => {
            if (event.button === 1) tabs.close([tab])
          }}
          onKeyDown={event => {
            if (event.target !== event.currentTarget) return
            if (event.key === 'Delete') tabs.close([tab])
            else if (event.key === 'Enter' || event.key === ' ') tabs.select(tab)
            else {
              const keys: Record<string, number> = {
                ArrowLeft: position - 1,
                ArrowRight: (position + 1) % group.tabs.length,
                Home: 0,
                End: -1,
              }
              const index = keys[event.key]
              if (index === undefined) return
              const next = group.tabs.at(index)
              if (next) {
                tabs.select(next)
                Array.from(
                  event.currentTarget.parentElement?.querySelectorAll<HTMLElement>('[role="tab"]') ?? [],
                )
                  .at(index)
                  ?.focus()
              }
            }
            event.preventDefault()
          }}
        >
          <span className="portal-tab-title">{title}</span>
          <button
            aria-label={t.t('common.close')}
            className="portal-tab-close"
            tabIndex={-1}
            type="button"
            onClick={event => {
              event.stopPropagation()
              tabs.close([tab])
            }}
          >
            <Codicon name="close" />
          </button>
        </div>
      </ContextMenu.Trigger>
      <ContextMenu.Portal>
        <ContextMenu.Content className="menu menu-panel" aria-label={t.t('zones.tabActions', { title })}>
          <ContextMenu.Item className="menu-item" onSelect={() => tabs.newTab(group)}>
            {t.t('zones.newSessionTab')}
          </ContextMenu.Item>
          <ContextMenu.Item className="menu-item" onSelect={() => tabs.split(group, 'columns', tab)}>
            <Codicon name="split-horizontal" />
            {t.t('sidebar.row.openInSplit')} · {t.t('zones.templateColumns')}
          </ContextMenu.Item>
          <ContextMenu.Item className="menu-item" onSelect={() => tabs.split(group, 'rows', tab)}>
            <Codicon name="split-vertical" />
            {t.t('sidebar.row.openInSplit')} · {t.t('zones.templateRows')}
          </ContextMenu.Item>
          <ContextMenu.Separator className="menu-separator" />
          <ContextMenu.Item className="menu-item" onSelect={() => tabs.close([tab])}>
            {t.t('keybinds.actions.view.closeTab')}
          </ContextMenu.Item>
          <ContextMenu.Item
            className="menu-item"
            disabled={group.tabs.length === 1}
            onSelect={() => tabs.close(group.tabs.filter(item => item !== tab))}
          >
            {t.t('zones.closeOthers')}
          </ContextMenu.Item>
          <ContextMenu.Item className="menu-item" disabled={!right.length} onSelect={() => tabs.close(right)}>
            {t.t('zones.closeToRight')}
          </ContextMenu.Item>
          <ContextMenu.Item className="menu-item" onSelect={() => tabs.close(group.tabs)}>
            {t.t('zones.closeAll')}
          </ContextMenu.Item>
          <ContextMenu.Item className="menu-item" onSelect={tabs.reopen}>
            {t.t('keybinds.actions.view.reopenTab')}
          </ContextMenu.Item>
        </ContextMenu.Content>
      </ContextMenu.Portal>
    </ContextMenu.Root>
  )
}

interface ShellProps {
  readonly composer: ComposerSlot
  readonly header?: (profile: string) => ReactNode
  readonly landing?: ReactNode
  readonly leading?: ReactNode
  readonly tools?: ReactNode
}

const Pane = ({
  group,
  focused,
  options,
}: {
  readonly group: Group
  readonly focused: boolean
  readonly options: ShellProps
}) => {
  const { workspace, route: location, backends } = useServices()
  const shown = useStore(workspace.layout.tabs)
  const strip = useRef<HTMLDivElement>(null)
  const route = useStore(location)
  const { tabs } = workspace
  const tab = group.selected
  const page =
    route.kind === 'page' && hasPageView(route.page) && placementOf(route.page) === 'chat' ? route : null
  const chat = !page && tab.route.kind === 'session'
  const focus = () => {
    if (!focused && !page) tabs.select(tab)
  }
  // The discovery splash covers the active pane's chat area; what it covers stays mounted, inert.
  const covered = useSplashCovering() && focused
  return (
    <div className="portal-stage" data-pane-active={focused}>
      <div className="portal-stage-bar" data-tabs={shown}>
        {options.leading}
        <div className="portal-tab-strip" ref={strip}>
          <div
            className="portal-tabs"
            role="tablist"
            onDragOver={event => {
              if (event.dataTransfer.types.includes(TAB_DRAG)) event.preventDefault()
            }}
            onDrop={event => {
              if (event.dataTransfer.types.includes(TAB_DRAG)) {
                event.preventDefault()
                tabs.move(event.dataTransfer.getData(TAB_DRAG), group)
              }
            }}
          >
            {shown && group.tabs.map(item => <Tab key={item.key} tab={item} group={group} />)}
          </div>
          {shown && <TabOverflow group={group} strip={strip} />}
          {/* main's portal conversation zone hides the strip's "+" (portal-conversation-header.tsx
              hideNewTab): a tab comes from Mod+T, the agent card's "+" or New chat's split. */}
        </div>
        {options.tools}
      </div>
      <div
        aria-hidden={covered || undefined}
        className={chat ? 'portal-stage-body portal-stage-chat' : 'portal-stage-body'}
        data-find-surface=""
        data-route-covered={covered || undefined}
        inert={covered || undefined}
        onPointerDownCapture={focus}
        onFocusCapture={focus}
      >
        {page ? (
          <PageHost route={page} />
        ) : (
          <ChatPane key={tab.key} value={tab}>
            {tab.route.kind === 'session' ? (
              <OpenChat
                composer={options.composer}
                header={options.header?.(tab.profile)}
                route={tab.route}
              />
            ) : (
              <NewChat
                composer={options.composer}
                profile={tab.profile === backends.home() ? null : tab.profile}
                landing={options.landing}
              />
            )}
          </ChatPane>
        )}
      </div>
      {covered && <SplashCover />}
    </div>
  )
}

interface TreeProps {
  readonly tree: Split
  readonly offset: number
  readonly pane: (index: number) => ReactNode
  readonly change: (next: Split) => void
}

const Tree = ({ tree, offset, pane, change }: TreeProps): ReactNode => {
  const { t } = useServices()
  if (!tree) return pane(offset)
  const columns = tree.axis === 'columns'
  const resize = (value: number) => change({ ...tree, share: Math.max(10, Math.min(90, Math.round(value))) })
  return (
    <div
      className="chat-split"
      data-axis={tree.axis}
      style={{
        [columns ? 'gridTemplateColumns' : 'gridTemplateRows']:
          tree.share + 'fr 1px ' + (100 - tree.share) + 'fr',
      }}
    >
      <Tree tree={tree.first} offset={offset} pane={pane} change={first => change({ ...tree, first })} />
      <div
        role="separator"
        aria-label={t.t('zones.resizePanes')}
        tabIndex={0}
        className="chat-split-edge"
        aria-orientation={columns ? 'vertical' : 'horizontal'}
        aria-valuemin={10}
        aria-valuemax={90}
        aria-valuenow={tree.share}
        onDoubleClick={() => resize(50)}
        onPointerDown={event => {
          if (event.button === 0) event.currentTarget.setPointerCapture(event.pointerId)
        }}
        onPointerMove={event => {
          if (!event.currentTarget.hasPointerCapture(event.pointerId)) return
          const box = event.currentTarget.parentElement?.getBoundingClientRect()
          if (box)
            resize(
              100 *
                (columns ? (event.clientX - box.left) / box.width : (event.clientY - box.top) / box.height),
            )
        }}
        onKeyDown={event => {
          const increase = columns ? 'ArrowRight' : 'ArrowDown'
          const decrease = columns ? 'ArrowLeft' : 'ArrowUp'
          if (event.key !== increase && event.key !== decrease) return
          event.preventDefault()
          resize(tree.share + (event.key === increase ? 5 : -5))
        }}
      />
      <Tree
        tree={tree.second}
        offset={offset + leaves(tree.first)}
        pane={pane}
        change={second => change({ ...tree, second })}
      />
    </div>
  )
}

export const ChatPanes = (options: ShellProps) => {
  const {
    workspace: { tabs, layout },
    t,
    route,
  } = useServices()
  const deck = useStore(tabs.state)
  const tree = useStore(layout.splits)
  const pending = useStore(tabs.confirming)
  const page = useStore(route, here => here.kind === 'page')
  return (
    <>
      <Tree
        tree={page ? null : tree}
        offset={0}
        change={layout.splits.set}
        pane={index => {
          const group = page ? deck.active : (deck.groups[index] ?? deck.active)
          return (
            <Pane
              group={group}
              options={{
                ...options,
                tools: index === 0 ? options.tools : null,
                leading: index === 0 ? options.leading : null,
              }}
              focused={deck.active === group}
            />
          )
        }}
      />
      <DialogFrame
        open={pending.length > 0}
        title={t.t('zones.closeRunningTitle')}
        description={t.t('zones.closeRunningBody')}
        onOpenChange={open => {
          if (!open) tabs.confirming.set([])
        }}
      >
        <div className="app-dialog-footer">
          <button className="app-dialog-button" type="button" onClick={() => tabs.confirming.set([])}>
            {t.t('common.cancel')}
          </button>
          <button
            className="app-dialog-button"
            data-variant="primary"
            type="button"
            onClick={() => tabs.close(pending, true)}
          >
            {t.t('zones.closeRunningConfirm')}
          </button>
        </div>
      </DialogFrame>
    </>
  )
}
