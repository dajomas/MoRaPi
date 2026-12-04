import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// The build goes straight into ../static, which Flask (web_track.py) serves.
// During `npm run dev`, API calls are proxied to a running `model_track.py -f web`.
export default defineConfig({
  plugins: [vue()],
  base: '/static/',
  build: {
    outDir: '../static',
    emptyOutDir: true,
  },
  server: {
    proxy: {
      '/api': { target: 'http://localhost:5000', changeOrigin: true },
    },
  },
})
