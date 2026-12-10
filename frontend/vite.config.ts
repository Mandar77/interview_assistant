/**
 * Vite Configuration (Simplified)
 * Location: frontend/vite.config.ts
 */

import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [react()],
  build: {
    // Lighthouse flags the bundle for missing source maps, and it is right:
    // without them a production stack trace is a column number in a minified
    // file. The source is already public on GitHub, so these expose nothing
    // that is not already readable, and .map files are only fetched when
    // devtools are open -- no cost to an ordinary visitor.
    sourcemap: true,
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})