// Checks a value received from the server against a generated shape, once, at the wire, and
// returns it as the generated type. Unknown object keys are ignored (a newer server may add fields);
// a wrong type, a missing field or an unknown tag is an error naming the path.
//
// The step from `unknown` to a typed value is the assertion `assertShape`: it holds because
// `contract.ts` generates the shape and the type of every name from the same Python definition.

import { SHAPES, type Shape, type TypeName, type Types } from './contract'

export class ShapeError extends Error {
  constructor(
    readonly path: string,
    readonly problem: string,
  ) {
    super(`${path}: ${problem}`)
  }
}

type JsonRecord = { readonly [key: string]: unknown }

function isRecord(value: unknown): value is JsonRecord {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function record(value: unknown, path: string): JsonRecord {
  if (!isRecord(value)) throw new ShapeError(path, 'expected an object')
  return value
}

function check(shape: Shape, value: unknown, path: string): void {
  switch (shape.t) {
    case 'str':
      if (typeof value !== 'string') throw new ShapeError(path, 'expected a string')
      return
    case 'int':
      if (!Number.isInteger(value)) throw new ShapeError(path, 'expected an integer')
      return
    case 'num':
      if (typeof value !== 'number') throw new ShapeError(path, 'expected a number')
      return
    case 'bool':
      if (typeof value !== 'boolean') throw new ShapeError(path, 'expected a boolean')
      return
    case 'null':
      if (value !== null) throw new ShapeError(path, 'expected null')
      return
    case 'json':
      return
    case 'lit':
      if (!shape.v.some((literal) => literal === value)) {
        throw new ShapeError(path, `expected one of ${JSON.stringify(shape.v)}`)
      }
      return
    case 'arr':
      if (!Array.isArray(value)) throw new ShapeError(path, 'expected an array')
      for (let index = 0; index < value.length; index += 1) check(shape.of, value[index], `${path}[${index}]`)
      return
    case 'map':
      for (const [key, item] of Object.entries(record(value, path))) check(shape.of, item, `${path}.${key}`)
      return
    case 'union': {
      const problems: string[] = []
      for (const option of shape.of) {
        try {
          check(option, value, path)
          return
        } catch (error) {
          if (!(error instanceof ShapeError)) throw error
          problems.push(error.problem)
        }
      }
      throw new ShapeError(path, problems.join(' or '))
    }
    case 'ref':
      check(SHAPES[shape.name], value, path)
      return
    case 'obj': {
      const fields = record(value, path)
      for (const [name, field, required] of shape.fields) {
        if (!(name in fields)) {
          if (required) throw new ShapeError(`${path}.${name}`, 'missing')
          continue
        }
        check(field, fields[name], `${path}.${name}`)
      }
      return
    }
    case 'tagged': {
      const kind = record(value, path)['kind']
      const variant = typeof kind === 'string' ? shape.of[kind] : undefined
      if (variant === undefined) throw new ShapeError(`${path}.kind`, `unknown kind ${JSON.stringify(kind)}`)
      check(SHAPES[variant], value, path)
      return
    }
    default: {
      const _exhaustive: never = shape
      return _exhaustive
    }
  }
}

/** Throws `ShapeError` unless `value` has the shape of the generated type `name`. */
export function assertShape<N extends TypeName>(name: N, value: unknown, path = '$'): asserts value is Types[N] {
  check(SHAPES[name], value, path)
}

/** `value` as the generated type `name`, or a `ShapeError`. */
export function decode<N extends TypeName>(name: N, value: unknown): Types[N] {
  assertShape(name, value)
  return value
}
