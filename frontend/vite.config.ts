import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

const target = process.env.TWIN_API || 'http://127.0.0.1:8000'
export default defineConfig({
  plugins: [vue()],
  base: '/studio/',
  define: { __WORKBENCH__: JSON.stringify(process.env.NODE_ENV === 'development' ? target : '/') },
  server: {
    host: '127.0.0.1',
    proxy: { '/api': target, '/ws': { target, ws: true } },
  },
  build: { outDir: '../twin_app/web/studio', emptyOutDir: true },
})
