/** The schema Gemini Nano gets, a little tighter than the cloud's.
 *
 *  Measured on the sample video (prep-1128/nano-real.md): with the plain
 *  schema, Gemini Nano often answers fewer items than the prompt asks for.
 *  It wrote titles for 1 of 8 clips in about a third of the title prompts,
 *  skipped windows when scoring them, and gave one search term for a request
 *  where the prompt asks for 3 to 10. Chrome enforces minItems and maxItems
 *  in responseConstraint, so asking for the exact count fixed all three
 *  (0 failures in 47 calls). Cloud Gemini keeps the plain schema.
 *
 *  Only these three prompts change, each found by its purpose and its
 *  schema's shape; anything else, or a prompt whose count can't be read, is
 *  passed through untouched. The input is never changed. */

type Json = Record<string, unknown>

function isObject(v: unknown): v is Json {
  return typeof v === 'object' && v !== null && !Array.isArray(v)
}

/** The array property `name` of an object schema, or null. */
function arrayProp(schema: Json, name: string): Json | null {
  const props = schema.properties
  if (!isObject(props)) return null
  const prop = props[name]
  return isObject(prop) && prop.type === 'array' ? prop : null
}

/** How many lines of the prompt start with this marker. */
export function countBlocks(prompt: string, marker: RegExp): number {
  return (String(prompt ?? '').match(marker) ?? []).length
}

/** "CLIP 0:" blocks in a title prompt, "WINDOW 1 [12.0s - 40.0s]" in a window prompt. */
export const CLIP_BLOCK = /^CLIP \d+/gm
export const WINDOW_BLOCK = /^WINDOW \d+ \[/gm

/** The words a request needs at least and at most (the prompt asks for 3 to 10). */
export const INTENT_TERMS = { min: 3, max: 10 }

/** The device's schema for one bridge prompt. */
export function deviceSchema(
  purpose: string,
  prompt: string,
  schema: Record<string, unknown> | null | undefined
): Record<string, unknown> | null {
  if (!schema) return null
  if (purpose === 'Writing titles' && arrayProp(schema, 'items')) {
    const n = countBlocks(prompt, CLIP_BLOCK)
    if (n > 0) return exactCount(schema, 'items', n)
  }
  if (purpose === 'Picking clips' && arrayProp(schema, 'clips')) {
    const n = countBlocks(prompt, WINDOW_BLOCK)
    if (n > 0) return exactCount(schema, 'clips', n)
  }
  if (purpose === 'Reading your request') {
    const targets = arrayProp(schema, 'targets')
    const item = targets && isObject(targets.items) ? targets.items : null
    if (item && arrayProp(item, 'terms')) {
      const out = structuredClone(schema)
      const terms = arrayProp((arrayProp(out, 'targets') as Json).items as Json, 'terms') as Json
      terms.minItems = INTENT_TERMS.min
      terms.maxItems = INTENT_TERMS.max
      return out
    }
  }
  return schema
}

function exactCount(schema: Json, name: string, n: number): Json {
  const out = structuredClone(schema)
  const arr = arrayProp(out, name) as Json
  arr.minItems = n
  arr.maxItems = n
  return out
}
