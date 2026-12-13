import DOMPurify from 'dompurify'
import { useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from 'react'
import { useServices } from '../app/services'
import { Codicon } from '../ui/icon'
import { useGallery } from './gallery'
import { parseListings, type Listing } from './listings'
import './embeds.css'

/** An image (a picture, a Mermaid chart) draws as its own document with no scripts, and opens
 * in the gallery. */
export const Illustration = ({
  title,
  src,
  fallback,
  anchor,
}: {
  readonly title: string
  readonly src: string
  readonly anchor?: RefObject<HTMLButtonElement | null>
  readonly fallback: ReactNode
}) => {
  const { t } = useServices()
  const [error, failed] = useState(false)
  const own = useRef<HTMLButtonElement>(null)
  const trigger = anchor ?? own
  const gallery = useGallery()
  if (error) return fallback
  return (
    <>
      <button
        type="button"
        className="chat-illustration not-prose"
        ref={trigger}
        onClick={() => gallery.open({ images: [src], title, index: 0, returnTo: () => trigger.current })}
        aria-label={t.t('features.library.enlarge') + ' · ' + title}
      >
        <img src={src} alt={title} referrerPolicy="no-referrer" loading="lazy" onError={() => failed(true)} />
      </button>
      {gallery.dialog}
    </>
  )
}

const Photos = ({ images, address }: Listing) => {
  const { t } = useServices()
  const gallery = useGallery()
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
            onClick={event => {
              const trigger = event.currentTarget
              gallery.open({ images: live, title: address, index: i, returnTo: () => trigger })
            }}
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
      {gallery.dialog}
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
  const anchor = useRef<HTMLButtonElement>(null)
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
  return <Illustration anchor={anchor} key={src} src={src} title={title} fallback={fallback} />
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
  if (language !== 'svg') return fallback
  return <SvgFence code={code} />
}

/** DOMPurify's svg profile, as main's svg fence and svg artifact use it, plus two limits main lacks: no
 * <style> (inline, its rules would restyle the whole app) and no link outside the drawing itself (an
 * <image> or <use> pointing at a URL would fetch it as soon as the reply shows). A drawing that was an
 * isolated <img> before had neither power. */
const svgPurifier = DOMPurify()
svgPurifier.addHook('uponSanitizeAttribute', (_node, data) => {
  if (data.attrName !== 'href' && data.attrName !== 'xlink:href') return
  const target = data.attrValue.trim()
  if (!target.startsWith('#') && !/^data:image\/(png|jpe?g|gif|webp);/i.test(target)) data.keepAttr = false
})

export const sanitizeSvg = (markup: string): string =>
  svgPurifier.sanitize(markup, { USE_PROFILES: { svg: true, svgFilters: true }, FORBID_TAGS: ['style'] })

/** A ```svg fence drawn inline after DOMPurify's svg profile strips scripts, event handlers and
 * foreignObject, so agent-written markup cannot run (main's `embeds/svg-embed.tsx`); left-aligned
 * and capped on both axes so a large drawing scales down. */
export const SvgFence = ({ code }: { readonly code: string }) => {
  const clean = useMemo(() => sanitizeSvg(code), [code])
  if (!clean.trim()) return null
  return (
    <div
      className="my-2 [&_svg]:block [&_svg]:h-auto [&_svg]:max-h-[33dvh] [&_svg]:w-auto [&_svg]:max-w-full"
      data-slot="svg-fence"
      dangerouslySetInnerHTML={{ __html: clean }}
    />
  )
}
