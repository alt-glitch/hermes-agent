/**
 * Runtime schemas for what crosses from the renderer into the main process.
 *
 * The renderer is the less trusted side, so every parameter is parsed here once into a typed
 * value before a handler sees it. Objects are closed: an unknown key is an error, not ignored.
 * Each schema also carries `node`, a plain description of what it accepts, which the property
 * tests turn into generators.
 */

export type Parsed<T> =
  | { readonly ok: true; readonly value: T }
  | { readonly ok: false; readonly error: string }

export type Node =
  | { readonly type: 'string'; readonly min: number; readonly max: number; readonly pattern: RegExp | null }
  | { readonly type: 'number'; readonly int: boolean; readonly min: number; readonly max: number }
  | { readonly type: 'boolean' }
  | { readonly type: 'none' }
  | { readonly type: 'literal'; readonly values: readonly (string | number | boolean)[] }
  | { readonly type: 'array'; readonly item: Node; readonly max: number }
  | { readonly type: 'nullable'; readonly inner: Node }
  | { readonly type: 'unknown' }
  | { readonly type: 'record'; readonly value: Node }
  | { readonly type: 'union'; readonly options: readonly Node[] }
  | {
      readonly type: 'object'
      readonly fields: Readonly<Record<string, Node>>
      readonly optional: readonly string[]
      /** Closed: an unknown key is an error. Open: unknown keys are dropped. */
      readonly closed: boolean
    }

export interface Schema<T> {
  readonly node: Node
  readonly parse: (input: unknown, path?: string) => Parsed<T>
}

/** Marks an object field that may be absent. Only meaningful inside `object()`. */
export interface Optional<T> extends Schema<T> {
  readonly optional: true
}

/** An object field with a value to use when it is absent. Only meaningful inside `object()`. */
export interface Defaulted<T> extends Schema<T> {
  readonly fallback: T
}

export type Infer<S> = S extends Schema<infer T> ? T : never

type Shape = Readonly<Record<string, Schema<unknown>>>
type OptionalKeys<S extends Shape> = { [K in keyof S]: S[K] extends Optional<unknown> ? K : never }[keyof S]
type RequiredKeys<S extends Shape> = Exclude<keyof S, OptionalKeys<S>>
type Simplify<T> = { [K in keyof T]: T[K] } & {}
export type InferShape<S extends Shape> = Simplify<
  { readonly [K in RequiredKeys<S>]: Infer<S[K]> } & { readonly [K in OptionalKeys<S>]?: Infer<S[K]> }
>

const ok = <T>(value: T): Parsed<T> => ({ ok: true, value })
const fail = (path: string, message: string): Parsed<never> => ({
  ok: false,
  error: `${path || 'value'}: ${message}`,
})
const describe = (input: unknown): string =>
  input === null ? 'null' : Array.isArray(input) ? 'array' : typeof input

export const string = (
  rules: { readonly max?: number; readonly min?: number; readonly pattern?: RegExp } = {},
): Schema<string> => {
  const { max = 1 << 20, min = 0, pattern = null } = rules
  return {
    node: { type: 'string', min, max, pattern },
    parse: (input, path = '') => {
      if (typeof input !== 'string') return fail(path, `expected a string, got ${describe(input)}`)
      if (input.length < min || input.length > max) return fail(path, `length must be ${min}..${max}`)
      if (pattern !== null && !pattern.test(input)) return fail(path, `does not match ${pattern.source}`)
      return ok(input)
    },
  }
}

export const number = (
  rules: { readonly int?: boolean; readonly min?: number; readonly max?: number } = {},
): Schema<number> => {
  const { int = false, min = -Number.MAX_VALUE, max = Number.MAX_VALUE } = rules
  return {
    node: { type: 'number', int, min, max },
    parse: (input, path = '') => {
      if (typeof input !== 'number' || !Number.isFinite(input)) return fail(path, 'expected a finite number')
      if (int && !Number.isInteger(input)) return fail(path, 'expected an integer')
      if (input < min || input > max) return fail(path, `must be within ${min}..${max}`)
      return ok(input)
    },
  }
}

export const boolean: Schema<boolean> = {
  node: { type: 'boolean' },
  parse: (input, path = '') => (typeof input === 'boolean' ? ok(input) : fail(path, 'expected a boolean')),
}

