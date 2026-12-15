/**
 * The reads the judge's fake backend answers from this repository's own backend, recorded on an
 * empty home by `record.ts` into `backdrop.json`: catalogues the scenario's seed does not describe.
 */

import backdrop from './backdrop.json' with { type: 'json' }

/** The reads, by the key the fake looks them up by: method and its params. */
export const RECORDED = [
  ['messaging.list', {}],
  ['connectors.list', {}],
  ['connectors.list', { public: true }],
  ['mcp.list', {}],
  ['sessions.foreign.list', {}],
  ['shared_metrics.status', {}],
  ['billing.state', {}],
  ['memory.status', {}],
  ['plugins.list', {}],
  ['pairing.list', {}],
] as const

/** A read's key: its method, then its params when any is set (a null or absent param is unset). */
export const recordKey = (method: string, params: object): string => {
  const set = Object.fromEntries(
    Object.entries(params).filter(([, value]) => value !== null && value !== undefined),
  )
  return Object.keys(set).length === 0 ? method : `${method} ${JSON.stringify(set)}`
}

const ANSWERS: Readonly<Record<string, unknown>> = backdrop

/** The recorded answer to a read, or undefined when it was not recorded. */
export const recorded = (method: string, params: object): unknown => ANSWERS[recordKey(method, params)]
