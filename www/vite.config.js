import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// DocMaster UI — Vite configuration
// Output: www/dist/ → deployed to /opt/docmaster/www/
// STRICT RULE: Zero CDN dependency — all assets vendored
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: 'dist',
    assetsDir: 'assets',
    // Ensure no external CDN references survive the build
    rollupOptions: {
      output: {
        manualChunks: undefined,
      },
    },
  },
  server: {
    port: 3000,
    proxy: {
      // dm-core (systemd/dm-core.service) runs uvicorn directly on 8443 with
      // no --ssl-keyfile/--ssl-certfile — plain HTTP today, no TLS-terminating
      // reverse proxy exists yet in this repo. Match that, or the dev proxy's
      // TLS handshake against a plaintext backend fails with a 500. Revisit
      // this once Phase 4/6 adds a TLS termination layer in front of 8443.
      '/dm': {
        target: 'http://localhost:8443',
        changeOrigin: true,
      },
    },
  },
})
