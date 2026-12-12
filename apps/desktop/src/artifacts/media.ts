/** Convert a completed assistant delivery to the same link old transcripts
 * already store. Fenced and inline examples keep their original text. */
const tag = /`[^`\n]*`|(?<![\w#])MEDIA:[ \t]*(?:"([^"\n]+)"|'([^'\n]+)'|`([^`\n]+)`|([^\s"`<>]+))/g
const pathStart = /^(?:\/|~[\\/]|\.\.?[\\/]|[A-Za-z]:[\\/]|https?:\/\/|file:\/\/|\\\\)/
const reference =
  /`[^`\n]*`|(?<![!\\])\[([^\]\n]{1,1024})\]\(((?:\/(?![\\/])|[.~][\\/]|[A-Za-z]:[\\/]|file:\/\/\/)[^\s)<>]+)\)/g
const whole =
  /^([ \t]*)MEDIA:[ \t]*((?:\/|~[\\/]|\.\.?[\\/]|[A-Za-z]:[\\/])[^\n"`<>]*\.[A-Za-z0-9]{1,8})[ \t]*$/

const encode = (path: string) =>
  encodeURIComponent(path.toWellFormed()).replaceAll('(', '%28').replaceAll(')', '%29').replaceAll('~', '%7E')

const link = (path: string, preview = '') => {
  const name =
    path
      .split(/[\\/]/)
      .at(-1)
      ?.replace(/[[\]_<>`*]/g, '\\$&') || 'file'
  return '[' + name + '](#media:' + preview + encode(path) + ')'
}

/** Only standalone directives are active. Attribute contents are data,
 * including Markdown punctuation and whitespace inside a quoted path. */
const preview = (body: string) => {
  const attrs = /[ \t]*([\w-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"']+))/y
  let cursor = 0
  let path = ''
  let height = ''
  while (cursor < body.length) {
    const attr = attrs.exec(body)
    if (!attr) break
    const value = (attr[2] ?? attr[3] ?? attr[4] ?? '').trim()
    if (attr[1] === 'file') path = value
    if (attr[1] === 'height') height = value
    cursor = attrs.lastIndex
  }
  if (!path || body.slice(cursor).trim() || (path.includes(':') && !/^[A-Za-z]:[\\/]/.test(path))) return null
  if (!pathStart.test(path)) path = './' + path
  if (!/\.(?:html?|xhtml)$/i.test(path)) return link(path)
  return link(path, 'widget:' + (/^\d{1,6}$/.test(height) ? height : '280') + ':')
}

const widget = /^#media:widget:(\d{1,6}):/
export const widgetHeight = (href: string): number | null => {
  const match = widget.exec(href)
  return match ? Math.min(1200, Math.max(120, Number(match[1]))) : null
}

export const renderDeliveries = (text: string): string => {
  if (!text.includes('MEDIA:') && !text.includes('::preview') && !text.includes('](')) return text
  let fence = ''
  return text
    .split('\n')
    .map(line => {
      const marker = /^ {0,3}(`{3,}|~{3,})/.exec(line)?.[1]
      if (marker) {
        if (!fence) fence = marker
        else if (marker.startsWith(fence)) fence = ''
        return line
      }
      if (fence || /^\s*>/.test(line)) return line
      const directive = /^[ \t]*::preview\{([^{}\n]{1,2048})\}[ \t]*$/.exec(line)
      if (directive?.[1]) return preview(directive[1]) ?? line
      const single = whole.exec(line)
      if (single?.[2] && !single[2].includes('MEDIA:')) return single[1] + link(single[2])
      const linked = line.replace(reference, (match: string, label?: string, path?: string) =>
        path && label ? '[' + label + '](#media:reference:' + encode(path) + ')' : match,
      )
      return linked.replace(
        tag,
        (match: string, double?: string, singleQuote?: string, tick?: string, raw?: string) => {
          const path = double ?? singleQuote ?? tick ?? raw?.replace(/[.,;:!?)*]+$/, '')
          if (!path || !pathStart.test(path)) return match
          return link(path) + (raw?.slice(path.length) ?? '')
        },
      )
    })
    .join('\n')
}

export const fileReference = (href: string) => {
  const prefix = '#media:reference:'
  if (!href.startsWith(prefix)) return null
  try {
    const raw = decodeURIComponent(href.slice(prefix.length))
    if (!/^(?:\/(?![\\/])|[.~][\\/]|[A-Za-z]:[\\/]|file:\/\/\/)/.test(raw)) return null
    const path = raw.startsWith('file:///')
      ? decodeURIComponent(new URL(raw).pathname).replace(/^\/(?=[A-Za-z]:)/, '')
      : decodeURIComponent(raw)
    return { path, identity: 'reference:' + raw }
  } catch {
    return null
  }
}

export const mediaPath = (href: string | undefined): string | null => {
  if (!href?.startsWith('#media:')) return null
  try {
    const value = decodeURIComponent(href.replace(widget, '#media:').slice(7))
    if (!pathStart.test(value)) return null
    if (value.startsWith('file:///'))
      return decodeURIComponent(new URL(value).pathname).replace(/^\/(?=[A-Za-z]:)/, '')
    return value
  } catch {
    return null
  }
}
