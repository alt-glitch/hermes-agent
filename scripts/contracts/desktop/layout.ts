// The layout of a rendered page: every visible element's box and the computed styles that decide its
// pixels, plus the page's custom properties and loaded fonts. `judge.ts inspect` writes one per
// capture (`<capture>.layout.json`); `inspect --diff` (layout-diff.ts) compares two.
//
// Collected after the capture's screenshot, read-only: the DOM is never written to. Roles and
// accessible names come from Chromium's accessibility tree (CDP), joined to elements by path.

import type { Page } from 'playwright-core'

export const LAYOUT_VERSION = 1

/** Computed styles that decide pixels. A property listed in STYLE_DEFAULTS is omitted when it has that
 *  value; `layout-diff.ts` reads an omitted property as its default. */
export const STYLE_PROPS = [
  'display',
  'font-family',
  'font-size',
  'font-weight',
  'font-style',
  'line-height',
  'letter-spacing',
  'color',
  'text-align',
  'text-transform',
  'text-decoration-line',
  'white-space',
  'background-color',
  'background-image',
  'border-width',
  'border-style',
  'border-color',
  'border-radius',
  'outline',
  'box-shadow',
  'padding',
  'margin',
  'gap',
  'flex-direction',
  'grid-auto-flow',
  'grid-template-columns',
  'opacity',
  'overflow',
  'transform',
  'filter',
  'backdrop-filter'
] as const

export const STYLE_DEFAULTS: Record<string, string> = {
  'backdrop-filter': 'none',
  'background-color': 'rgba(0, 0, 0, 0)',
  'background-image': 'none',
  'border-radius': '0px',
  'border-width': '0px',
  'box-shadow': 'none',
  filter: 'none',
  'font-style': 'normal',
  'font-weight': '400',
  gap: 'normal',
  'letter-spacing': 'normal',
  margin: '0px',
  opacity: '1',
  outline: 'none',
  overflow: 'visible',
  padding: '0px',
  'text-align': 'start',
  'text-decoration-line': 'none',
  'text-transform': 'none',
  transform: 'none',
  'white-space': 'normal'
}

/** Pseudo-elements also carry their size and placement, which have no client rect to read. */
export const PSEUDO_EXTRA_PROPS = ['content', 'position', 'top', 'right', 'bottom', 'left', 'width', 'height'] as const

export type Box = [x: number, y: number, w: number, h: number]

export interface PseudoLayout {
  style: Record<string, string>
}

export interface ElementLayout {
  /** Tag plus nth-of-type chain from <html>, e.g. `body/div[1]/main[1]/button[2]`. */
  path: string
  role?: string
  name?: string
  /** Own visible text: direct text nodes (or an input's value or placeholder), trimmed, at most 80 chars. */
  text?: string
  /** Border box in CSS px, rounded to 0.01. */
  box: Box
  style: Record<string, string>
  before?: PseudoLayout
  after?: PseudoLayout
  /** For a scrolled or scrollable container: scrollLeft, scrollTop, scrollWidth, scrollHeight. */
  scroll?: [number, number, number, number]
}

export interface ThemeContainer {
  path: string
  attributes: Record<string, string>
  /** Custom properties this container's rules set, where they differ from :root. */
  vars: Record<string, string>
}

export interface Layout {
  version: number
  scenario: string
  capture: string
  target: string
  route: string
  viewport: { width: number; height: number }
  rootVars: Record<string, string>
  themeContainers: ThemeContainer[]
  fonts: { face: string; status: string }[]
  elements: ElementLayout[]
}

type PageElement = Omit<ElementLayout, 'name' | 'role'>

interface PageLayout {
  rootVars: Record<string, string>
  themeContainers: ThemeContainer[]
  fonts: { face: string; status: string }[]
  elements: PageElement[]
  viewport: { width: number; height: number }
}

