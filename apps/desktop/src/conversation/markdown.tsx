/**
 * A reply's Markdown, drawn by `streamdown` as `main` draws it: GFM, single-dollar math through
 * KaTeX (memoized, `math.ts`), fenced code on `main`'s code card highlighted by shiki
 * (`highlighter.ts`), and while the reply streams, streamdown's block split (only the last block
 * re-parses on a delta) and its repair of the unfinished tail (an open fence or `**` still draws).
 * The element class lists are `main`'s (`components/assistant-ui/markdown-text.tsx`,
 * `components/chat/code-card.tsx`). Links open outside the app.
 */

import type { Element, ElementContent } from 'hast'
import { toText } from 'hast-util-to-text'
import {
  type ComponentProps,
  Component,
  memo,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ComponentType,
  type MouseEventHandler,
  type ReactNode,
} from 'react'
import { Streamdown, defaultRemarkPlugins, type Components } from 'streamdown'

import { useServices } from '../app/services'
import { useChatTab } from '../app/chat-profile'
import { renderDeliveries } from '../artifacts/media'
import { Illustration, RichFence } from '../artifacts/embeds'
import { EmbeddedLink } from '../media/embed'
import { ArtifactCard, AssistantMessage } from '../artifacts/card'
import { documentSource } from '../artifacts/documents'
import { ThreadSession } from './thread-session'
import { InPageScroll } from './in-page'
import { alertQuote, writtenNumbers } from './markdown-structure'
import { MarkdownHeading, MarkdownTable } from './markdown-table'
import { SessionLink } from './session-link'
import { referenceTarget, sessionReferences } from './references'
import { TrackedLink } from './tracked-link'
import { trackedLink } from './tracked-links'
import { cn } from '../ui/cn'
import { Codicon } from '../ui/icon'
import type { CodeHighlighter, Highlighted as HighlightedCode } from './highlighter'

const CONTAINER = cn(
  'prose w-full min-w-0 max-w-none overflow-hidden text-[length:var(--conversation-text-font-size)] leading-(--dt-line-height) text-foreground',
  'prose-p:leading-(--dt-line-height) prose-li:leading-(--dt-line-height)',
  'prose-headings:text-foreground prose-strong:text-foreground',
  // Typography's `pre` text is near-white for its dark slab; un-highlighted code here sits on a light card.
  'prose-pre:text-foreground',
  'prose-a:break-words prose-p:[overflow-wrap:anywhere]',
  'prose-li:marker:text-muted-foreground/70',
  'prose-code:rounded-[0.25rem] prose-code:px-[0.1875rem] prose-code:py-px prose-code:font-mono prose-code:text-[0.9em] prose-code:font-normal prose-code:before:content-none prose-code:after:content-none',
  '[&>*:first-child]:mt-0 [&>*:last-child]:mb-0 [&>*+*]:mt-(--paragraph-gap)',
)

/** A streaming reply's blocks skip layout and paint while out of view: a long reply grows at the
 * bottom, so every block was drawn once and keeps its size (`contain-intrinsic-size: auto`); the
 * reader scrolling up through it sees no jumps. Settled replies lay out whole as before. Halves the
 * main thread's time while a 200,000-character reply streams (stress.ts). */
const LIVE_CONTAINER = cn(
  CONTAINER,
  '[&>*]:[content-visibility:auto] [&>*]:[contain-intrinsic-size:auto_1.5rem]',
)

/** Past this a reply shows as plain text: parsing it would hold the window. `main`'s limit. */
const MAX_MARKDOWN_CHARS = 200_000

const isCode = (node: ElementContent): node is Element => node.type === 'element' && node.tagName === 'code'

/** A fence's language from its `language-*` class; `text` when it names none. */
const fenceLanguage = (code: Element): string => {
  const classes = code.properties['className']
  const names = Array.isArray(classes) ? classes.map(String) : []
  return names.map(name => /^language-(.+)$/.exec(name)?.[1]).find(name => name !== undefined) ?? 'text'
}

/** Plain code with the highlighted markup's geometry, so a grammar arriving changes colour, not layout. */
const PlainCode = ({ code }: { readonly code: string }) => (
  <pre className="shiki" style={{ backgroundColor: 'transparent', margin: 0 }}>
    <code className="block whitespace-pre">{code}</code>
  </pre>
)

