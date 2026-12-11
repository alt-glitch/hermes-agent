/**
 * F4 benchmark page: one long conversation drawn by a list technique and a Markdown technique,
 * chosen by the query (`?list=virtual|legend&md=streamdown|chunks`). Everything else (data, styles,
 * row markup, how the stream is fed) is shared, so a difference in the numbers is the technique's.
 *
 * - list=virtual: `@tanstack/react-virtual` (main's transcript list), measured rows, pinned to the end.
 * - list=legend: `@legendapp/list` (t3code's transcript list), recycled rows, `maintainScrollAtEnd`.
 * - list=window: main's transcript as it really runs (`thread/list.tsx`, `lib/render-weight.ts`): no
 *   virtualization; the tail of the conversation whose render weight (one unit per 512 characters,
 *   at least one per message) fits main's DOM budget of 600 units, at least 30 messages, is mounted
 *   whole, and "Show earlier" pages more in. Pinned to the end like the others.
 * - md=streamdown: `streamdown` (its block split, memo and tail repair) with `@streamdown/math`
 *   (KaTeX, single-dollar inline math as main sets it), as main's transcript runs it.
 * - md=chunks: t3code's block split, each block parsed by unified (remark gfm + math, rehype katex)
 *   and memoized on its text.
 * Code blocks: one shared card in both (shiki, lazy languages, a header with the language and Copy,
 * no line numbers: main's `lineNumbers={false}` and its own code card), so the Markdown pipeline is
 * the only difference.
 *
 * The page reports through `window.bench` (see run.ts).
 */

