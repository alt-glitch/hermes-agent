/**
 * The Connections page's app taxonomy (main `connectors/redesign/taxonomy.ts`): the static list that
 * names every app the page can show, the category and subgroup it belongs to, the order it reads in,
 * and which apps need no sign-in. A card is matched to it by normalized slug or display name, so a
 * hosted slug (`stripe_mcp`) and a local server (`stripe`) land on the same app.
 */

import type { AppCard } from './cards'

export type ConnectionCategoryId =
  | 'google'
  | 'model-providers'
  | 'work-productivity'
  | 'design-content'
  | 'money'
  | 'customers-growth'
  | 'data-analytics'
  | 'engineering'
  | 'travel-fitness'
  | 'reference'

/** Every category the page renders, including the fallback for unmapped local servers. */
export type ConnectionCategoryKey = ConnectionCategoryId | 'other'

export type InterfaceMode = 'simple' | 'advanced'

export type ConnectionSubgroupId =
  | 'google-workspace'
  | 'ai-subscriptions'
  | 'docs-files'
  | 'communication'
  | 'projects-tasks'
  | 'meetings-scheduling'
  | 'design-whiteboards'
  | 'ai-media-presentations'
  | 'websites-assets'
  | 'payments-commerce'
  | 'spend-investing-crypto'
  | 'marketing-seo'
  | 'sales-crm'
  | 'customer-support'
  | 'hiring-people'
  | 'product-analytics'
  | 'bi-search-warehouses'
  | 'hosting-databases'
  | 'automation-ai-apis'
  | 'monitoring-incidents'
  | 'code-review-ci'
  | 'travel'
  | 'outdoors-fitness'
  | 'docs-knowledge'

/** Google leads both orders, then the model providers a sign-in adds to the model picker. */
const SIMPLE_ORDER: readonly ConnectionCategoryId[] = [
  'google',
  'model-providers',
  'work-productivity',
  'design-content',
  'money',
  'customers-growth',
  'data-analytics',
  'engineering',
  'travel-fitness',
  'reference',
]

const ADVANCED_ORDER: readonly ConnectionCategoryId[] = [
  'google',
  'model-providers',
  'engineering',
  'work-productivity',
  'design-content',
  'money',
  'customers-growth',
  'data-analytics',
  'reference',
  'travel-fitness',
]

export const categoryOrder = (mode: InterfaceMode): readonly ConnectionCategoryId[] =>
  mode === 'advanced' ? ADVANCED_ORDER : SIMPLE_ORDER

/** Categories the unfiltered page draws above Suggested. */
export const isLeadCategory = (category: ConnectionCategoryId): boolean => category === 'google'

export interface TaxonomyApp {
  readonly aliases: readonly string[]
  readonly category: ConnectionCategoryId
  readonly name: string
  /** Works without an account: `Add` rather than `Connect`. */
  readonly noSignIn: boolean
  /** Static rank inside its category (1-based). */
  readonly rank: number
  readonly slug: string
  readonly subgroup: ConnectionSubgroupId
}

interface AppSpec {
  readonly aliases?: readonly string[]
  readonly name: string
  readonly noSignIn?: boolean
  readonly slug: string
}

interface CategorySpec {
  readonly id: ConnectionCategoryId
  readonly previewLimit: number
  readonly subgroups: readonly { readonly id: ConnectionSubgroupId; readonly apps: readonly AppSpec[] }[]
}

const app = (
  name: string,
  slug: string,
  extra: { readonly aliases?: readonly string[]; readonly noSignIn?: boolean } = {},
): AppSpec => ({ name, slug, ...extra })

