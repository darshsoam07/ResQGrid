import fs from 'node:fs'
import path from 'node:path'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

function swVersionPlugin() {
  return {
    name: 'resqgrid-sw-version',
    closeBundle() {
      const swPath = path.resolve(process.cwd(), 'dist', 'sw.js')
      if (!fs.existsSync(swPath)) return
      const version = process.env.BUILD_VERSION || Date.now().toString(36)
      const content = fs.readFileSync(swPath, 'utf8')
      fs.writeFileSync(swPath, content.replaceAll('__RESQGRID_SW_VERSION__', version), 'utf8')
    },
  }
}

export default defineConfig({
  plugins: [react(), swVersionPlugin()],
  server: { port: 5173, proxy: { '/api': 'http://localhost:8000', '/ws': { target: 'ws://localhost:8000', ws: true }, '/health': 'http://localhost:8000', '/metrics': 'http://localhost:8000' } }
})
