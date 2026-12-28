// 纯逻辑单测的最小 DOM 桩：lang.ts 在模块加载时会读写 document/localStorage。
const g = globalThis as any
if (!g.localStorage) {
  const data = new Map<string, string>()
  g.localStorage = {
    getItem: (k: string) => (data.has(k) ? data.get(k) : null),
    setItem: (k: string, v: unknown) => { data.set(k, String(v)) },
    removeItem: (k: string) => { data.delete(k) },
    clear: () => { data.clear() },
  }
}
if (!g.document) {
  g.document = {
    documentElement: { lang: '' },
    title: '',
    querySelector: () => null,
    createElement: () => ({}),
    createElementNS: () => ({}),
  }
}
if (!g.navigator) {
  Object.defineProperty(globalThis, 'navigator', {
    value: { languages: ['zh-CN'], language: 'zh-CN' },
    configurable: true,
  })
}
