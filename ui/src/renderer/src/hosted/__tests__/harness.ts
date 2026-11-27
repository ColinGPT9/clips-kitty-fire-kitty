/** A very small test runner for the hosted modules (ui/scripts/test-hosted.mjs
 *  bundles each *.test.ts and runs it under Node). */
const tests: [string, () => unknown][] = []

export function test(name: string, fn: () => unknown): void {
  tests.push([name, fn])
}

export async function run(): Promise<void> {
  let failed = 0
  for (const [name, fn] of tests) {
    try {
      await fn()
      console.log(`ok ${name}`)
    } catch (e) {
      failed += 1
      console.log(`FAILED ${name}`)
      console.log(e instanceof Error ? e.stack || e.message : String(e))
    }
  }
  if (failed) process.exitCode = 1
}

/** A promise that never settles (a device that never answers). */
export function never<T>(): Promise<T> {
  return new Promise<T>(() => undefined)
}