export const Highlighted = ({
  code,
  language,
  highlighter,
}: {
  readonly code: string
  readonly language: string
  readonly highlighter: CodeHighlighter
}) => {
  // The highlighted tree is state, set when the grammar is in: shiki's readiness is not React state, so
  // reading it during render would be memoized away by the compiler.
  const [done, setDone] = useState<HighlightedCode | null>(() => highlighter.highlighted(code, language))
  useEffect(() => {
    let current = true
    void highlighter.load(language).then(() => {
      if (current) setDone(highlighter.highlighted(code, language))
      return undefined
    })
    return () => {
      current = false
    }
  }, [highlighter, code, language])
  if (done === null) return <PlainCode code={code} />
  return (
    <pre className="shiki" style={{ backgroundColor: 'transparent', margin: 0 }}>
      <code className="block whitespace-pre">
        {done.lines.map((line, i) => (
          <span className="line" key={i}>
            {line.map((run, j) => (
              <span key={j} style={run.style}>
                {run.text}
              </span>
            ))}
            {i < done.lines.length - 1 ? '\n' : null}
          </span>
        ))}
      </code>
    </pre>
  )
}

/** `main`'s code card: a tinted slab, no header; Copy shows on hover. Plain while the reply streams. */
const CodeCard = ({
  code,
  language,
  live,
  offset,
}: {
  readonly code: string
  readonly language: string
  readonly live: boolean
  readonly offset: number
}) => {
  const { t, bridge, markdown } = useServices()
  const chat = useContext(ThreadSession)
  const message = useContext(AssistantMessage)
  const source = useMemo(
    () => (message !== null ? documentSource(language, code) : null),
    [message, language, code],
  )
  if (chat && source && message)
    return <ArtifactCard chat={chat} message={message} source={source} live={live} offset={offset} />
  if (code.trim() === '') return null
  const label = t.t('assistant.tool.copyCode')
  const fallback = (
    <div
      className="group/code relative my-3 min-w-0 max-w-full overflow-hidden rounded-[0.625rem] bg-(--ui-bg-editor) text-[length:var(--conversation-tool-font-size)] text-muted-foreground"
      data-slot="code-card"
      data-streaming={live ? 'true' : undefined}
    >
      <button
        aria-label={label}
        className="absolute top-1.5 right-4 z-10 inline-flex h-5 items-center rounded-md px-1 opacity-0 transition-opacity group-hover/code:opacity-100 hover:bg-(--ui-bg-hover) focus-visible:opacity-100"
        onClick={() => bridge.send('clipboard.writeText', { text: code })}
        title={label}
        type="button"
      >
        <Codicon name="copy" />
      </button>
      <div
        className="font-mono text-[length:calc(0.7rem*var(--conversation-text-scale,1))] leading-relaxed text-foreground/90 [&_pre]:m-0 [&_pre]:overflow-x-auto [&_pre]:bg-transparent! [&_pre]:px-3 [&_pre]:py-2.5 [&_pre]:font-mono [&_pre]:leading-relaxed"
        data-slot="code-card-body"
      >
        {live ? (
          <PlainCode code={code} />
        ) : (
          <Highlighted code={code} highlighter={markdown.highlighter} language={language} />
        )}
      </div>
    </div>
  )
  if (!chat || !message || live) return fallback
  return <RichFence code={code} language={language.toLowerCase()} fallback={fallback} />
}

/**
 * A link within the reply (a footnote and its way back, `[x](#heading)`): it keeps the attributes
 * GFM gives it (main passes them through: the backref's "Back to reference 1", the ids the two ends
 * point at) and moves to its target in the reply. The app's own routes live in the location's hash,
 * so the browser's default jump is never taken.
 */
const InPageLink = ({ href, children, ...attributes }: ComponentProps<'a'> & { readonly href: string }) => {
  const move = useContext(InPageScroll)
  return (
    <a
      {...attributes}
      className="text-primary underline-offset-2 hover:underline"
      href={href}
      onClick={event => {
        event.preventDefault()
        const id = decodeURIComponent(href.slice(1))
        const scope = event.currentTarget.closest('.response-text, .markdown-preview') ?? document
        const target = [...scope.querySelectorAll<HTMLElement>('[id]')].find(element => element.id === id)
        if (target) move(target)
      }}
    >
      {children}
    </a>
  )
}