/** Runs in the page. Self-contained: Playwright sends it as source text. */
function readPage(config: {
  props: readonly string[]
  defaults: Record<string, string>
  pseudoProps: readonly string[]
}): PageLayout {
  const round = (value: number) => Math.round(value * 100) / 100
  // The judge serves on a fresh port each run: url() values are kept relative to the page origin.
  const origin = window.location.origin
  const clip = (raw: string, max: number) => {
    const value = raw.split(origin).join('')

    return value.length > max ? `${value.slice(0, max)}…` : value
  }
  const width = window.innerWidth
  const height = window.innerHeight

  const styleOf = (cs: CSSStyleDeclaration): Record<string, string> => {
    const out: Record<string, string> = {}
    const display = cs.getPropertyValue('display')

    for (const prop of config.props) {
      let value = cs.getPropertyValue(prop)

      if (prop === 'flex-direction' && !display.includes('flex')) continue
      if ((prop === 'grid-auto-flow' || prop === 'grid-template-columns') && !display.includes('grid')) continue
      if ((prop === 'border-style' || prop === 'border-color') && cs.getPropertyValue('border-width') === '0px') continue
      if (prop === 'outline' && cs.getPropertyValue('outline-style') === 'none') continue
      if (prop === 'background-image' || prop === 'grid-template-columns') value = clip(value, 160)
      else if (value.includes(origin)) value = clip(value, 400)
      if (config.defaults[prop] === value) continue
      out[prop] = value
    }

    return out
  }

  const pathOf = (el: Element): string => {
    const parts: string[] = []
    let node: Element | null = el

    while (node && node !== document.documentElement) {
      const parent: Element | null = node.parentElement
      const tag = node.localName
      const index = parent ? [...parent.children].filter(child => child.localName === tag).indexOf(node) + 1 : 1
      parts.unshift(`${tag}[${index}]`)
      node = parent
    }

    parts.unshift('html')

    return parts.join('/')
  }

  const ownText = (el: Element): string | undefined => {
    let text = ''

    if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
      text = el.value || el.placeholder
    } else {
      for (const child of el.childNodes) {
        if (child.nodeType === Node.TEXT_NODE) text += child.textContent ?? ''
      }
    }

    text = text.replace(/\s+/g, ' ').trim()

    return text ? clip(text, 80) : undefined
  }

  const pseudoOf = (el: Element, which: '::before' | '::after') => {
    const cs = getComputedStyle(el, which)
    const content = cs.getPropertyValue('content')

    if (content === 'none' || content === 'normal') return undefined

    const style = styleOf(cs)
    const painted =
      content !== '""' ||
      'background-color' in style ||
      'background-image' in style ||
      'border-width' in style ||
      'box-shadow' in style

    if (!painted) return undefined

    for (const prop of config.pseudoProps) {
      const value = cs.getPropertyValue(prop)
      if (value && value !== 'auto' && value !== 'static') style[prop] = clip(value, 160)
    }

    return { style }
  }

  const scrolls = (cs: CSSStyleDeclaration) =>
    /auto|scroll|overlay/.test(cs.getPropertyValue('overflow-x') + cs.getPropertyValue('overflow-y'))

  const elements: PageElement[] = []

  const walk = (el: Element, path: string, inScroller: boolean) => {
    const cs = getComputedStyle(el)

    if (cs.getPropertyValue('display') === 'none') return

    const rect = el.getBoundingClientRect()
    const inViewport = rect.right > 0 && rect.bottom > 0 && rect.left < width && rect.top < height
    const shown =
      rect.width > 0 &&
      rect.height > 0 &&
      cs.getPropertyValue('visibility') === 'visible' &&
      (inViewport || inScroller)

    if (shown) {
      const entry: PageElement = {
        box: [round(rect.x), round(rect.y), round(rect.width), round(rect.height)],
        path,
        style: styleOf(cs)
      }
      const text = ownText(el)
      const before = pseudoOf(el, '::before')
      const after = pseudoOf(el, '::after')

      if (text) entry.text = text
      if (before) entry.before = before
      if (after) entry.after = after
      if (scrolls(cs) && (el.scrollHeight > el.clientHeight || el.scrollWidth > el.clientWidth || el.scrollTop || el.scrollLeft)) {
        entry.scroll = [round(el.scrollLeft), round(el.scrollTop), el.scrollWidth, el.scrollHeight]
      }

      elements.push(entry)
    }

    const childScroller = inScroller || (scrolls(cs) && inViewport)
    const counts = new Map<string, number>()

    for (const child of el.children) {
      const n = (counts.get(child.localName) ?? 0) + 1
      counts.set(child.localName, n)
      walk(child, `${path}/${child.localName}[${n}]`, childScroller)
    }
  }

  walk(document.documentElement, 'html', false)

  // Custom properties: every name a stylesheet declares, resolved on :root; and the containers that
  // [data-*] rules restyle (themes, palettes), with the values they change.
  const declared = new Map<string, Set<string>>()
  const dataRules: { selector: string; names: string[] }[] = []
  const visit = (rules: CSSRuleList) => {
    for (const rule of rules) {
      if (rule instanceof CSSStyleRule) {
        const names = [...rule.style].filter(name => name.startsWith('--'))
        for (const name of names) declared.set(name, (declared.get(name) ?? new Set()).add(rule.selectorText))
        if (names.length && rule.selectorText.includes('[data-')) dataRules.push({ names, selector: rule.selectorText })
      }

      if ('cssRules' in rule && (rule as CSSGroupingRule).cssRules) visit((rule as CSSGroupingRule).cssRules)
    }
  }

  for (const sheet of document.styleSheets) {
    try {
      visit(sheet.cssRules)
    } catch {
      // A cross-origin sheet has no readable rules; the judge blocks those anyway.
    }
  }

  const rootStyle = getComputedStyle(document.documentElement)
  const rootVars: Record<string, string> = {}

  for (const name of [...declared.keys()].sort()) {
    const value = rootStyle.getPropertyValue(name).trim()
    // Whole values: they are read back as design tokens.
    if (value) rootVars[name] = value
  }

  const containers = new Map<Element, ThemeContainer>()

  for (const { names, selector } of dataRules) {
    let matched: Element[] = []

    try {
      matched = [...document.querySelectorAll(selector)].filter(el => el !== document.documentElement).slice(0, 5)
    } catch {
      continue
    }

    for (const el of matched) {
      const cs = getComputedStyle(el)
      const container = containers.get(el) ?? {
        attributes: Object.fromEntries([...el.attributes].filter(a => a.name.startsWith('data-')).map(a => [a.name, a.value])),
        path: pathOf(el),
        vars: {}
      }

      for (const name of names) {
        const value = cs.getPropertyValue(name).trim()
        if (value && value !== rootVars[name]) container.vars[name] = clip(value, 200)
      }

      if (Object.keys(container.vars).length) containers.set(el, container)
    }
  }

  const fonts = new Map<string, string>()

  for (const face of document.fonts) {
    fonts.set(`${face.family.replace(/^["']|["']$/g, '')} ${face.weight} ${face.style}`, face.status)
  }

  return {
    elements,
    fonts: [...fonts].map(([face, status]) => ({ face, status })).sort((a, b) => a.face.localeCompare(b.face)),
    rootVars,
    themeContainers: [...containers.values()],
    viewport: { height, width }
  }
}