/** No parameters: the renderer sends nothing (`undefined`). */
export const none: Schema<undefined> = {
  node: { type: 'none' },
  parse: (input, path = '') => (input === undefined ? ok(undefined) : fail(path, 'expected no value')),
}

/** A guard that checks: `value` is one of `values` (a literal union kept as a tuple `as const`). */
export const isOneOf = <const V extends readonly (string | number | boolean)[]>(
  values: V,
  value: unknown,
): value is V[number] => values.some(candidate => candidate === value)

export const literal = <const V extends readonly (string | number | boolean)[]>(
  ...values: V
): Schema<V[number]> => ({
  node: { type: 'literal', values },
  parse: (input, path = '') =>
    isOneOf(values, input)
      ? ok(input)
      : fail(path, `expected one of ${values.map(v => JSON.stringify(v)).join(', ')}`),
})

/**
 * A brand over `inner`: what `inner` accepts and `guard` then confirms (`isProfileId`). The guard
 * is the one place the brand is made, so the schema never claims more than it checked.
 */
export const brand = <T, B extends T>(
  inner: Schema<T>,
  guard: (value: T) => value is B,
  name: string,
): Schema<B> => ({
  node: inner.node,
  parse: (input, path = '') => {
    const parsed = inner.parse(input, path)
    if (!parsed.ok) return parsed
    return guard(parsed.value) ? ok(parsed.value) : fail(path, `not a ${name}`)
  },
})

/** The first of `options` that accepts the value (objects are closed, so variants do not overlap). */
export const union = <const T extends readonly unknown[]>(
  ...options: { readonly [K in keyof T]: Schema<T[K]> }
): Schema<T[number]> => ({
  node: { type: 'union', options: options.map(option => option.node) },
  parse: (input, path = '') => {
    const problems: string[] = []
    for (const option of options) {
      const parsed = option.parse(input, path)
      if (parsed.ok) return parsed
      problems.push(parsed.error)
    }
    return fail(path, `matches no variant (${problems.join('; ')})`)
  },
})

/**
 * Variants told apart by one literal field `key` (`type`, `kind`): the variant is picked by that
 * field, so a hot path (every message a process sends) parses one object, never every option.
 */
export const tagged = <const T extends readonly unknown[]>(
  key: string,
  ...options: { readonly [K in keyof T]: Schema<T[K]> }
): Schema<T[number]> => {
  const byTag = new Map<unknown, Schema<T[number]>>()
  for (const option of options) {
    const tag = option.node.type === 'object' ? option.node.fields[key] : undefined
    if (tag?.type !== 'literal') throw new Error(`every variant needs a literal ${key}`)
    for (const value of tag.values) byTag.set(value, option)
  }
  return {
    node: { type: 'union', options: options.map(option => option.node) },
    parse: (input, path = '') => {
      if (!isRecord(input)) return fail(path, `expected an object, got ${describe(input)}`)
      const option = byTag.get(input[key])
      return option === undefined
        ? fail(path ? `${path}.${key}` : key, 'names no variant')
        : option.parse(input, path)
    },
  }
}

export const optional = <T>(inner: Schema<T>): Optional<T> => ({ ...inner, optional: true })

/** The inner value, or `null`. */
export const nullable = <T>(inner: Schema<T>): Schema<T | null> => ({
  node: { type: 'nullable', inner: inner.node },
  parse: (input, path = '') => (input === null ? ok(null) : inner.parse(input, path)),
})

export const array = <T>(item: Schema<T>, rules: { readonly max?: number } = {}): Schema<readonly T[]> => {
  const { max = 10_000 } = rules
  return {
    node: { type: 'array', item: item.node, max },
    parse: (input, path = '') => {
      if (!Array.isArray(input)) return fail(path, `expected an array, got ${describe(input)}`)
      if (input.length > max) return fail(path, `at most ${max} items`)
      const out: T[] = []
      for (const [index, element] of input.entries()) {
        const parsed = item.parse(element, `${path}[${index}]`)
        if (!parsed.ok) return parsed
        out.push(parsed.value)
      }
      return ok(out)
    },
  }
}

/** Any JSON object, before a schema has read it. Only decoders hold one. */
export type JsonRecord = { readonly [key: string]: unknown }

export const isRecord = (input: unknown): input is JsonRecord =>
  typeof input === 'object' && input !== null && !Array.isArray(input)

