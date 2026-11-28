/** Plain JSON Schema (as the pipeline and the MCP tools write it) to the
 *  schema Firebase AI Logic sends to cloud Gemini (design section 2, step 3).
 *
 *  Kept: type, properties, items, required, enum, description, nullable,
 *  anyOf, and format only where the Gemini Developer API takes it ('enum',
 *  'date-time'). Dropped: additionalProperties, minimum and the rest.
 *
 *  Three shapes Gemini refuses are rewritten:
 *  - `type: ['string', 'null']` becomes `type: 'string', nullable: true`;
 *  - an enum on a non-string type is dropped (Gemini enums are strings);
 *  - an object with no properties (a free-form one, like queue_video's
 *    `pipeline.settings`) becomes a string holding JSON, and its path is returned so
 *    the call's arguments can be turned back into an object
 *    (`decodeJsonArgs`). A tool with no arguments gets no `parameters`.
 *
 *  The device path gets the plain schema as it is (`responseConstraint`).
 *  No imports, so tests run it with nothing else. */

type Json = Record<string, unknown>

/** The Firebase shape (a SchemaRequest from firebase/ai, written loosely so
 *  this file needs no import). */
export interface FirebaseSchema {
  type?: 'string' | 'number' | 'integer' | 'boolean' | 'array' | 'object'
  description?: string
  nullable?: boolean
  format?: string
  enum?: string[]
  items?: FirebaseSchema
  properties?: Record<string, FirebaseSchema>
  required?: string[]
  anyOf?: FirebaseSchema[]
}

const TYPES = new Set(['string', 'number', 'integer', 'boolean', 'array', 'object'])
const FORMATS = new Set(['enum', 'date-time'])
export const JSON_TEXT_NOTE = 'Write it as JSON text, like {"name": "GG WP"}.'

function isObj(v: unknown): v is Json {
  return typeof v === 'object' && v !== null && !Array.isArray(v)
}

function convert(node: unknown, path: string, jsonPaths: string[]): FirebaseSchema {
  if (!isObj(node)) return { type: 'string' }
  const out: FirebaseSchema = {}
  let type = node.type
  let nullable = node.nullable === true
  if (Array.isArray(type)) {
    const real = type.filter((x) => x !== 'null')
    if (real.length !== type.length) nullable = true
    type = real[0]
  }
  if ('const' in node && node.const !== undefined && type === undefined) type = typeof node.const
  if (typeof node.description === 'string' && node.description) out.description = node.description

  if (Array.isArray(node.anyOf) && node.anyOf.length && type === undefined) {
    const parts = node.anyOf.filter((x) => !(isObj(x) && x.type === 'null'))
    if (parts.length !== node.anyOf.length) nullable = true
    if (parts.length === 1) {
      const one = convert(parts[0], path, jsonPaths)
      return { ...one, ...(out.description ? { description: out.description } : {}), ...(nullable ? { nullable: true } : {}) }
    }
    out.anyOf = parts.map((x) => convert(x, path, jsonPaths))
    if (nullable) out.nullable = true
    return out
  }

  if (typeof type !== 'string' || !TYPES.has(type)) type = 'string'
  out.type = type as FirebaseSchema['type']
  if (nullable) out.nullable = true
  if (typeof node.format === 'string' && FORMATS.has(node.format)) out.format = node.format

  if (type === 'string') {
    const values = Array.isArray(node.enum) ? node.enum : 'const' in node ? [node.const] : null
    if (values && values.length && values.every((x) => typeof x === 'string')) out.enum = values as string[]
  } else if (type === 'array') {
    out.items = convert(node.items ?? { type: 'string' }, `${path}[]`, jsonPaths)
  } else if (type === 'object') {
    const props = isObj(node.properties) ? node.properties : {}
    const names = Object.keys(props)
    if (!names.length) {
      // Gemini refuses an object with no properties: JSON text instead.
      jsonPaths.push(path)
      return {
        type: 'string',
        description: [out.description, JSON_TEXT_NOTE].filter(Boolean).join(' '),
        ...(nullable ? { nullable: true } : {})
      }
    }
    out.properties = {}
    for (const name of names) {
      out.properties[name] = convert(props[name], path ? `${path}.${name}` : name, jsonPaths)
    }
    const required = Array.isArray(node.required)
      ? node.required.filter((x): x is string => typeof x === 'string' && names.includes(x))
      : []
    if (required.length) out.required = required
  }
  return out
}

/** One schema. `jsonPaths` collects the free-form objects turned into JSON
 *  text (dotted, '' for the whole value). */
export function toFirebaseSchema(schema: unknown, jsonPaths: string[] = []): FirebaseSchema {
  return convert(schema, '', jsonPaths)
}

/** A function declaration for Gemini from one MCP tool (tools/list entry). */
export interface ToolDeclaration {
  name: string
  description: string
  parameters?: FirebaseSchema
}

export interface ConvertedTools {
  declarations: ToolDeclaration[]
  /** Per tool, the argument paths sent as JSON text. */
  jsonPaths: Record<string, string[]>
}

export function toolDeclarations(
  tools: { name: string; description?: string; inputSchema?: unknown }[]
): ConvertedTools {
  const declarations: ToolDeclaration[] = []
  const jsonPaths: Record<string, string[]> = {}
  for (const tool of tools) {
    const decl: ToolDeclaration = { name: tool.name, description: tool.description || tool.name }
    const input = tool.inputSchema
    if (isObj(input) && isObj(input.properties) && Object.keys(input.properties).length) {
      const paths: string[] = []
      decl.parameters = toFirebaseSchema(input, paths)
      if (paths.length) jsonPaths[tool.name] = paths
    }
    declarations.push(decl)
  }
  return { declarations, jsonPaths }
}

/** A call's arguments with the JSON-text fields turned back into objects. A
 *  field that isn't valid JSON is left as the model wrote it, and the engine
 *  says what is wrong. */
export function decodeJsonArgs(args: Json, paths: string[] | undefined): Json {
  if (!paths?.length) return args
  const out: Json = JSON.parse(JSON.stringify(args ?? {}))
  for (const path of paths) {
    const keys = path.split('.').filter(Boolean)
    if (!keys.length || keys.some((k) => k.endsWith('[]'))) continue
    let parent: Json | undefined = out
    for (const key of keys.slice(0, -1)) {
      const next: unknown = parent?.[key]
      parent = isObj(next) ? next : undefined
    }
    const last = keys[keys.length - 1]
    if (!parent || typeof parent[last] !== 'string') continue
    try {
      const value = JSON.parse(parent[last] as string)
      if (isObj(value)) parent[last] = value
    } catch {
      /* left as written */
    }
  }
  return out
}
