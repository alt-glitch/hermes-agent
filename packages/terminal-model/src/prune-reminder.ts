import type { WireClient } from '@hermes/wire'

/** A reminder is read-only. Only an explicit slash command can change retention.
 * The server owns the offer and the decision, including on reconnect. */
export class PruneReminder {
  hint: string | null = null
  private generation = 0
  private profile = ''
  private shown: string | null = null

  async refresh(client: WireClient, update: (details: string | null) => void): Promise<void> {
    const generation = ++this.generation
    const owner = client.hello
    const profile = owner ? JSON.stringify([owner.home, owner.profile]) : ''
    if (profile !== this.profile) {
      this.profile = profile
      this.shown = null
      if (this.hint) {
        this.hint = null
        update(null)
      }
    }
    if (!owner) return
    // A backend without advice or a transient read failure cannot confirm a decision.
    const advice = await client.call('sessions.prune_advice').catch(() => null)
    if (!advice || client.hello !== owner || generation !== this.generation) return
    if (advice.offer === this.shown) return
    this.shown = advice.offer
    this.hint = advice.offer ? '⚠ Low disk · /autoprune on|off|later' : null
    update(advice.offer ? advice.lines.join('\n') : null)
  }
}
