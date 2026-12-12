import type { LinkPreview, LinkRef } from '@hermes/wire'
import { Tooltip } from 'radix-ui'
import { useEffect, useMemo, useRef, type MouseEventHandler, type ReactNode } from 'react'
import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
import { usePortalContainer } from '../ui/portal-container'
import { linkLabel } from './tracked-links'
import './tracked-link.css'

const names = {
  open: 'githubPrLink.stateOpen',
  merged: 'githubPrLink.stateMerged',
  closed: 'githubPrLink.stateClosed',
  draft: 'githubPrLink.stateDraft',
  triage: 'linearIssueLink.stateTriage',
  backlog: 'linearIssueLink.stateBacklog',
  unstarted: 'linearIssueLink.stateUnstarted',
  started: 'linearIssueLink.stateStarted',
  completed: 'linearIssueLink.stateCompleted',
  canceled: 'linearIssueLink.stateCanceled',
} as const
const known = (value: string): value is keyof typeof names => Object.hasOwn(names, value)
const glyphs: Record<keyof typeof names, string> = {
  open: 'git-pull-request',
  merged: 'git-merge',
  closed: 'git-pull-request-closed',
  draft: 'git-pull-request-draft',
  triage: 'question',
  backlog: 'circle-dotted',
  unstarted: 'issue-opened',
  started: 'circle-filled',
  completed: 'issue-closed',
  canceled: 'circle-slash',
}

const Status = ({ target, data }: { readonly target: LinkRef; readonly data: LinkPreview | null }) => {
  const { t } = useServices()
  const state = data?.state
  const name =
    state && known(state) ? glyphs[state] : target.provider === 'github' ? 'git-pull-request' : 'issues'
  return (
    <span
      className="tracked-state"
      data-status={state}
      style={data?.color ? { color: data.color } : undefined}
      aria-label={state && known(state) ? t.t(names[state]) : undefined}
      aria-hidden={!state}
      role="img"
    >
      <Codicon name={name} size="1em" />
    </span>
  )
}

const Card = ({ target, data }: { readonly target: LinkRef; readonly data: LinkPreview }) => {
  const { t } = useServices()
  const label = data.state_name || (known(data.state) ? t.t(names[data.state]) : data.state)
  const github = target.provider === 'github'
  const updated = Date.parse(data.updated_at)
  return (
    <section className="tracked-details" data-link-card={target.provider}>
      <div className="tracked-meta">
        <Status data={data} target={target} />
        {label}
        {github && data.private && (
          <span title={t.t('githubPrLink.privateRepo')}>
            <Codicon name="lock" />
          </span>
        )}
        <span>
          {target.scope}
          {github ? '#' : ' / '}
          {target.identifier}
        </span>
      </div>
      <strong>{data.title}</strong>
      {(data.head || data.base) && (
        <div className="tracked-meta">
          <Codicon name="git-branch" /> <code>{data.base}</code> ← <code>{data.head}</code>
        </div>
      )}
      {data.excerpt && <p>{data.excerpt}</p>}
      {github ? (
        <div className="tracked-meta">
          {data.changed_files !== null && (
            <span>
              <Codicon name="files" /> {data.changed_files}
            </span>
          )}
          {data.additions !== null && <span className="tracked-add">+{data.additions}</span>}
          {data.deletions !== null && <span className="tracked-remove">−{data.deletions}</span>}
        </div>
      ) : (
        <div className="tracked-meta">
          {data.priority && (
            <span>
              {t.t('linearIssueLink.priority')} {data.priority}
            </span>
          )}
          {data.team && <span>{data.team}</span>}
          {data.project && <span>{data.project}</span>}
          {Object.entries(data.labels).map(([name, color]) => (
            <span key={name} className="tracked-tag">
              <span style={{ color }}>●</span> {name}
            </span>
          ))}
        </div>
      )}
      {(data.person || Number.isFinite(updated)) && (
        <div className="tracked-meta">
          {data.person && (
            <span>
              {github ? '@' : t.t('linearIssueLink.assignee') + ' '}
              {data.person}
            </span>
          )}
          {Number.isFinite(updated) && (
            <time dateTime={data.updated_at}>{new Date(updated).toLocaleDateString()}</time>
          )}
        </div>
      )}
    </section>
  )
}

export const TrackedLink = ({
  target,
  href,
  label,
  children,
  onClick,
}: {
  readonly target: LinkRef
  readonly href: string
  readonly label: string
  readonly children: ReactNode
  readonly onClick: MouseEventHandler<HTMLAnchorElement>
}) => {
  const { markdown, backends, clock } = useServices()
  const profile = useChatProfile()
  const { provider, scope, identifier } = target
  const item = useMemo(
    () => markdown.links(backends, profile, { provider, scope, identifier }, clock),
    [markdown, backends, profile, provider, scope, identifier, clock],
  )
  const data = useStore(item.data)
  const anchor = useRef<HTMLAnchorElement>(null)
  const container = usePortalContainer()
  useEffect(() => {
    if (!anchor.current) return
    const observer = new IntersectionObserver(
      entries => {
        if (!entries.some(entry => entry.isIntersecting)) return
        observer.disconnect()
        item.fetch(false)
      },
      { rootMargin: '200px' },
    )
    observer.observe(anchor.current)
    return () => observer.disconnect()
  }, [item])
  return (
    <Tooltip.Provider delayDuration={240} skipDelayDuration={0}>
      <Tooltip.Root
        onOpenChange={open => {
          if (open) item.fetch(true)
        }}
      >
        <Tooltip.Trigger asChild>
          <a
            ref={anchor}
            href={href}
            onClick={onClick}
            data-tracked-link={target.provider}
            className="text-primary underline-offset-2 hover:underline"
          >
            <Status target={target} data={data} />
            {linkLabel(label, target) ?? children}
          </a>
        </Tooltip.Trigger>
        {data && (
          <Tooltip.Portal container={container}>
            <Tooltip.Content
              sideOffset={6}
              collisionPadding={8}
              align="start"
              className="z-50"
              aria-label={data.title}
            >
              <Card target={target} data={data} />
            </Tooltip.Content>
          </Tooltip.Portal>
        )}
      </Tooltip.Root>
    </Tooltip.Provider>
  )
}