import { LegendList, type LegendListRef } from '@legendapp/list/react'
import { createMathPlugin } from '@streamdown/math'
import { useVirtualizer } from '@tanstack/react-virtual'
import { toJsxRuntime } from 'hast-util-to-jsx-runtime'
import { Fragment, memo, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'
import { createRoot } from 'react-dom/client'
import rehypeKatex from 'rehype-katex'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import remarkParse from 'remark-parse'
import remarkRehype from 'remark-rehype'
import { createHighlighter, type Highlighter } from 'shiki'
import { Streamdown } from 'streamdown'
import { unified } from 'unified'

import { splitMarkdownBlocks } from './t3-blocks'
import './styles.css'

interface Message {
  readonly id: string
  readonly role: 'user' | 'assistant'
  readonly text: string
}
interface Data {
  readonly messages: readonly Message[]
  readonly stream: string
}

const query = new URLSearchParams(location.search)
const listKind = query.get('list') === 'legend' ? 'legend' : query.get('list') === 'window' ? 'window' : 'virtual'
const mdKind = query.get('md') === 'chunks' ? 'chunks' : 'streamdown'

// ---- Markdown: t3code's chunks ---------------------------------------------------------------

const processor = unified().use(remarkParse).use(remarkGfm).use(remarkMath, { singleDollarTextMath: true }).use(remarkRehype).use(rehypeKatex)
let highlighter: Highlighter | null = null
const highlighterReady = createHighlighter({ themes: ['github-light', 'github-dark'], langs: [] }).then(h => {
  highlighter = h
})
const loading = new Map<string, Promise<void>>()

function CodeBlock({ lang, source }: { lang: string; source: string }) {
  const [, rerender] = useState(0)
  const h = highlighter
  const known = h !== null && h.getLoadedLanguages().includes(lang)
  useEffect(() => {
    if (known || lang === '') return
    let pending = loading.get(lang)
    if (pending === undefined) {
      pending = highlighterReady.then(() => highlighter?.loadLanguage(lang as never)).then(() => undefined, () => undefined)
      loading.set(lang, pending)
    }
    void pending.then(() => rerender(n => n + 1))
  }, [known, lang])
  const body =
    h === null || !known ? (
      <pre className="shiki">
        <code>{source}</code>
      </pre>
    ) : (
      (toJsxRuntime(h.codeToHast(source, { lang, themes: { light: 'github-light', dark: 'github-dark' } }), {
        Fragment,
        jsx,
        jsxs,
      }) as ReactNode)
    )
  return (
    <div className="not-prose my-3 overflow-hidden rounded-lg border border-neutral-200">
      <div className="flex items-center justify-between bg-neutral-50 px-3 py-1 text-xs text-neutral-500">
        <span>{lang}</span>
        <button type="button" className="rounded px-1.5 py-0.5 hover:bg-neutral-200">Copy</button>
      </div>
      <div className="text-[13px]">{body}</div>
    </div>
  )
}

const codeComponents = {
  pre: ({ children }: { children?: ReactNode }) => <>{children}</>,
  code: ({ className, children }: { className?: string; children?: ReactNode }) => {
    const lang = /language-([\w+-]+)/.exec(className ?? '')?.[1]
    if (lang === undefined) return <code className={className}>{children}</code>
    return <CodeBlock lang={lang} source={String(children).replace(/\n$/, '')} />
  },
}

function blockToReact(markdown: string): ReactNode {
  const tree = processor.runSync(processor.parse(markdown))
  return toJsxRuntime(tree, {
    Fragment,
    jsx,
    jsxs,
    components: codeComponents,
  })
}

const Block = memo(function Block({ markdown }: { markdown: string }) {
  return <>{blockToReact(markdown)}</>
})

const ChunkBody = memo(function ChunkBody({ text }: { text: string; live: boolean }) {
  const blocks = splitMarkdownBlocks(text) ?? [text]
  return (
    <>
      {blocks.map((block, index) => (
        <Block key={index} markdown={block} />
      ))}
    </>
  )
})

// ---- Markdown: streamdown (main) -------------------------------------------------------------

const plugins = { math: createMathPlugin({ singleDollarTextMath: true }) }
const streamdownComponents = { pre: codeComponents.pre, code: codeComponents.code }
const StreamdownBody = memo(function StreamdownBody({ text, live }: { text: string; live: boolean }) {
  return (
    <Streamdown plugins={plugins} components={streamdownComponents} parseIncompleteMarkdown={live} isAnimating={live} mode={live ? 'streaming' : 'static'}>
      {text}
    </Streamdown>
  )
})


const Body = mdKind === 'chunks' ? ChunkBody : StreamdownBody

// ---- Rows ------------------------------------------------------------------------------------

const Row = memo(function Row({ message, live, last }: { message: Message; live: boolean; last: boolean }) {
  return (
    <div className="px-6 py-3" data-last={last ? '' : undefined}>
      {message.role === 'user' ? (
        <div className="ml-auto max-w-[70%] rounded-2xl bg-neutral-100 px-4 py-2 text-sm">{message.text}</div>
      ) : (
        <div className="prose prose-sm max-w-none">
          <Body text={message.text} live={live} />
        </div>
      )}
    </div>
  )
})

// ---- Lists -----------------------------------------------------------------------------------

interface ListProps {
  readonly messages: readonly Message[]
  readonly liveId: string | null
}

function VirtualList({ messages, liveId }: ListProps) {
  const scroller = useRef<HTMLDivElement>(null)
  const virtualizer = useVirtualizer({
    count: messages.length,
    getScrollElement: () => scroller.current,
    estimateSize: () => 300,
    overscan: 4,
    getItemKey: index => messages[index]?.id ?? index,
  })
  const pinned = useRef(true)
  useLayoutEffect(() => {
    virtualizer.scrollToIndex(messages.length - 1, { align: 'end' })
  }, [])
  useLayoutEffect(() => {
    const el = scroller.current
    if (el !== null && pinned.current) el.scrollTop = el.scrollHeight
  })
  bench.scroller = () => scroller.current
  bench.pin = on => {
    pinned.current = on
  }
  return (
    <div ref={scroller} className="h-full overflow-y-auto" data-scroller="">
      <div style={{ height: virtualizer.getTotalSize(), position: 'relative' }}>
        {virtualizer.getVirtualItems().map(item => {
          const message = messages[item.index]
          if (message === undefined) return null
          return (
            <div
              key={item.key}
              data-index={item.index}
              ref={virtualizer.measureElement}
              style={{ position: 'absolute', top: 0, left: 0, width: '100%', transform: `translateY(${item.start}px)` }}
            >
              <Row message={message} live={message.id === liveId} last={item.index === messages.length - 1} />
            </div>
          )
        })}
      </div>
    </div>
  )
}

function LegendTranscript({ messages, liveId }: ListProps) {
  const ref = useRef<LegendListRef>(null)
  bench.scroller = () => document.querySelector<HTMLElement>('[data-scroller] > div') ?? document.querySelector('[data-scroller]')
  bench.pin = () => undefined
  return (
    <div className="h-full" data-scroller="">
      <LegendList
        ref={ref}
        data={messages}
        keyExtractor={m => m.id}
        estimatedItemSize={300}
        recycleItems
        maintainScrollAtEnd
        initialScrollIndex={messages.length - 1}
        style={{ height: '100%' }}
        renderItem={({ item, index }) => (
          <Row message={item} live={item.id === liveId} last={index === messages.length - 1} />
        )}
      />
    </div>
  )
}

/** Main's constants (`lib/render-weight.ts`, `thread/list.tsx`, `app/chat/transcript-window.ts`). */
const RENDER_WEIGHT_CHARS = 512
const RENDER_BUDGET = 600
const MIN_MESSAGES = 30

/** Where main's DOM budget cuts: the first index of the mounted tail. */
function tailStart(messages: readonly Message[]): number {
  let weight = 0
  let start = messages.length
  while (start > 0) {
    const next = Math.max(1, Math.ceil((messages[start - 1]?.text.length ?? 0) / RENDER_WEIGHT_CHARS))
    if (weight + next > RENDER_BUDGET && messages.length - start >= MIN_MESSAGES) break
    weight += next
    start -= 1
  }
  return start
}

function WindowList({ messages, liveId }: ListProps) {
  const scroller = useRef<HTMLDivElement>(null)
  const [extra, setExtra] = useState(0)
  const start = Math.max(0, tailStart(messages) - extra)
  const pinned = useRef(true)
  useLayoutEffect(() => {
    const el = scroller.current
    if (el !== null && pinned.current) el.scrollTop = el.scrollHeight
  })
  bench.scroller = () => scroller.current
  bench.pin = on => {
    pinned.current = on
  }
  return (
    <div ref={scroller} className="h-full overflow-y-auto" data-scroller="">
      {start > 0 && (
        <button className="mx-auto block py-2 text-xs" onClick={() => setExtra(n => n + 30)} type="button">
          Show earlier
        </button>
      )}
      {messages.slice(start).map((message, offset) => (
        <Row key={message.id} last={start + offset === messages.length - 1} live={message.id === liveId} message={message} />
      ))}
    </div>
  )
}

const List = listKind === 'legend' ? LegendTranscript : listKind === 'window' ? WindowList : VirtualList

// ---- The app and the bench hooks -------------------------------------------------------------

interface Bench {
  variant: string
  opened: Promise<number>
  scroller: () => HTMLElement | null
  pin: (on: boolean) => void
  stream: (opts: { chunk: number; everyMs: number }) => Promise<number>
}
declare global {
  interface Window {
    bench: Bench
  }
}
let markOpened: (ms: number) => void = () => undefined
const bench: Bench = {
  variant: `${listKind}+${mdKind}`,
  opened: new Promise<number>(resolve => {
    markOpened = resolve
  }),
  scroller: () => null,
  pin: () => undefined,
  stream: () => Promise.resolve(0),
}
window.bench = bench

function App({ data }: { data: Data }) {
  const [messages, setMessages] = useState<readonly Message[]>(data.messages)
  const [liveId, setLiveId] = useState<string | null>(null)
  useEffect(() => {
    // Opened: the newest row is in the document and on screen, two frames after the first commit.
    const check = () => {
      const last = document.querySelector('[data-last]')
      const rect = last?.getBoundingClientRect()
      if (rect !== undefined && rect.top < innerHeight && rect.bottom > 0) {
        requestAnimationFrame(() => requestAnimationFrame(() => markOpened(performance.now())))
      } else requestAnimationFrame(check)
    }
    requestAnimationFrame(check)
  }, [])
  bench.stream = ({ chunk, everyMs }) =>
    new Promise<number>(resolve => {
      const started = performance.now()
      const id = 'live'
      let at = 0
      setLiveId(id)
      setMessages(current => [...current, { id: 'live-u', role: 'user', text: 'One more, please.' }, { id, role: 'assistant', text: '' }])
      const timer = setInterval(() => {
        at = Math.min(data.stream.length, at + chunk)
        const text = data.stream.slice(0, at)
        setMessages(current => [...current.slice(0, -1), { id, role: 'assistant', text }])
        if (at >= data.stream.length) {
          clearInterval(timer)
          setLiveId(null)
          requestAnimationFrame(() => requestAnimationFrame(() => resolve(performance.now() - started)))
        }
      }, everyMs)
    })
  return (
    <div className="h-screen">
      <List messages={messages} liveId={liveId} />
    </div>
  )
}

const data: Data = await (await fetch('./convo.json')).json()
const rootElement = document.getElementById('root')
if (rootElement !== null) createRoot(rootElement).render(<App data={data} />)