/** main's taxonomy data (Figma `1538:13131`): every app the page can name, its subgroup and order. */
const CATEGORY_SPECS: readonly CategorySpec[] = [
  {
    id: 'google',
    previewLimit: 6,
    subgroups: [
      {
        id: 'google-workspace',
        apps: [
          app('Gmail', 'gmail'),
          app('Google Calendar', 'googlecalendar', { aliases: ['google-calendar'] }),
          app('Google Drive', 'googledrive', { aliases: ['google-drive'] }),
          app('Google Docs', 'googledocs', { aliases: ['google-docs'] }),
          app('Google Sheets', 'googlesheets', { aliases: ['google-sheets'] }),
          app('Google Slides', 'googleslides', { aliases: ['google-slides'] }),
          app('Google Tasks', 'googletasks', { aliases: ['google-tasks'] }),
        ],
      },
    ],
  },
  {
    id: 'model-providers',
    previewLimit: 4,
    subgroups: [{ id: 'ai-subscriptions', apps: [app('ChatGPT', 'chatgpt', { aliases: ['openai-codex'] })] }],
  },
  {
    id: 'work-productivity',
    previewLimit: 6,
    subgroups: [
      {
        id: 'docs-files',
        apps: [
          app('Notion', 'notion'),
          app('Airtable', 'airtable'),
          app('Confluence', 'confluence', { aliases: ['atlassian-confluence'] }),
          app('Box', 'box'),
          app('PandaDoc', 'pandadoc'),
          app('Craft', 'craft'),
          app('Dropbox', 'dropbox'),
        ],
      },
      {
        id: 'communication',
        apps: [
          app('Discord Bot', 'discord', { aliases: ['discord-bot', 'discordbot'] }),
          app('Slack', 'slack'),
          app('Wispr Flow', 'wispr-flow', { aliases: ['wispr', 'wisprflow'] }),
        ],
      },
      {
        id: 'projects-tasks',
        apps: [
          app('Linear', 'linear'),
          app('Jira', 'jira', { aliases: ['atlassian'] }),
          app('Todoist', 'todoist'),
          app('ClickUp', 'clickup'),
          app('Asana', 'asana'),
          app('monday.com', 'monday', { aliases: ['monday-com', 'mondaycom'] }),
        ],
      },
      {
        id: 'meetings-scheduling',
        apps: [
          app('Granola', 'granola', { aliases: ['granola_mcp'] }),
          app('Calendly', 'calendly'),
          app('Circleback', 'circleback'),
          app('Fireflies', 'fireflies'),
        ],
      },
    ],
  },
  {
    id: 'design-content',
    previewLimit: 4,
    subgroups: [
      {
        id: 'design-whiteboards',
        apps: [app('Canva', 'canva', { aliases: ['canva_mcp'] }), app('Figma', 'figma'), app('Miro', 'miro')],
      },
      {
        id: 'ai-media-presentations',
        apps: [
          app('Higgsfield', 'higgsfield'),
          app('Memelord', 'memelord'),
          app('Comfy Cloud', 'comfy-cloud', { aliases: ['comfy', 'comfycloud'] }),
          app('Gamma', 'gamma'),
        ],
      },
      {
        id: 'websites-assets',
        apps: [
          app('Cloudinary', 'cloudinary'),
          app('Webflow', 'webflow'),
          app('WordPress.com', 'wordpress-com', { aliases: ['wordpress', 'wordpresscom'] }),
        ],
      },
    ],
  },
  {
    id: 'money',
    previewLimit: 4,
    subgroups: [
      {
        id: 'payments-commerce',
        apps: [
          app('Stripe', 'stripe', { aliases: ['stripe_mcp'] }),
          app('Shopify', 'shopify'),
          app('Plaid', 'plaid'),
          app('Cashfree Payments', 'cashfree-payments', { aliases: ['cashfree', 'cashfreepayments'] }),
          app('PayPal', 'paypal'),
          app('Square', 'square'),
        ],
      },
      {
        id: 'spend-investing-crypto',
        apps: [
          app('Coinbase Agents', 'coinbase-agents', {
            aliases: ['coinbase', 'coinbaseagent', 'coinbaseagents'],
          }),
          app('Coinbase Wallet', 'coinbase-wallet', { aliases: ['coinbasewallet'] }),
          app('Ramp', 'ramp'),
          app('Robinhood', 'robinhood'),
          app('Twelve Data', 'twelve-data', { aliases: ['twelvedata'] }),
        ],
      },
    ],
  },
  {
    id: 'customers-growth',
    previewLimit: 4,
    subgroups: [
      {
        id: 'marketing-seo',
        apps: [
          app('Adobe Marketing Agent', 'adobe-marketing-agent', {
            aliases: ['adobe', 'adobemarketingagent'],
          }),
          app('Ahrefs', 'ahrefs'),
          app('SendGrid', 'sendgrid'),
          app('Semrush', 'semrush'),
          app('Customer.io', 'customer-io', { aliases: ['customerio'] }),
          app('Klaviyo', 'klaviyo'),
        ],
      },
      {
        id: 'sales-crm',
        apps: [
          app('Apollo', 'apollo', { aliases: ['apollo-io', 'apolloio'] }),
          app('People Data Labs', 'people-data-labs', { aliases: ['peopledatalabs', 'pdl'] }),
          app('Attio', 'attio'),
          app('Close', 'close'),
        ],
      },
      {
        id: 'customer-support',
        apps: [
          app('Intercom', 'intercom', { aliases: ['intercom_mcp'] }),
          app('Pylon', 'pylon'),
          app('Plain', 'plain'),
        ],
      },
      {
        id: 'hiring-people',
        apps: [
          app('Ashby', 'ashby'),
          app('Indeed', 'indeed'),
          app('RentAHuman', 'rentahuman', { aliases: ['rent-a-human'] }),
        ],
      },
    ],
  },
  {
    id: 'data-analytics',
    previewLimit: 4,
    subgroups: [
      {
        id: 'product-analytics',
        apps: [
          app('PostHog', 'posthog'),
          app('Amplitude', 'amplitude'),
          app('Statsig', 'statsig'),
          app('Mixpanel', 'mixpanel'),
        ],
      },
      {
        id: 'bi-search-warehouses',
        apps: [
          app('Metabase', 'metabase'),
          app('ClickHouse', 'clickhouse'),
          app('Algolia', 'algolia'),
          app('MotherDuck', 'motherduck'),
        ],
      },
    ],
  },
  {
    id: 'engineering',
    previewLimit: 6,
    subgroups: [
      {
        id: 'hosting-databases',
        apps: [
          app('Cloudflare', 'cloudflare', { aliases: ['cloudflare_mcp'] }),
          app('Vercel', 'vercel', { aliases: ['vercel_mcp'] }),
          app('Supabase', 'supabase'),
          app('Neon', 'neon', { aliases: ['neon_mcp'] }),
          app('Railway', 'railway'),
          app('Turso', 'turso'),
          app('Netlify', 'netlify'),
          app('Prisma Postgres', 'prisma-postgres', { aliases: ['prisma', 'prismapostgres'] }),
        ],
      },
      {
        id: 'automation-ai-apis',
        apps: [
          app('Resend', 'resend'),
          app('Hugging Face', 'hugging-face', { aliases: ['hugging_face', 'huggingface'] }),
          app('n8n', 'n8n', { aliases: ['n8n-official', 'n8nofficial'] }),
          app('Unreal Engine', 'unreal-engine', { aliases: ['unrealengine', 'unreal'], noSignIn: true }),
        ],
      },
      {
        id: 'monitoring-incidents',
        apps: [
          app('Sentry', 'sentry', { aliases: ['sentry_mcp'] }),
          app('Better Stack', 'better-stack', { aliases: ['betterstack', 'better_stack_mcp'] }),
          app('Datadog', 'datadog', { aliases: ['datadog_mcp'] }),
          app('Globalping', 'globalping'),
          app('Grafana', 'grafana'),
        ],
      },
      {
        id: 'code-review-ci',
        apps: [
          app('Greptile', 'greptile'),
          app('Mintlify', 'mintlify'),
          app('Buildkite', 'buildkite'),
          app('CircleCI', 'circleci'),
          app('GitLab', 'gitlab'),
          app('Postman', 'postman'),
          app('Semgrep', 'semgrep'),
        ],
      },
    ],
  },
  {
    id: 'travel-fitness',
    previewLimit: 4,
    subgroups: [
      {
        id: 'travel',
        apps: [
          app('Kiwi', 'kiwi', { aliases: ['kiwi-com', 'kiwicom'], noSignIn: true }),
          app('Trivago', 'trivago', { noSignIn: true }),
        ],
      },
      {
        id: 'outdoors-fitness',
        apps: [app('AllTrails', 'alltrails', { noSignIn: true }), app('Strava', 'strava')],
      },
    ],
  },
  {
    id: 'reference',
    previewLimit: 4,
    subgroups: [
      {
        id: 'docs-knowledge',
        apps: [
          app('AWS Knowledge', 'aws-knowledge', { aliases: ['awsknowledge', 'aws'], noSignIn: true }),
          app('Context7', 'context7', { noSignIn: true }),
          app('DeepWiki', 'deepwiki', { noSignIn: true }),
          app('Microsoft Learn', 'microsoft-learn', {
            aliases: ['microsoftlearn', 'mslearn'],
            noSignIn: true,
          }),
          app('Twilio Docs', 'twilio-docs', { aliases: ['twiliodocs', 'twilio'], noSignIn: true }),
          app('Wolfram', 'wolfram', { noSignIn: true }),
        ],
      },
    ],
  },
]

