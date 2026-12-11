// Checks a value received from the server against a generated shape, once, at the wire.
// Unknown object keys are ignored (a newer server may add fields); a wrong type, a missing
// field or an unknown tag is an error naming the path.

import { SHAPES, type Shape } from './contract'

export class ShapeError extends Error {
  constructor(
    readonly path: string,
    readonly problem: string,
  ) {
    super(`${path}: ${problem}`)
  }
}

export function check(shape: Shape, value: unknown, path = '$'): void {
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
      if (!shape.v.includes(value as string)) throw new ShapeError(path, `expected one of ${JSON.stringify(shape.v)}`)
      return
    case 'arr':
      if (!Array.isArray(value)) throw new ShapeError(path, 'expected an array')
      value.forEach((item, index) => check(shape.of, item, `${path}[${index}]`))
      return
    case 'map':
      for (const [key, item] of Object.entries(object(value, path))) check(shape.of, item, `${path}.${key}`)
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
      check(named(shape.name), value, path)
      return
    case 'obj': {
      const record = object(value, path)
      for (const [name, field, required] of shape.fields) {
        if (!(name in record)) {
          if (required) throw new ShapeError(`${path}.${name}`, 'missing')
          continue
        }
        check(field, record[name], `${path}.${name}`)
      }
      return
    }
    case 'tagged': {
      const kind = object(value, path)['kind']
      const variant = typeof kind === 'string' ? shape.of[kind] : undefined
      if (variant === undefined) throw new ShapeError(`${path}.kind`, `unknown kind ${JSON.stringify(kind)}`)
      check(named(variant), value, path)
      return
    }
  }
}

/** Check `value` against the named generated type and return it typed. */
export function parse<T>(typeName: string, value: unknown): T {
  check(named(typeName), value)
  return value as T
}

function named(name: string): Shape {
  const shape = SHAPES[name]
  if (shape === undefined) throw new Error(`no shape named ${name}`)
  return shape
}

function object(value: unknown, path: string): Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new ShapeError(path, 'expected an object')
  }
  return value as Record<string, unknown>
}
