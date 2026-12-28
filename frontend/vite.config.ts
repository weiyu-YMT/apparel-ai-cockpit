import path from 'node:path'
import { fileURLToPath, URL } from 'node:url'
import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig(({ mode }) => {
  // Merge root ../.env fallback with local frontend/.env* (local overrides root)
  const rootEnv = loadEnv(mode, path.resolve(process.cwd(), '..'), '')
  const localEnv = loadEnv(mode, process.cwd(), '')
  const env = { ...rootEnv, ...localEnv }

  const backendPort = env.BACKEND_PORT || '8001'
  const backendTarget = env.VITE_BACKEND_TARGET || `http://127.0.0.1:${backendPort}`
  const parsedPort = Number(env.FRONTEND_PORT || 5174)
  const devPort = Number.isFinite(parsedPort) && parsedPort > 0 ? parsedPort : 5174

  return {
    plugins: [vue()],
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url)),
      },
    },
    build: {
      rollupOptions: {
        output: {
          manualChunks(id: string) {
            if (!id.includes('node_modules')) {
              return undefined
            }
            if (id.includes('/echarts/') || id.includes('/zrender/')) {
              return 'echarts'
            }
            if (id.includes('/element-plus/') || id.includes('/@element-plus/')) {
              return 'element-plus'
            }
            if (
              id.includes('/vue/') ||
              id.includes('/@vue/') ||
              id.includes('/vue-router/') ||
              id.includes('/pinia/')
            ) {
              return 'vue-vendor'
            }
            return undefined
          },
        },
      },
    },
    server: {
      host: '0.0.0.0',
      port: devPort,
      strictPort: true,
      proxy: {
        '/api': {
          target: backendTarget,
          changeOrigin: true,
        },
        '/healthz': {
          target: backendTarget,
          changeOrigin: true,
        },
      },
    },
  }
})
