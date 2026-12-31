import path from 'node:path'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig, type ProxyOptions } from 'vite'

const target = 'http://localhost:8000'

// Browser navigations (Accept: text/html) get the SPA; only fetch/XHR reaches the backend.
const spaBypass: ProxyOptions['bypass'] = (req) =>
  req.headers.accept?.includes('text/html') ? '/index.html' : undefined

const backendPaths = ['/auth', '/api', '/dashboard', '/alerts', '/incidents', '/chat', '/ask', '/admin', '/teams', '/tickets', '/devices',
  // The backend serves pages at these two paths; browser navigations must get the SPA (forgot-password has no backend page).
  '/accept-invite', '/reset-password']

const proxy: Record<string, ProxyOptions> = Object.fromEntries(
  backendPaths.map((p) => [p, { target, changeOrigin: true, bypass: spaBypass }]),
)
proxy['/socket.io'] = { target, changeOrigin: false, ws: true }

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(import.meta.dirname, './src') } },
  server: { port: 5173, proxy },
})
