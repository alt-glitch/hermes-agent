import katex from 'katex'
import type { MathResolver } from 'pele'

const tokens = {
  bg: 'background',
  fg: 'foreground',
  muted: 'muted-foreground',
  line: 'muted-foreground',
  surface: 'muted',
  'surface-alt': 'card',
  border: 'muted-foreground',
  accent: 'primary',
  critical: 'destructive',
}

/** An SVG viewed through an img cannot inherit the chat's CSS. Pass only
 * known palette values and the current fonts to the drawing engine. */
const appearance = () => {
  const root = getComputedStyle(document.documentElement)
  const read = (name: string) => root.getPropertyValue('--dt-' + name).trim()
  const palette = Object.entries(tokens)
    .map(([key, name]) => {
      const value = read(name)
      return CSS.supports('color', value) && !/[<>&"']/.test(value) ? '--pele-' + key + ':' + value + ';' : ''
    })
    .join('')
  return {
    palette,
    fontFamily: read('font-sans') || 'sans-serif',
    fontFamilyMono: read('font-mono') || 'monospace',
  }
}

/** Measure native MathML outside app typography at the diagram's own scale.
 * A formula KaTeX rejects remains a plain label. */
const math: MathResolver = (source, size) => {
  const host = document.createElement('div')
  host.style.cssText = 'position:absolute;visibility:hidden;pointer-events:none'
  const label = document.createElement('span')
  label.style.cssText = 'display:inline-block;line-height:normal;white-space:nowrap;font-size:' + size + 'px'
  host.attachShadow({ mode: 'closed' }).append(label)
  try {
    katex.render(source, label, {
      output: 'mathml',
      displayMode: true,
      trust: false,
      strict: 'ignore',
      maxSize: 30,
      throwOnError: true,
    })
    const formula = label.querySelector('math')
    if (!formula) return null
    label.replaceChildren(formula)
    document.body.append(host)
    const { width, height } = label.getBoundingClientRect()
    const zoom = label.currentCSSZoom || 1
    return {
      html: new XMLSerializer().serializeToString(formula),
      width: Math.ceil(width / zoom),
      height: Math.ceil(height / zoom),
    }
  } catch {
    return null
  } finally {
    host.remove()
  }
}

const diagrams = new Map<string, Promise<string>>()

/** Pele loads only the grammar the message needs. Multiple appearances of
 * one diagram share a draw. A broken chunk or parse can be retried. */
export const drawDiagram = (text: string) => {
  const { palette, fontFamily, fontFamilyMono } = appearance()
  const key = JSON.stringify([palette, fontFamily, fontFamilyMono, text])
  const existing = diagrams.get(key)
  if (existing) {
    diagrams.delete(key)
    diagrams.set(key, existing)
    return existing
  }
  const draw = async () => {
    const { renderAsync } = await import('pele/lazy')
    const { svg } = await renderAsync(text, { fontFamily, fontFamilyMono, links: false, images: false, math })
    return svg.replace(/^<svg\b[^>]*?\sstyle="/, start => start + palette)
  }
  const image = draw()
  diagrams.set(key, image)
  if (diagrams.size > 32) {
    const oldest = diagrams.keys().next().value
    if (oldest !== undefined) diagrams.delete(oldest)
  }
  void image.catch(() => {
    if (diagrams.get(key) === image) diagrams.delete(key)
  })
  return image
}
