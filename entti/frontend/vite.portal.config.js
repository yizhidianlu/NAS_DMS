import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
export default defineConfig({
  plugins: [vue()],
  server: { host: '127.0.0.1', port: 5186, proxy: { '/portal-api': 'http://127.0.0.1:18086' } },
  build: { outDir: 'dist-portal', chunkSizeWarningLimit: 1200, rollupOptions: { input: 'portal.html' } },
})
