/**
 * How a model, its provider and its reasoning effort read in the UI: the model pill, menus, the
 * status bar. The tables are product copy, kept as they were.
 */

const PROVIDER_NAMES: Readonly<Record<string, string>> = {
  anthropic: 'Anthropic Account',
  'claude-code': 'Anthropic OAuth: Required Extra Usage Credits to Use Subscription',
  'minimax-oauth': 'MiniMax',
  nous: 'Nous Portal',
  'openai-codex': 'ChatGPT or Codex Subscription',
  'qwen-oauth': 'Qwen Code',
  xai: 'xAI',
  'xai-oauth': 'xAI Grok',
}

export const providerName = (provider: string): string =>
  PROVIDER_NAMES[provider.trim().toLowerCase()] ?? provider.trim()

/** Trailing id variants shown as a tag beside the name, so `…-4.8` and `…-4.8-fast` never collapse. */
const VARIANTS: readonly (readonly [RegExp, string])[] = [
  [/-fast$/i, 'Fast'],
  [/-flash$/i, 'Flash'],
  [/-thinking$/i, 'Thinking'],
  [/-preview$/i, 'Preview'],
  [/-latest$/i, 'Latest'],
]

/** Vendors' own casing, applied to whole words after title-casing. */
const CASING: readonly (readonly [RegExp, string])[] = [
  [/\bDeepseek\b/g, 'DeepSeek'],
  [/\bGlm\b/g, 'GLM'],
  [/\bMinimax\b/g, 'MiniMax'],
  [/\bOpenai\b/g, 'OpenAI'],
  [/\bErnie\b/g, 'ERNIE'],
  [/\bMimo\b/g, 'MiMo'],
  [/\bBge\b/g, 'BGE'],
  [/\bVl\b/g, 'VL'],
  [/\bIt\b/g, 'IT'],
  [/\bFp8\b/g, 'FP8'],
  [/\bAi\b/g, 'AI'],
]

const QUANT = /-(?:UD-)?(Q\d(?:_[A-Z0-9]+)*|IQ\d(?:_[A-Z0-9]+)*|F16|BF16)$/i

const titleCase = (text: string): string => text.replace(/\b\w/g, c => c.toUpperCase()).trim()

const vendorCase = (text: string): string =>
  CASING.reduce(
    (out, [pattern, word]) => out.replace(pattern, word),
    text.replace(/\b(a?)(\d+(?:\.\d+)?)b\b/gi, (_m, a: string, n: string) => `${a.toUpperCase()}${n}B`),
  )

const prettify = (base: string): string => {
  if (/^claude-/i.test(base)) {
    return vendorCase(
      titleCase(
        base
          .replace(/^claude-/i, '')
          .replace(/(\d)-(?=\d)/g, '$1.')
          .replace(/-/g, ' '),
      ),
    )
  }
  if (/^gpt-/i.test(base)) return base.replace(/^gpt-/i, 'GPT-')
  if (/^gemini-/i.test(base))
    return vendorCase(titleCase(base.replace(/^gemini-/i, 'Gemini ').replace(/-/g, ' ')))
  return vendorCase(titleCase(base.replace(/-/g, ' ')))
}

/** Peel a variant tag and a quant off the end, in either order. */
const peel = (id: string): { base: string; variant: string; quant: string } => {
  let base = id
  let variant = ''
  let quant = ''
  for (let changed = true; changed;) {
    changed = false
    const hit = variant === '' ? VARIANTS.find(([pattern]) => pattern.test(base)) : undefined
    if (hit !== undefined) {
      variant = hit[1]
      base = base.replace(hit[0], '')
      changed = true
    }
    const match = quant === '' ? QUANT.exec(base) : null
    if (match !== null) {
      quant = (match[1] ?? '').split('_')[0]?.toUpperCase() ?? ''
      base = base.slice(0, -match[0].length).replace(/-(?:Instruct|Chat)(?:-\d{4})?$/i, '')
      changed = true
    }
  }
  return { base, variant, quant }
}

/** A model id as a name plus a grey tag (`Sonnet 5` + `1M`). */
export const modelParts = (model: string): { name: string; tag: string } => {
  const trimmed = model.trim()
  const slash = trimmed.lastIndexOf('/')
  const peeled = peel(slash >= 0 ? trimmed.slice(slash + 1) : trimmed)
  const tags = [peeled.variant, peeled.quant].filter(tag => tag !== '')
  let base = peeled.base
  const window = /\[(\d+[mk])\]$/i.exec(base)
  if (window !== null) {
    tags.push((window[1] ?? '').toUpperCase())
    base = base.slice(0, -window[0].length)
  }
  base = base.replace(/-\d{8}$/, '')
  return { name: prettify(base) || trimmed || 'No model', tag: tags.join(' ') }
}

const EFFORT_SHORT: Readonly<Record<string, string>> = {
  none: 'Off',
  minimal: 'Min',
  low: 'Low',
  medium: 'Med',
  high: 'High',
  xhigh: 'XHigh',
  max: 'Max',
  ultra: 'Ultra',
}

/** The compact effort label of the pill and picker rows. */
export const effortShort = (effort: string): string => EFFORT_SHORT[effort.trim().toLowerCase()] ?? effort
