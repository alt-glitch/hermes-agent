/** History and model menus choose from the very rows they render. */
import type { ModelCatalog, ModelChoice } from '@hermes/wire'
import type { History } from '@hermes/terminal-model/history'
import type { Picker } from '../views/screen'
import type { ModelOwner, ModelRoute } from '../model/route'
import type { Key } from './key'

interface Choice {
  readonly label: string
  readonly detail: string
  readonly select: () => void
}

export class Menu implements Picker {
  readonly style = 'popup'
  index = 0
  items: readonly Choice[]

  private constructor(
    readonly title: string,
    public filter: string,
    private readonly matches: (text: string) => readonly Choice[],
  ) {
    this.items = matches(filter)
  }

  static history(history: History, query: string, use: (text: string) => void): Menu {
    return new Menu('history  ·  enter puts it in the composer', query, filter =>
      history.search(filter).map(text => ({
        label: text.replace(/\s+/g, ' '),
        detail: '',
        select: () => use(text),
      })),
    )
  }

  /** A typed choice can complete immediately. A bare command needs the provider list. */
  static async modelCommand(
    owner: ModelOwner,
    route: ModelRoute,
    args: string,
    commit: (choice: Promise<void>) => void,
  ): Promise<Menu | null> {
    const plan = await route.command(owner, args)
    if (!plan) return null
    const catalog = await owner.client.call('models.list')
    if (!owner.current()) return null
    return Menu.models(
      catalog,
      model => commit(route.apply(owner, plan, model)),
      plan.step.provider,
      route.active ?? catalog.current,
    )
  }

  /**
   * Every model the catalog offers, the current one first and marked (designer #22: main Ink starts on it
   * and says `Current:`); a provider without a key says so once, on its first row.
   */
  static models(
    catalog: ModelCatalog,
    use: (choice: ModelChoice) => void,
    provider: string | null,
    current: ModelChoice | null = null,
  ): Menu {
    const isCurrent = (p: string, m: string) =>
      current !== null && current.provider === p && current.model === m
    const rows = catalog.providers
      .filter(p => !provider || p.id === provider)
      .flatMap(p =>
        p.models.map((m, i) => ({
          label: m.name,
          detail: isCurrent(p.id, m.id)
            ? `${p.name} · current`
            : i === 0 && !p.configured
              ? `${p.name} (no key)`
              : p.name,
          select: () => use({ provider: p.id, model: m.id }),
          current: isCurrent(p.id, m.id),
        })),
      )
    const listed = rows.some(r => r.current)
    const head =
      current !== null && !listed
        ? [
            {
              label: current.model,
              detail: `${current.provider} · current`,
              select: () => use(current),
              current: true,
            },
          ]
        : []
    const models = [...head, ...rows.filter(r => r.current), ...rows.filter(r => !r.current)]
    return new Menu(current === null ? 'model' : `model · current: ${current.model}`, '', filter => {
      const f = filter.toLowerCase()
      return models.filter(m => `${m.label} ${m.detail}`.toLowerCase().includes(f))
    })
  }

  /** False when dismissed or chosen. */
  key(k: Key): boolean {
    const n = this.items.length
    if (k.name === 'escape' || (k.ctrl && k.name === 'c')) return false
    if (k.name === 'return' || k.name === 'enter') {
      this.items[this.index]?.select()
      return false
    }
    if (k.name === 'up') this.index = (this.index + n - 1) % Math.max(1, n)
    else if (k.name === 'down') this.index = (this.index + 1) % Math.max(1, n)
    else {
      if (k.name === 'backspace') this.filter = this.filter.slice(0, -1)
      else if (k.text !== '' && !k.ctrl && k.text >= ' ') this.filter += k.text
      else return true
      this.items = this.matches(this.filter)
      this.index = 0
    }
    return true
  }
}
