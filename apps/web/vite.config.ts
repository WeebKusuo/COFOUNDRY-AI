import { readFileSync } from 'node:fs';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

const BUILD_ID_PATTERN = /^[A-Za-z0-9._:+-]{1,64}$/;

/**
 * Build identifier sent with browser error reports (POST /api/v1/client-errors accepts 1-64
 * characters of [A-Za-z0-9._:+-]): COFOUNDRY_BUILD_ID when set (a release tag or commit),
 * otherwise web-<package version>, plus the short commit in CI (GITHUB_SHA).
 */
function buildId(): string {
  const fromEnv = process.env.COFOUNDRY_BUILD_ID;
  if (fromEnv && BUILD_ID_PATTERN.test(fromEnv)) return fromEnv;
  let version = '0';
  try {
    const pkg = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8')) as {
      version?: unknown;
    };
    if (typeof pkg.version === 'string') version = pkg.version;
  } catch {
    // An unreadable package.json only makes the id less specific.
  }
  const sha = process.env.GITHUB_SHA?.slice(0, 12);
  const id = sha ? `web-${version}+${sha}` : `web-${version}`;
  return BUILD_ID_PATTERN.test(id) ? id : 'web';
}

// Same-origin contract (Section 22): the browser only ever calls relative /api/v1 URLs.
// In development Vite proxies /api to the FastAPI backend (apps/api) on localhost:5000; the
// Origin header stays http://localhost:5173, which must equal APP_ORIGIN.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  define: {
    __COFOUNDRY_BUILD_ID__: JSON.stringify(buildId()),
  },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': { target: 'http://localhost:5000', changeOrigin: false },
    },
  },
  preview: { port: 4173, strictPort: true },
  build: {
    outDir: 'dist',
    // Maps are generated for debugging but not referenced from the shipped bundle.
    sourcemap: 'hidden',
    // Never inline assets as data: URIs — the production CSP allows fonts from 'self' only.
    assetsInlineLimit: 0,
    // The Monaco editor chunk (~2.6 MB, ~0.7 MB gzip) is loaded lazily only in the coding round.
    chunkSizeWarningLimit: 3000,
  },
});
