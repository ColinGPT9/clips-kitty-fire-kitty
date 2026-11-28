// env: {}
/** toFirebaseSchema against every pipeline schema and every tool the web
 *  demo offers (the fixtures are the live Python values; the pytest side,
 *  tests/test_ui_hosted_core.py, checks they still match). */
import assert from 'node:assert/strict'
import { decodeJsonArgs, toFirebaseSchema, toolDeclarations, type FirebaseSchema } from '../schema'
import pipeline from './pipelineSchemas.json'
import tools from './toolSchemas.json'
import { run, test } from './harness'

const KEYS = new Set(['type', 'description', 'nullable', 'format', 'enum', 'items', 'properties', 'required', 'anyOf'])
const TYPES = new Set(['string', 'number', 'integer', 'boolean', 'array', 'object'])

/** What the Gemini Developer API accepts, as far as these schemas go. */
function checkGemini(s: FirebaseSchema, where: string): void {
  for (const key of Object.keys(s)) assert.ok(KEYS.has(key), `${where}: ${key} is not a Gemini key`)
  if (s.anyOf) {
    assert.ok(s.anyOf.length > 1, `${where}: anyOf of one`)
    s.anyOf.forEach((x, i) => checkGemini(x, `${where}.anyOf[${i}]`))
    return
  }
  assert.ok(s.type && TYPES.has(s.type), `${where}: type ${s.type}`)
  if (s.format) assert.ok(['enum', 'date-time'].includes(s.format), `${where}: format ${s.format}`)
  if (s.enum) {
    assert.equal(s.type, 'string', `${where}: enum on ${s.type}`)
    assert.ok(s.enum.every((x) => typeof x === 'string'))
  }
  if (s.type === 'array') {
    assert.ok(s.items, `${where}: array with no items`)
    checkGemini(s.items!, `${where}[]`)
  } else assert.equal(s.items, undefined, `${where}: items on ${s.type}`)
  if (s.type === 'object') {
    const names = Object.keys(s.properties ?? {})
    assert.ok(names.length, `${where}: object with no properties`)
    for (const r of s.required ?? []) assert.ok(names.includes(r), `${where}: required ${r} missing`)
    for (const n of names) checkGemini(s.properties![n], `${where}.${n}`)
  } else {
    assert.equal(s.properties, undefined, `${where}: properties on ${s.type}`)
    assert.equal(s.required, undefined, `${where}: required on ${s.type}`)
  }
}

/** Same property names, types and required lists as the plain schema. */
function sameShape(plain: Record<string, unknown>, got: FirebaseSchema, where: string): void {
  assert.equal(got.type, plain.type, `${where}: type`)
  if (plain.type === 'object') {
    const props = plain.properties as Record<string, Record<string, unknown>>
    assert.deepEqual(Object.keys(got.properties ?? {}), Object.keys(props), `${where}: names`)
    assert.deepEqual(got.required ?? [], plain.required ?? [], `${where}: required`)
    for (const n of Object.keys(props)) sameShape(props[n], got.properties![n], `${where}.${n}`)
  }
  if (plain.type === 'array') sameShape(plain.items as Record<string, unknown>, got.items!, `${where}[]`)
  if (plain.enum) assert.deepEqual(got.enum, plain.enum, `${where}: enum`)
}

for (const [name, schema] of Object.entries(pipeline as Record<string, Record<string, unknown>>)) {
  test(`pipeline schema ${name} converts for cloud Gemini`, () => {
    const paths: string[] = []
    const got = toFirebaseSchema(schema, paths)
    checkGemini(got, name)
    sameShape(schema, got, name)
    assert.deepEqual(paths, [], 'no free-form objects in a pipeline schema')
    assert.ok(!JSON.stringify(got).includes('additionalProperties'))
  })
}

test('every offered tool becomes a valid function declaration', () => {
  const { declarations, jsonPaths } = toolDeclarations(tools as { name: string; description: string; inputSchema: unknown }[])
  assert.equal(declarations.length, tools.length)
  for (const d of declarations) {
    assert.match(d.name, /^[A-Za-z_][A-Za-z0-9_-]{0,63}$/)
    assert.ok(d.description.length > 0)
    if (d.parameters) {
      assert.equal(d.parameters.type, 'object')
      checkGemini(d.parameters, d.name)
    }
  }
  // Tools with nothing to pass get no parameters at all.
  for (const name of ['list_videos', 'queue_status', 'woopsocial_status']) {
    assert.equal(declarations.find((d) => d.name === name)?.parameters, undefined, name)
  }
  // queue_video's free-form pipeline settings travel as JSON text.
  assert.ok(jsonPaths.queue_video?.includes('pipeline.settings'), JSON.stringify(jsonPaths.queue_video))
})

test('the web demo offers no HyperFrames tools', () => {
  const names = (tools as { name: string }[]).map((t) => t.name)
  for (const name of ['hyperframes_catalog', 'hyperframes_guide', 'add_animation', 'remove_animations']) {
    assert.ok(!names.includes(name), name)
  }
})

test('a free-form object argument becomes JSON text', () => {
  const { declarations, jsonPaths } = toolDeclarations([
    {
      name: 'free_form',
      description: 'A tool with a free-form object.',
      inputSchema: { type: 'object', properties: { clip_id: { type: 'integer' }, variables: { type: 'object' } } }
    }
  ])
  assert.deepEqual(jsonPaths.free_form, ['variables'])
  const vars = declarations[0].parameters!.properties!.variables
  assert.equal(vars.type, 'string')
  assert.match(vars.description ?? '', /JSON text/)
})

test('JSON-text arguments come back as objects', () => {
  const args = decodeJsonArgs({ clip_id: 3, variables: '{"name": "GG WP"}' }, ['variables'])
  assert.deepEqual(args, { clip_id: 3, variables: { name: 'GG WP' } })
  const nested = decodeJsonArgs({ pipeline: { id: 'x', settings: '{"a": 1}' } }, ['pipeline.settings'])
  assert.deepEqual(nested, { pipeline: { id: 'x', settings: { a: 1 } } })
  // Not JSON: left as written, for the engine to refuse in plain words.
  assert.deepEqual(decodeJsonArgs({ variables: 'GG' }, ['variables']), { variables: 'GG' })
  assert.deepEqual(decodeJsonArgs({ a: 1 }, undefined), { a: 1 })
})

test('shapes Gemini refuses are rewritten', () => {
  assert.deepEqual(toFirebaseSchema({ type: ['string', 'null'] }), { type: 'string', nullable: true })
  assert.deepEqual(toFirebaseSchema({ type: 'integer', enum: [1, 2] }), { type: 'integer' })
  assert.deepEqual(toFirebaseSchema({ type: 'string', format: 'uri' }), { type: 'string' })
  assert.deepEqual(toFirebaseSchema({ type: 'string', format: 'date-time' }), { type: 'string', format: 'date-time' })
  assert.deepEqual(toFirebaseSchema({ type: 'number', minimum: 0, maximum: 100 }), { type: 'number' })
  assert.deepEqual(toFirebaseSchema({ anyOf: [{ type: 'string' }, { type: 'null' }] }), { type: 'string', nullable: true })
  assert.deepEqual(toFirebaseSchema({ type: 'array' }), { type: 'array', items: { type: 'string' } })
  assert.deepEqual(
    toFirebaseSchema({ type: 'object', properties: { a: { type: 'string' } }, required: ['a', 'gone'] }),
    { type: 'object', properties: { a: { type: 'string' } }, required: ['a'] }
  )
})

void run()