export const Link = ({
  href,
  children,
  label,
}: {
  readonly href: string | undefined
  readonly children?: ReactNode
  readonly label?: string | undefined
}) => {
  const { bridge, workspace, backends, t } = useServices()
  const tab = useChatTab()
  const canPreview = backends.connection === 'local' && !!href && /^https?:\/\//i.test(href)
  const open: MouseEventHandler<HTMLAnchorElement> = event => {
    event.preventDefault()
    if ((event.ctrlKey || event.metaKey) && canPreview && workspace.browser.preview(tab, href)) {
      workspace.tabs.select(tab)
      workspace.sidebar.set('browser')
      return
    }
    if (href !== undefined) void bridge.invoke('shell.openExternal', { url: href }).catch(() => false)
  }
  if (label && href) {
    const target = trackedLink(href)
    if (target)
      return (
        <TrackedLink target={target} href={href} label={label} onClick={open}>
          {children}
        </TrackedLink>
      )
  }
  return (
    <a
      className="text-primary underline-offset-2 hover:underline"
      title={canPreview ? t.t('preview.linkHint') : undefined}
      href={href}
      onClick={open}
    >
      {children}
    </a>
  )
}

const elementsOf = (live: boolean): Components => ({
  h1: ({ className, node: _node, ...props }) => (
    <h1 className={cn('my-1 font-semibold text-[1.25em] tracking-tight', className)} {...props} />
  ),
  h2: ({ className, node: _node, ...props }) => (
    <h2 className={cn('my-1 font-semibold text-[1.15em] tracking-tight', className)} {...props} />
  ),
  h3: ({ className, node: _node, ...props }) => (
    <h3 className={cn('my-1 font-semibold text-[1.075em]', className)} {...props} />
  ),
  h4: ({ className, node: _node, ...props }) => (
    <h4 className={cn('my-1 font-semibold text-[1em]', className)} {...props} />
  ),
  p: ({ className, node: _node, ...props }) => (
    <p className={cn('wrap-anywhere leading-(--dt-line-height)', className)} {...props} />
  ),
  a: ({ href, children, node: _node, ...rest }) =>
    href?.startsWith('#') ? (
      <InPageLink href={href} {...rest}>
        {children}
      </InPageLink>
    ) : (
      <Link href={href}>{children}</Link>
    ),
  inlineCode: ({ className, node: _node, ...props }) => <code className={className} dir="ltr" {...props} />,
  // `---` as quiet spacing, not a full-width rule.
  hr: () => <div aria-hidden className="my-3" />,
  blockquote: ({ className, node: _node, ...props }) =>
    alertQuote(props.children) ?? (
      <blockquote
        className={cn(
          'border-s-2 border-(--ui-stroke-tertiary) ps-3 text-muted-foreground italic',
          className,
        )}
        dir="auto"
        {...props}
      />
    ),
  ul: ({ className, node: _node, ...props }) => (
    <ul className={cn('my-1 gap-0', className)} dir="auto" {...props} />
  ),
  ol: ({ className, node: _node, ...props }) => (
    <ol className={cn('my-1 gap-0', className)} dir="auto" {...props} />
  ),
  li: ({ className, node: _node, ...props }) => (
    <li className={cn('leading-(--dt-line-height)', className)} {...props} />
  ),
  table: MarkdownTable,
  th: MarkdownHeading,
  thead: ({ className, node: _node, ...props }) => (
    <thead className={cn('m-0 bg-muted/35 text-muted-foreground', className)} {...props} />
  ),
  td: ({ className, node: _node, ...props }) => (
    <td
      className={cn(
        'px-2.5 py-1.5 align-top text-[length:var(--conversation-text-font-size)] leading-snug',
        className,
      )}
      {...props}
    />
  ),
  // A fence is `<pre><code class="language-x">`: the card replaces both, read from the tree.
  pre: ({ node }) => {
    const code = node?.children.find(isCode)
    if (code === undefined) return null
    const source = toText(code, { whitespace: 'pre' }).replace(/\n$/, '')
    return (
      <CodeCard
        code={source}
        language={fenceLanguage(code)}
        live={live}
        offset={node?.position?.start.offset ?? 0}
      />
    )
  },
})

