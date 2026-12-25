function createMemoryStorage(): Storage {
  const store = new Map<string, string>()

  return {
    get length(): number {
      return store.size
    },
    clear(): void {
      store.clear()
    },
    getItem(key: string): string | null {
      return store.has(key) ? (store.get(key) ?? null) : null
    },
    key(index: number): string | null {
      const keys = Array.from(store.keys())
      return keys[index] ?? null
    },
    removeItem(key: string): void {
      store.delete(key)
    },
    setItem(key: string, value: string): void {
      store.set(String(key), String(value))
    },
  }
}

const memoryLocalStorage = createMemoryStorage()
const memorySessionStorage = createMemoryStorage()

// Node v25 内置实验性 localStorage 在未传 --localstorage-file 时缺少标准 Storage 方法，
// 测试初始化阶段统一挂载标准 Web Storage 内存实现。
Object.defineProperty(globalThis, 'localStorage', {
  value: memoryLocalStorage,
  configurable: true,
  writable: true,
})
Object.defineProperty(globalThis, 'sessionStorage', {
  value: memorySessionStorage,
  configurable: true,
  writable: true,
})

if (typeof window !== 'undefined') {
  Object.defineProperty(window, 'localStorage', {
    value: memoryLocalStorage,
    configurable: true,
    writable: true,
  })
  Object.defineProperty(window, 'sessionStorage', {
    value: memorySessionStorage,
    configurable: true,
    writable: true,
  })
}