const PREVIEW = new Map(CATEGORY_SPECS.map(spec => [spec.id, spec.previewLimit] as const))

/** How many apps a category previews on the main page. */
export const previewLimit = (category: ConnectionCategoryId): number => PREVIEW.get(category) ?? 4

const APPS: readonly TaxonomyApp[] = CATEGORY_SPECS.flatMap(spec => {
  let rank = 0
  return spec.subgroups.flatMap(subgroup =>
    subgroup.apps.map(entry => {
      rank += 1
      return {
        aliases: entry.aliases ?? [],
        category: spec.id,
        name: entry.name,
        noSignIn: entry.noSignIn === true,
        rank,
        slug: entry.slug,
        subgroup: subgroup.id,
      }
    }),
  )
})

const SUBGROUPS = new Map(
  CATEGORY_SPECS.map(spec => [spec.id, spec.subgroups.map(subgroup => subgroup.id)] as const),
)

/** A category's subgroups in display order (its See-all page). */
export const subgroupOrder = (category: ConnectionCategoryId): readonly ConnectionSubgroupId[] =>
  SUBGROUPS.get(category) ?? []

const normalized = (value: string): string => value.toLowerCase().replace(/[^a-z0-9]+/g, '')

const SUFFIXES = ['official', 'connector', 'mcp', 'app'] as const