// Two fixed tables, so streamdown's memo holds across renders: one while a reply streams, one after.
const LIVE = elementsOf(true)
const SETTLED = elementsOf(false)
const REMARK = [...Object.values(defaultRemarkPlugins), writtenNumbers]
const REPLY_REMARK = [...REMARK, sessionReferences]

/** Only assistant replies can resolve delivery links. The thread provides
 * the renderer so document previews can render Markdown independently. */
export const withDeliveries = (
  InlineDelivery: ComponentType<{ readonly href: string; readonly children?: ReactNode }>,
): Components => ({
  ...SETTLED,
  a: ({ href, children, node, ...rest }) => {
    const target = href && referenceTarget(href)
    if (target) return <SessionLink target={target} />
    if (href?.startsWith('#media:')) return <InlineDelivery href={href}>{children}</InlineDelivery>
    if (href?.startsWith('#'))
      return (
        <InPageLink href={href} {...rest}>
          {children}
        </InPageLink>
      )
    const link = (
      <Link href={href} label={node && toText(node)}>
        {children}
      </Link>
    )
    if (
      !href ||
      !node ||
      !/^https?:\/\//i.test(href) ||
      URL.parse(toText(node))?.href !== URL.parse(href)?.href
    )
      return link
    return <EmbeddedLink source={href} link={link} />
  },
  img: ({ src, alt }) => {
    if (typeof src !== 'string') return <span>{alt}</span>
    if (src.startsWith('#media:')) return <InlineDelivery href={src}>{alt}</InlineDelivery>
    if (!/^(?:https?:\/\/|data:image\/)/i.test(src)) return <span>{alt}</span>
    return <Illustration key={src} src={src} title={alt || 'Image'} fallback={<span>{alt}</span>} />
  },
})

/** The reply as plain text, when it is too long to parse or its Markdown cannot be drawn. */
const PlainReply = ({ text }: { readonly text: string }) => (
  <div className="w-full max-w-none overflow-hidden rounded-[0.625rem] border border-(--ui-stroke-tertiary) px-3 py-2.5 font-mono text-[0.7rem] leading-relaxed whitespace-pre-wrap text-foreground/90">
    {text}
  </div>
)

/** One reply's Markdown failing to draw shows that reply as text; the rest of the chat keeps drawing. */
class ReplyBoundary extends Component<
  { readonly text: string; readonly children: ReactNode },
  { readonly failed: boolean }
> {
  override state = { failed: false }
  static getDerivedStateFromError(): { failed: boolean } {
    return { failed: true }
  }
  override render(): ReactNode {
    return this.state.failed ? <PlainReply text={this.props.text} /> : this.props.children
  }
}

export const Markdown = memo(
  ({
    text,
    live,
    components,
  }: {
    readonly text: string
    readonly live: boolean
    readonly components?: Components
  }) => {
    const { markdown } = useServices()
    if (text.length > MAX_MARKDOWN_CHARS) return <PlainReply text={text} />
    return (
      <ReplyBoundary text={text}>
        <Streamdown
          className={live ? LIVE_CONTAINER : CONTAINER}
          components={live ? LIVE : (components ?? SETTLED)}
          controls={false}
          isAnimating={live}
          lineNumbers={false}
          mode={live ? 'streaming' : 'static'}
          parseIncompleteMarkdown={live}
          plugins={markdown.plugins}
          remarkPlugins={components && !live ? REPLY_REMARK : REMARK}
        >
          {components && !live ? renderDeliveries(text) : text}
        </Streamdown>
      </ReplyBoundary>
    )
  },
)

/** A foreign log is untrusted. No downloads, external links, artifacts or active code cards. */
const PREVIEW: Components = {
  ...SETTLED,
  a: ({ children }) => <span>{children}</span>,
  img: ({ alt }) => <span>{alt}</span>,
  pre: ({ children }) => <pre>{children}</pre>,
  code: ({ children }) => <code>{children}</code>,
}

export const PreviewMarkdown = memo(({ text }: { readonly text: string }) => {
  const { markdown } = useServices()
  return (
    <ReplyBoundary text={text}>
      <Streamdown
        className={CONTAINER}
        components={PREVIEW}
        controls={false}
        disallowedElements={['audio', 'video', 'source', 'iframe', 'embed', 'object']}
        mode="static"
        plugins={markdown.plugins}
        remarkPlugins={REMARK}
        skipHtml
      >
        {text}
      </Streamdown>
    </ReplyBoundary>
  )
})
