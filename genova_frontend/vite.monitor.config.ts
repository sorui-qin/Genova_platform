import { fileURLToPath, URL } from 'node:url'
import vue from '@vitejs/plugin-vue'
import autoprefixer from 'autoprefixer'
import tailwind from 'tailwindcss'
import { defineConfig } from 'vite'

const path = (relative: string) => fileURLToPath(new URL(relative, import.meta.url))

export default defineConfig({
  root: path('./monitor'),
  base: '/',
  publicDir: false,
  plugins: [vue()],
  resolve: { alias: { '@': path('./src') } },
  css: {
    postcss: { plugins: [tailwind({ config: path('./tailwind.config.js') }), autoprefixer()] },
  },
  build: {
    outDir: path('./dist-monitor'),
    emptyOutDir: true,
  },
})
