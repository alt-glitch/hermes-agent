// Any JSON text a client reads that is not a wire message (a tool call's arguments, a file the
// client wrote itself) is parsed here, into `Json`, and read with `isJsonObject` and `field`.

import type { Json } from './contract'

export type JsonObject = { readonly [key: string]: Json }

/** A guard that checks: `value` is made of JSON values only (what `JSON.parse` always returns). */
export function isJson(value: unknown): value is Json {
  if (value === null || typeof value === 'string' || typeof value === 'boolean') return true
  if (typeof value === 'number') return Number.isFinite(value)
  if (Array.isArray(value)) return value.every(isJson)
  if (typeof value === 'object') return Object.values(value).every(isJson)
  return false
}

/** `text` as JSON, or undefined when it is not JSON. */
export function parseJson(text: string): Json | undefined {
  let value: unknown
  try {
    value = JSON.parse(text)
  } catch {
    return undefined
  }
  return isJson(value) ? value : undefined
}

/** `text` as JSON, or why it is not, in the parser's words (for a message that names the problem). */
export function readJson(text: string): { readonly json: Json } | { readonly error: string } {
  let value: unknown
  try {
    value = JSON.parse(text)
  } catch (error) {
    return { error: String(error) }
  }
  return isJson(value) ? { json: value } : { error: 'not JSON values' }
}

export function isJsonArray(value: Json | undefined): value is readonly Json[] {
  return Array.isArray(value)
}

export function isJsonObject(value: Json | undefined): value is JsonObject {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** `value[key]` when `value` is an object that has it. */
export function field(value: Json | undefined, key: string): Json | undefined {
  return isJsonObject(value) ? value[key] : undefined
}