const objectOf = <S extends Shape>(shape: S, closed: boolean): Schema<InferShape<S>> => {
  const entries = Object.entries(shape)
  return {
    node: {
      type: 'object',
      fields: Object.fromEntries(entries.map(([key, field]) => [key, field.node])),
      optional: entries.filter(([, field]) => 'optional' in field).map(([key]) => key),
      closed,
    },
    parse: (input, path = '') => {
      if (!isRecord(input)) return fail(path, `expected an object, got ${describe(input)}`)
      if (closed) {
        for (const key of Object.keys(input)) {
          if (!Object.hasOwn(shape, key)) return fail(path, `unknown key ${JSON.stringify(key)}`)
        }
      }
      const out: { [key: string]: unknown } = {}
      for (const [key, field] of entries) {
        const at = path ? `${path}.${key}` : key
        if (!Object.hasOwn(input, key) || input[key] === undefined) {
          if ('fallback' in field) {
            out[key] = field.fallback
            continue
          }
          if ('optional' in field) continue
          return fail(at, 'is required')
        }
        const parsed = field.parse(input[key], at)
        if (!parsed.ok) return parsed
        out[key] = parsed.value
      }
      // oxlint-disable-next-line typescript/consistent-type-assertions -- SAFETY: every key of `shape` was parsed by its own schema into `out` just above; the compiler cannot follow a loop over keys.
      return ok(out as InferShape<S>)
    },
  }
}

/**
 * Any value, unread: for a field whose contents another decoder reads (or that is kept as it was).
 * Only for files and processes this app wrote itself; never in a channel's parameters.
 */
export const unknown: Schema<unknown> = {
  node: { type: 'unknown' },
  parse: input => ok(input),
}

/** A JSON object used as a map: every key a string, every value read by `value`. */
export const record = <T>(value: Schema<T>): Schema<{ readonly [key: string]: T }> => ({
  node: { type: 'record', value: value.node },
  parse: (input, path = '') => {
    if (!isRecord(input)) return fail(path, `expected an object, got ${describe(input)}`)
    const out: { [key: string]: T } = {}
    for (const [key, item] of Object.entries(input)) {
      const parsed = value.parse(item, path ? `${path}.${key}` : key)
      if (!parsed.ok) return parsed
      out[key] = parsed.value
    }
    return ok(out)
  },
})

/** Any JSON object, its fields unread: the start of a decoder that reads them one by one. */
export const jsonObject: Schema<JsonRecord> = record(unknown)

/** The items of an array that `item` accepts; the others are dropped (files another build wrote). */
export const someOf = <T>(item: Schema<T>): Schema<readonly T[]> => ({
  node: { type: 'array', item: item.node, max: Number.MAX_SAFE_INTEGER },
  parse: (input, path = '') => {
    if (!Array.isArray(input)) return fail(path, `expected an array, got ${describe(input)}`)
    const out: T[] = []
    for (const element of input) {
      const parsed = item.parse(element)
      if (parsed.ok) out.push(parsed.value)
    }
    return ok(out)
  },
})

/**
 * What `inner` reads, or `fallback` when the field is absent or `inner` refuses it: for one field of
 * a file another build wrote, where one bad field must not lose the others.
 */
export const withDefault = <T>(inner: Schema<T>, fallback: T): Defaulted<T> => ({
  node: inner.node,
  fallback,
  parse: (input, path = '') => {
    const parsed = inner.parse(input, path)
    return parsed.ok ? parsed : ok(fallback)
  },
})

/**
 * JSON text read by `schema`: the one `JSON.parse` for the desktop app's files, child processes'
 * output and stored values (rule 2 in plans/types-ts.md).
 */
export function parseJsonText<T>(schema: Schema<T>, text: string): Parsed<T> {
  let value: unknown
  try {
    value = JSON.parse(text)
  } catch (error) {
    return fail('', `not JSON (${error instanceof Error ? error.message : String(error)})`)
  }
  return schema.parse(value)
}

/** An object with exactly these keys: what a renderer sends (an unknown key is refused). */
export const object = <S extends Shape>(shape: S): Schema<InferShape<S>> => objectOf(shape, true)

/**
 * An object with at least these keys; others are dropped. For what this app wrote itself and reads
 * back (boot facts, files in userData), where another build of the app may have added keys.
 */
export const looseObject = <S extends Shape>(shape: S): Schema<InferShape<S>> => objectOf(shape, false)