/** Slugs arrive as `stripe_mcp`, `n8n-official` or `notion`; names as `monday.com`. */
const lookupKeys = (value: string): string[] => {
  const base = normalized(value)
  if (!base) return []
  return [
    base,
    ...SUFFIXES.filter(suffix => base.length > suffix.length && base.endsWith(suffix)).map(suffix =>
      base.slice(0, -suffix.length),
    ),
  ]
}

const INDEX = new Map<string, TaxonomyApp>()
for (const entry of APPS)
  for (const value of [entry.slug, ...entry.aliases, entry.name])
    for (const key of lookupKeys(value)) if (!INDEX.has(key)) INDEX.set(key, entry)

export const taxonomyApp = (card: Pick<AppCard, 'slug' | 'name'>): TaxonomyApp | undefined => {
  for (const value of [card.slug, card.name])
    for (const key of lookupKeys(value)) {
      const found = INDEX.get(key)
      if (found) return found
    }
  return undefined
}

export const categoryOf = (card: Pick<AppCard, 'slug' | 'name'>): ConnectionCategoryKey =>
  taxonomyApp(card)?.category ?? 'other'

export const rankOf = (card: Pick<AppCard, 'slug' | 'name'>): number =>
  taxonomyApp(card)?.rank ?? Number.MAX_SAFE_INTEGER

export const identity = (card: Pick<AppCard, 'residency' | 'slug' | 'name'>): string =>
  `${card.residency}:${normalized(card.slug) || normalized(card.name)}`

export type CtaKind = 'add' | 'connect' | 'manage'

/** `Manage` when connected, `Add` when no sign-in is needed, `Connect` otherwise. */
export const ctaKind = (card: AppCard): CtaKind =>
  card.connected ? 'manage' : taxonomyApp(card)?.noSignIn === true ? 'add' : 'connect'

const SUGGESTED: Readonly<Record<InterfaceMode, readonly string[]>> = {
  advanced: ['cloudflare', 'vercel', 'supabase', 'notion'],
  simple: ['notion', 'canva', 'higgsfield', 'slack'],
}

/** Up to four unconnected apps in the mode's fixed suggested order: a connected one is dropped, never
 *  replaced from below. */
export const suggestedCards = (cards: readonly AppCard[], mode: InterfaceMode): AppCard[] => {
  const used = new Set<string>()
  const suggested: AppCard[] = []
  for (const slug of SUGGESTED[mode]) {
    const match = cards.find(
      card => taxonomyApp(card)?.slug === slug && !card.connected && !used.has(identity(card)),
    )
    if (match) {
      used.add(identity(match))
      suggested.push(match)
    }
  }
  return suggested
}
