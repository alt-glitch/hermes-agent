import { field, isJsonObject, type Json } from '@hermes/wire'

/** RouteRequest.from_section honors an existing model override, including
 * an explicit false. A normal draft uses the agent's profile default. */
export const effortKey = (model: Json | undefined) => {
  const override = field(model, 'reasoning_effort')
  return override === undefined || override === null ? 'agent.reasoning_effort' : 'model.reasoning_effort'
}

export const EFFORTS = ['minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'] as const
type Level = (typeof EFFORTS)[number]
export const isLevel = (level: string): level is Level => EFFORTS.some(name => name === level)

export const effortOf = (value: Json | undefined): string => {
  if (isJsonObject(value)) {
    if (value['enabled'] === false) return 'none'
    value = value['effort']
  }
  const level = String(value ?? '')
    .trim()
    .toLowerCase()
  if (['false', 'none', 'disabled'].includes(level)) return 'none'
  return isLevel(level) ? level : 'medium'
}
