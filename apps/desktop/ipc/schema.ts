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
  | {
      readonly type: 'object'
      readonly fields: Readonly<Record<string, Node>>
      readonly optional: readonly string[]
    }

export interface Schema<T> {
  readonly node: Node
  readonly parse: (input: unknown, path?: string) => Parsed<T>
}

/** Marks an object field that may be absent. Only meaningful inside `object()`. */
export interface Optional<T> extends Schema<T> {
  readonly optional: true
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

export const literal = <const V extends readonly (string | number | boolean)[]>(
  ...values: V
): Schema<V[number]> => ({
  node: { type: 'literal', values },
  parse: (input, path = '') =>
    values.includes(input as V[number])
      ? ok(input as V[number])
      : fail(path, `expected one of ${values.map(v => JSON.stringify(v)).join(', ')}`),
})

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

const isPlainObject = (input: unknown): input is Record<string, unknown> =>
  typeof input === 'object' && input !== null && !Array.isArray(input)

export const object = <S extends Shape>(shape: S): Schema<InferShape<S>> => {
  const entries = Object.entries(shape)
  return {
    node: {
      type: 'object',
      fields: Object.fromEntries(entries.map(([key, field]) => [key, field.node])),
      optional: entries.filter(([, field]) => 'optional' in field).map(([key]) => key),
    },
    parse: (input, path = '') => {
      if (!isPlainObject(input)) return fail(path, `expected an object, got ${describe(input)}`)
      for (const key of Object.keys(input)) {
        if (!Object.hasOwn(shape, key)) return fail(path, `unknown key ${JSON.stringify(key)}`)
      }
      const out: Record<string, unknown> = {}
      for (const [key, field] of entries) {
        const at = path ? `${path}.${key}` : key
        if (!Object.hasOwn(input, key) || input[key] === undefined) {
          if ('optional' in field) continue
          return fail(at, 'is required')
        }
        const parsed = field.parse(input[key], at)
        if (!parsed.ok) return parsed
        out[key] = parsed.value
      }
      return ok(out as InferShape<S>)
    },
  }
}
