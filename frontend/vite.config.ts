import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  server: {
    host: true,
    headers: { 'X-QueueSense': 'live' },
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/ws': { target: 'http://127.0.0.1:8000', ws: true },
    },
  },
  preview: {
    headers: {},
    proxy: {},
  },
  plugins: [react(), tailwindcss()],
  optimizeDeps: { include: ['three'] },
  resolve: {
    alias: [
      {
        find: /^three$/,
        replacement: decodeURIComponent(new URL('./src/three.js', import.meta.url).pathname).replace(
          /^\/(?=[A-Z]:)/i,
          '',
        ),
      },
    ],
  },
  build: {
    rollupOptions: {
      output: {
        // Vite 8 groups transitive dependencies into the first matching
        // manual chunk by default. Keep Three's two builds independent.
        codeSplitting: {
          includeDependenciesRecursively: false,
          groups: [
            { name: 'three-core', test: /three[.]core[.]js/ },
            { name: 'three', test: /three[.]module[.]js|src[/]three[.]js/ },
            { name: 'r3f', test: /@react-three[/]|[/]three-stdlib[/]|react-reconciler/ },
            { name: 'motion', test: /framer-motion|[/]motion-/ },
            { name: 'vendor', test: /node_modules/ },
          ],
        },
      },
    },
  },
})
