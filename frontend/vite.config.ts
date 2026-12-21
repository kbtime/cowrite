import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'

const backend = {
  target: process.env.COWRITE_API_PROXY || 'http://127.0.0.1:8092',
  changeOrigin: false,
}

export default defineConfig(({ command }) => ({
  base: command === 'build' ? '/__COWRITE_BASE__/' : '/',
  plugins: [vue()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: { '/api': backend },
  },
  test: {
    environment: 'happy-dom',
    clearMocks: true,
    include: ['tests/**/!(*._*).test.ts'],
    exclude: ['**/._*', '**/node_modules/**'],
  },
  build: {
    outDir: 'dist',
    rollupOptions: {
      output: {
        inlineDynamicImports: true,
      },
    },
  },
}))
