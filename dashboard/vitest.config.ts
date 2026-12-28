import { defineConfig } from 'vitest/config'

// Vitest 只跑纯逻辑单测（modelTiers / utils / 语言包对称性），不依赖真实浏览器。
export default defineConfig({
  test: {
    environment: 'node',
    include: ['src/__tests__/**/*.test.ts'],
    setupFiles: ['./src/__tests__/setup.ts'],
  },
})