interface CdpNode {
  nodeType: number
  localName: string
  backendNodeId: number
  children?: CdpNode[]
}

interface AxNode {
  ignored: boolean
  role?: { value: string }
  name?: { value: string }
  backendDOMNodeId?: number
}

/** Roles that say nothing a user meets: layout wrappers and text runs. */
const SILENT_ROLES = new Set(['generic', 'none', 'presentation', 'StaticText', 'InlineTextBox', 'LineBreak', 'RootWebArea'])

/** Role and accessible name per element path, from Chromium's accessibility tree. */
async function accessibility(page: Page): Promise<Map<string, { role?: string; name?: string }>> {
  const cdp = await page.context().newCDPSession(page)

  try {
    const { root } = (await cdp.send('DOM.getDocument', { depth: -1 })) as { root: CdpNode }
    const { nodes } = (await cdp.send('Accessibility.getFullAXTree')) as { nodes: AxNode[] }
    const paths = new Map<number, string>()
    const walk = (node: CdpNode, path: string) => {
      paths.set(node.backendNodeId, path)
      const counts = new Map<string, number>()

      for (const child of node.children ?? []) {
        if (child.nodeType !== 1) continue
        const n = (counts.get(child.localName) ?? 0) + 1
        counts.set(child.localName, n)
        walk(child, `${path}/${child.localName}[${n}]`)
      }
    }
    const html = root.children?.find(child => child.nodeType === 1)

    if (html) walk(html, 'html')

    const out = new Map<string, { role?: string; name?: string }>()

    for (const node of nodes) {
      const path = node.backendDOMNodeId === undefined ? undefined : paths.get(node.backendDOMNodeId)

      if (!path || node.ignored) continue

      const role = node.role?.value && !SILENT_ROLES.has(node.role.value) ? node.role.value : undefined
      const name = node.name?.value?.replace(/\s+/g, ' ').trim()

      if (role || name) out.set(path, { ...(role ? { role } : {}), ...(name ? { name: name.slice(0, 120) } : {}) })
    }

    return out
  } finally {
    await cdp.detach()
  }
}

export async function collectLayout(page: Page): Promise<Omit<Layout, 'capture' | 'route' | 'scenario' | 'target'>> {
  const read = await page.evaluate(readPage, {
    defaults: STYLE_DEFAULTS,
    props: STYLE_PROPS,
    pseudoProps: PSEUDO_EXTRA_PROPS
  })
  const ax = await accessibility(page)

  return {
    elements: read.elements.map(({ path, ...rest }) => ({ path, ...ax.get(path), ...rest })),
    fonts: read.fonts,
    rootVars: read.rootVars,
    themeContainers: read.themeContainers,
    version: LAYOUT_VERSION,
    viewport: read.viewport
  }
}
