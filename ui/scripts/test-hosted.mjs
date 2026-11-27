// Clips Kitty Fire Kitty's page modules (src/renderer/src/hosted), tested under Node.
//
// Each src/renderer/src/hosted/__tests__/*.test.ts is bundled with esbuild
// (already in node_modules through Vite) and run. A test file can set the
// build-time values it runs with on its first line:
//   // env: {"VITE_HOSTED": "1", "DEV": true, "VITE_FAKE_AI": "1"}
// Everything else is off, as in a desktop build.
//
//   node scripts/test-hosted.mjs [out-dir]
//
// Exit code 0 when every test passed.
import { spawnSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const UI = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const TESTS = path.join(UI, 'src', 'renderer', 'src', 'hosted', '__tests__')
const out = path.resolve(process.argv[2] || fs.mkdtempSync(path.join(os.tmpdir(), 'clips-kitty-fire-kitty-tests-')))
fs.mkdirSync(out, { recursive: true })

const BASE_ENV = { DEV: false, PROD: true, MODE: 'test', VITE_HOSTED: '', VITE_FAKE_AI: '' }

let failed = 0
const files = fs.readdirSync(TESTS).filter((f) => f.endsWith('.test.ts')).sort()
for (const file of files) {
  const source = path.join(TESTS, file)
  const first = fs.readFileSync(source, 'utf8').split('\n')[0]
  const match = /^\/\/\s*env:\s*(\{.*\})\s*$/.exec(first)
  const env = { ...BASE_ENV, ...(match ? JSON.parse(match[1]) : {}) }
  const bundle = path.join(out, file.replace(/\.ts$/, '.mjs'))
  await build({
    entryPoints: [source],
    bundle: true,
    platform: 'node',
    format: 'esm',
    target: 'node20',
    outfile: bundle,
    logLevel: 'error',
    define: { 'import.meta.env': JSON.stringify(env) },
    // Some packages still call require(); give the ESM bundle one.
    banner: { js: "import { createRequire as __cr } from 'node:module'; const require = __cr(import.meta.url);" }
  })
  const run = spawnSync(process.execPath, [bundle], { encoding: 'utf8', timeout: 120000 })
  process.stdout.write(run.stdout)
  process.stderr.write(run.stderr)
  if (run.status !== 0) {
    failed += 1
    console.log(`FAILED ${file}`)
  }
}
console.log(failed ? `${failed} of ${files.length} test files failed` : `all ${files.length} test files passed`)
process.exitCode = failed ? 1 : 0
