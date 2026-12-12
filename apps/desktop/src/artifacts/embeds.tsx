import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useServices } from '../app/services'
import { Codicon } from '../ui/icon'
import { Gallery } from './gallery'
import { parseListings, type Listing } from './listings'
import './embeds.css'

/** SVG is an image document with its own origin and no scripts. Never
 * insert agent-authored nodes into the application DOM. */
export const Illustration = ({
  title,
  src,
  fallback,
}: {
  readonly title: string
  readonly src: string
  readonly fallback: ReactNode
}) => {
  const { t } = useServices()
  const [error, failed] = useState(false)
  const [open, setOpen] = useState(false)
  if (error) return fallback
  return (
    <>
      <button
        type="button"
        className="chat-illustration not-prose"
        onClick={() => setOpen(true)}
        aria-label={t.t('features.library.enlarge') + ' · ' + title}
      >
        <img src={src} alt={title} referrerPolicy="no-referrer" loading="lazy" onError={() => failed(true)} />
      </button>
      {open && <Gallery images={[src]} title={title} index={0} select={at => setOpen(at !== null)} />}
    </>
  )
}

const Photos = ({ images, address }: Listing) => {
  const { t } = useServices()
  const [active, select] = useState<number | null>(null)
  const [failed, mark] = useState<readonly string[]>([])
  const live = images.filter(url => !failed.includes(url))
  const shown = live.slice(0, 3)
  if (!live.length) return null
  return (
    <>
      <div className="listing-photos" data-count={shown.length}>
        {shown.map((url, i) => (
          <button
            type="button"
            key={url}
            aria-label={
              t.t('features.library.enlarge') +
              ' · ' +
              t.t('features.library.position', { index: i + 1, total: live.length })
            }
            onClick={() => select(i)}
          >
            <img
              src={url}
              alt={address}
              onError={() => mark(all => [...all, url])}
              referrerPolicy="no-referrer"
              loading="lazy"
            />
            {i === 2 && live.length > 3 && <span>+{live.length - 3}</span>}
          </button>
        ))}
      </div>
      {active !== null && (
        <Gallery title={address} images={live} index={Math.min(active, live.length - 1)} select={select} />
      )}
    </>
  )
}

const ListingCard = (card: Listing) => {
  const { bridge, t, toasts } = useServices()
  const visit = async (url: string) => {
    if (!(await bridge.invoke('shell.openExternal', { url }).catch(() => false)))
      toasts.show({ kind: 'error', title: t.t('artifacts.openFailed'), message: url })
  }
  return (
    <article className="listing-card not-prose" data-slot="aui_listing-card">
      <Photos {...card} />
      <div>
        <header>
          <strong>{card.address}</strong>
          <strong>{card.price}</strong>
        </header>
        {card.details.length > 0 && <small>{card.details.join(' · ')}</small>}
        {card.note && <p>{card.note}</p>}
        {card.catches.length > 0 && (
          <small>
            <Codicon name="warning" /> {card.catches.join(' · ')}
          </small>
        )}
        {card.links.length > 0 && (
          <footer>
            {card.links.map(link => (
              <a
                href={link.url}
                key={link.url}
                onClick={event => {
                  event.preventDefault()
                  void visit(link.url)
                }}
              >
                {link.label} <Codicon name="link-external" />
              </a>
            ))}
          </footer>
        )}
      </div>
    </article>
  )
}

export const Diagram = ({ code, fallback }: { readonly code: string; readonly fallback: ReactNode }) => {
  const [svg, show] = useState('')
  useEffect(() => {
    let generation = 0
    let frame = 0
    const paint = () => {
      const current = ++generation
      cancelAnimationFrame(frame)
      const draw = async () => {
        const { drawDiagram } = await import('./diagram')
        if (current !== generation) return
        const graphic = await drawDiagram(code)
        if (current === generation) show(graphic)
      }
      frame = requestAnimationFrame(() => {
        void draw().catch(() => {
          if (current === generation) show('')
        })
      })
    }
    paint()
    const observer = new MutationObserver(paint)
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['class', 'data-shell', 'style'],
    })
    return () => {
      generation++
      cancelAnimationFrame(frame)
      observer.disconnect()
    }
  }, [code])
  if (!svg) return fallback
  const title = /<title>\s*([^<>]{1,100})\s*<\/title>/i.exec(svg)?.[1] ?? 'Mermaid'
  const src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg.toWellFormed())
  return <Illustration key={src} src={src} title={title} fallback={fallback} />
}

export const RichFence = ({
  code,
  language,
  fallback,
}: {
  readonly code: string
  readonly language: string
  readonly fallback: ReactNode
}) => {
  const listings = useMemo(() => (language === 'listing' ? parseListings(code) : []), [code, language])
  if (listings.length) return listings.map((card, index) => <ListingCard key={index} {...card} />)
  if (language === 'mermaid' || language === 'mmd')
    return <Diagram key={code} code={code} fallback={fallback} />
  if (language !== 'svg' || !/<svg[\s>]/i.test(code)) return fallback
  const graphic = code.replace(
    /<svg(?=[\s>])(?!(?:[^>]*)\bxmlns\s*=)/i,
    '<svg xmlns="http://www.w3.org/2000/svg"',
  )
  const title = /<title>\s*([^<>]{1,100})\s*<\/title>/i.exec(code)?.[1] ?? 'SVG'
  const src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(graphic.toWellFormed())
  return <Illustration key={src} src={src} title={title} fallback={fallback} />
}
