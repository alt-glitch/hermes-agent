/** A new chat's first turn carries its model. An existing chat's route lives on its stored row. */
import type {
  ModelChoice,
  ModelPick,
  ModelPlan,
  NewSession,
  Session,
  SessionId,
  WireClient,
} from '@hermes/wire'

export interface ModelOwner {
  readonly client: WireClient
  readonly session: SessionId
  readonly stored: boolean
  current(): boolean
  pending(): boolean
  updated(row: Session): void
  note(text: string): void
}

/** A plan that still needs the picker: no model was named. */
export type Picking = ModelPlan & { readonly step: ModelPick }

export class ModelRoute {
  active: ModelChoice | null = null
  selection: Pick<NewSession, 'model' | 'reasoning'> = {}
  changing = false

  observe({ model, provider }: Pick<Session, 'model' | 'provider'>): void {
    if (provider && model) this.active = { provider, model }
  }

  private ready(owner: ModelOwner): void {
    if (this.changing) throw new Error('A model change is already in progress.')
    if (owner.pending()) throw new Error('Finish submitting the pending input before changing models.')
  }

  /** The profile decides whether a switch is local or persistent, including the first-ever pick. */
  async command(owner: ModelOwner, args: string): Promise<Picking | null> {
    this.ready(owner)
    this.changing = true
    let plan
    try {
      plan = await owner.client.call('models.plan', { args, current: this.active })
    } finally {
      this.changing = false
    }
    if (!owner.current()) return null
    const { step } = plan
    if (step.kind === 'pick') return { ...plan, step }
    await this.apply(owner, plan, step.choice)
    return null
  }

  async apply(owner: ModelOwner, plan: ModelPlan, model: ModelChoice): Promise<void> {
    if (!owner.current()) return
    this.ready(owner)
    this.changing = true
    const { persist, revision } = plan
    const reasoning = plan.step.kind === 'apply' ? plan.step.reasoning : null
    const { client, session } = owner
    try {
      if (owner.stored) {
        const row = await client.call('sessions.update', { session, model, ...(reasoning && { reasoning }) })
        if (row.id !== session) throw new Error('Model update belongs to another session')
        if (!owner.current()) return
        owner.updated(row)
        this.selection = {}
      } else {
        this.selection = { model, reasoning: reasoning === 'inherit' ? null : reasoning }
      }
      this.active = model
      owner.note(
        [model.model, model.provider, reasoning].filter(Boolean).join(' · ') + ' from the next turn.',
      )
      if (!persist) return
      try {
        await client.call('models.set_default', { choice: model, reasoning, revision })
        if (owner.current()) owner.note('Saved as the default for new conversations.')
      } catch (error) {
        if (owner.current())
          owner.note('Conversation changed, but saving the default failed. ' + String(error))
      }
    } finally {
      this.changing = false
    }
  }
}
