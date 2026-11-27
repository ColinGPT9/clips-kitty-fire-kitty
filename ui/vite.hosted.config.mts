/** Builds Clips Kitty Fire Kitty, the hosted web page (`npm run build:hosted`).
 *
 *  A second entry beside the desktop app: `src/renderer/hosted.html` and
 *  `src/renderer/src/hosted/main.hosted.tsx`. The Electron build
 *  (electron.vite.config.ts) never reads this file and never sees that entry,
 *  so the desktop app is unchanged.
 *
 *  - Out: `ui/dist-hosted`, which firebase.json serves. Git-ignored.
 *  - Static files (favicon, icons, the Open Graph image): `ui/public-hosted`.
 *  - Settings: `ui/.env.hosted.local` (git-ignored; the names are in
 *    `ui/.env.hosted.example`). Read because the mode is `hosted`.
 *  - No CSP relaxer: the page's Content-Security-Policy comes from the
 *    firebase.json headers, not from a meta tag.
 *  - `import.meta.env.VITE_HOSTED` is '1' in this build only. Shared files
 *    (lib/api.ts, lib/chatTransport.ts, lib/useEvents.ts) switch on it.
 *
 *  The fake AI (hosted/fakeAi.ts) is for the dev server only. A build with
 *  VITE_FAKE_AI or VITE_FAKE_APPCHECK_TOKEN set stops here, so a fake can
 *  never reach the page the judges open.
 *
 *  The page's address: VITE_SITE_URL (https://<project-id>.web.app/) fills
 *  every __CANONICAL_URL__ in hosted.html (the canonical link, og:url, the
 *  JSON-LD url and image) and makes og:image and twitter:image absolute, so
 *  search engines and AI assistants tie the page to Clips Kitty. Unset, the
 *  canonical link and og:url are left out and the rest stays relative.
 *
 *  `.mts` for the same reason as vite.config.mts: @tailwindcss/vite is
 *  ESM-only and package.json has no "type": "module".
 */

import { fileURLToPath } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv, type Plugin } from 'vite'

const UI = fileURLToPath(new URL('.', import.meta.url))
const FAKES = ['VITE_FAKE_AI', 'VITE_FAKE_APPCHECK_TOKEN']

/** The page's own address, or '' when not set. Only an https (or local
 *  http) URL is taken, always with one slash at the end. */
function siteUrl(raw: string | undefined): string {
  const v = (raw ?? '').trim()
  if (!v) return ''
  let u: URL
  try {
    u = new URL(v)
  } catch {
    throw new Error(`VITE_SITE_URL is not a URL: ${v}`)
  }
  const local = u.hostname === '127.0.0.1' || u.hostname === 'localhost'
  if (u.protocol !== 'https:' && !(local && u.protocol === 'http:')) {
    throw new Error('VITE_SITE_URL must start with https://')
  }
  return u.origin + (u.pathname.endsWith('/') ? u.pathname : u.pathname + '/')
}

function canonical(site: string): Plugin {
  return {
    name: 'clips-kitty-fire-kitty-canonical',
    transformIndexHtml(html) {
      const lines = html.split(/\r?\n/).filter((line) => {
        if (line.includes('deploy/ replaces __CANONICAL_URL__')) return false
        // With no address, a canonical link or og:url would point nowhere.
        if (!site && line.includes('__CANONICAL_URL__') && /canonical|og:url/.test(line)) return false
        return true
      })
      const out = lines.join('\n')
      if (!site) return out.replace(/__CANONICAL_URL__/g, '/')
      return out
        .replace(/__CANONICAL_URL__/g, site)
        .replace(/content="\/og-image\.png"/g, `content="${site}og-image.png"`)
    }
  }
}

export default defineConfig(({ command, mode }) => {
  const site = siteUrl({ ...loadEnv(mode, UI, 'VITE_'), ...process.env }.VITE_SITE_URL)
  if (command === 'build') {
    const env = { ...loadEnv(mode, UI, 'VITE_'), ...process.env }
    const set = FAKES.filter((name) => (env[name] ?? '') !== '')
    if (set.length) {
      throw new Error(
        `build:hosted refuses to build with ${set.join(' and ')} set. ` +
          'The fake AI is for the dev server only. Remove it from the environment ' +
          'and from ui/.env.hosted.local, then build again.'
      )
    }
  }
  return {
    root: 'src/renderer',
    envDir: UI,
    publicDir: fileURLToPath(new URL('./public-hosted', import.meta.url)),
    plugins: [react(), tailwindcss(), canonical(site)],
    define: {
      'import.meta.env.VITE_HOSTED': JSON.stringify('1')
    },
    build: {
      outDir: fileURLToPath(new URL('./dist-hosted', import.meta.url)),
      emptyOutDir: true,
      rollupOptions: {
        input: fileURLToPath(new URL('./src/renderer/hosted.html', import.meta.url))
      }
    },
    server: {
      // Local only. Pass --port 5181..5189 on the command line.
      host: '127.0.0.1',
      strictPort: true
    },
    preview: {
      host: '127.0.0.1',
      strictPort: true
    }
  }
})
