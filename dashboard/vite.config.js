import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// Frontend: http://localhost:<FRONTEND_DEV_PORT>  |  Proxy /api → localhost:<apiPort>
//
// Windows PowerShell (must cd into dashboard — folder that contains package.json):
//   cd dashboard
//   $env:SRM_API_PORT="4000"; $env:SRM_DASHBOARD_PORT="3001"; npm run dev
// (no spaces around = in $env:NAME="value")
//
// Bash/macOS:
//   cd dashboard && SRM_API_PORT=4000 SRM_DASHBOARD_PORT=3001 npm run dev
const FRONTEND_DEV_PORT = 8080
const dashboardPort = Number(process.env.SRM_DASHBOARD_PORT || FRONTEND_DEV_PORT)
const apiPort = process.env.SRM_API_PORT || '5055'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: dashboardPort,
    strictPort: false,
    proxy: {
      '/api': `http://localhost:${apiPort}`,
    },
  },
})
