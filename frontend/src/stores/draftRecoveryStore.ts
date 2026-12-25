import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

export const DRAFT_STORAGE_PREFIX = 'apparel_cockpit_draft:'

export interface SavedDraftEntry<T = Record<string, unknown>> {
  formKey: string
  label: string
  payload: T
  savedAt: string
  networkProtected: boolean
  routePath?: string
}

export interface SaveDraftOptions {
  label?: string
  networkProtected?: boolean
  routePath?: string
}

export interface LiveDraftSnapshot {
  payload: Record<string, unknown>
  label?: string
  routePath?: string
}

export type LiveDraftProvider = () => LiveDraftSnapshot | null

function buildStorageKey(formKey: string): string {
  return `${DRAFT_STORAGE_PREFIX}${formKey}`
}

function clonePayload<T>(payload: T): T {
  try {
    return JSON.parse(JSON.stringify(payload)) as T
  } catch {
    return payload
  }
}

function hydrateDraftsFromSessionStorage(): Record<string, SavedDraftEntry> {
  const result: Record<string, SavedDraftEntry> = {}
  if (typeof sessionStorage === 'undefined') {
    return result
  }
  try {
    for (let idx = 0; idx < sessionStorage.length; idx += 1) {
      const key = sessionStorage.key(idx)
      if (!key || !key.startsWith(DRAFT_STORAGE_PREFIX)) {
        continue
      }
      const raw = sessionStorage.getItem(key)
      if (!raw) {
        continue
      }
      const parsed = JSON.parse(raw) as SavedDraftEntry
      if (parsed && typeof parsed.formKey === 'string' && parsed.payload && typeof parsed.savedAt === 'string') {
        result[parsed.formKey] = parsed
      }
    }
  } catch {
    // Ignore malformed entries
  }
  return result
}

export const useDraftRecoveryStore = defineStore('draftRecovery', () => {
  const drafts = ref<Record<string, SavedDraftEntry>>(hydrateDraftsFromSessionStorage())
  const isOffline = ref<boolean>(typeof navigator !== 'undefined' ? !navigator.onLine : false)
  const bannerDismissed = ref<boolean>(false)

  const liveDraftProviders = new Map<string, LiveDraftProvider>()
  let listenersBound = false
  let handleOnlineRef: (() => void) | null = null
  let handleOfflineRef: (() => void) | null = null

  const allDraftList = computed<SavedDraftEntry[]>(() =>
    Object.values(drafts.value).sort((a, b) => b.savedAt.localeCompare(a.savedAt)),
  )

  const protectedDraftList = computed<SavedDraftEntry[]>(() =>
    allDraftList.value.filter((item) => item.networkProtected),
  )

  const hasRecoverableDrafts = computed<boolean>(() => allDraftList.value.length > 0)
  const hasNetworkProtectedDrafts = computed<boolean>(() => protectedDraftList.value.length > 0)

  function persistEntry(entry: SavedDraftEntry): void {
    try {
      if (typeof sessionStorage !== 'undefined') {
        sessionStorage.setItem(buildStorageKey(entry.formKey), JSON.stringify(entry))
      }
    } catch {
      // Ignore quota / security errors
    }
  }

  function removePersistedEntry(formKey: string): void {
    try {
      if (typeof sessionStorage !== 'undefined') {
        sessionStorage.removeItem(buildStorageKey(formKey))
      }
    } catch {
      // Ignore storage errors
    }
  }

  function saveDraft<T extends Record<string, unknown>>(
    formKey: string,
    payload: T,
    options?: SaveDraftOptions,
  ): SavedDraftEntry<T> {
    const existing = drafts.value[formKey]
    const entry: SavedDraftEntry<T> = {
      formKey,
      label: options?.label ?? existing?.label ?? formKey,
      payload: clonePayload(payload),
      savedAt: new Date().toISOString(),
      networkProtected: options?.networkProtected ?? existing?.networkProtected ?? false,
      routePath: options?.routePath ?? existing?.routePath,
    }
    drafts.value = {
      ...drafts.value,
      [formKey]: entry,
    }
    persistEntry(entry)
    if (entry.networkProtected) {
      bannerDismissed.value = false
    }
    return entry
  }

  function restoreDraft<T = Record<string, unknown>>(formKey: string): SavedDraftEntry<T> | null {
    const inMemory = drafts.value[formKey]
    if (inMemory) {
      return clonePayload(inMemory) as SavedDraftEntry<T>
    }
    if (typeof sessionStorage === 'undefined') {
      return null
    }
    try {
      const raw = sessionStorage.getItem(buildStorageKey(formKey))
      if (!raw) {
        return null
      }
      const parsed = JSON.parse(raw) as SavedDraftEntry<T>
      if (parsed && typeof parsed.formKey === 'string') {
        drafts.value = {
          ...drafts.value,
          [formKey]: parsed as SavedDraftEntry,
        }
        return clonePayload(parsed)
      }
    } catch {
      return null
    }
    return null
  }

  function clearDraft(formKey: string): void {
    if (formKey in drafts.value) {
      const next = { ...drafts.value }
      delete next[formKey]
      drafts.value = next
    }
    removePersistedEntry(formKey)
  }

  function clearAllDrafts(): void {
    const keys = Object.keys(drafts.value)
    for (const key of keys) {
      removePersistedEntry(key)
    }
    drafts.value = {}
  }

  function markNetworkProtected(formKey: string): void {
    const existing = restoreDraft(formKey)
    if (!existing) {
      return
    }
    const updated: SavedDraftEntry = {
      ...existing,
      networkProtected: true,
      savedAt: new Date().toISOString(),
    }
    drafts.value = {
      ...drafts.value,
      [formKey]: updated,
    }
    persistEntry(updated)
    bannerDismissed.value = false
  }

  function setOffline(offline: boolean): void {
    isOffline.value = offline
    if (offline) {
      bannerDismissed.value = false
    }
  }

  function registerLiveDraft(formKey: string, provider: LiveDraftProvider): () => void {
    liveDraftProviders.set(formKey, provider)
    return () => {
      liveDraftProviders.delete(formKey)
    }
  }

  function protectAllActiveDrafts(): string[] {
    const savedKeys: string[] = []
    for (const [formKey, provider] of liveDraftProviders.entries()) {
      const snapshot = provider()
      if (snapshot && snapshot.payload) {
        saveDraft(formKey, snapshot.payload, {
          label: snapshot.label ?? formKey,
          routePath: snapshot.routePath,
          networkProtected: true,
        })
        savedKeys.push(formKey)
      }
    }
    return savedKeys
  }

  function initNetworkListeners(): () => void {
    if (typeof window === 'undefined') {
      return () => {}
    }
    if (!listenersBound) {
      handleOnlineRef = () => {
        setOffline(false)
      }
      handleOfflineRef = () => {
        setOffline(true)
        protectAllActiveDrafts()
      }
      window.addEventListener('online', handleOnlineRef)
      window.addEventListener('offline', handleOfflineRef)
      listenersBound = true
    }

    return () => {
      if (listenersBound && typeof window !== 'undefined') {
        if (handleOnlineRef) {
          window.removeEventListener('online', handleOnlineRef)
        }
        if (handleOfflineRef) {
          window.removeEventListener('offline', handleOfflineRef)
        }
        listenersBound = false
        handleOnlineRef = null
        handleOfflineRef = null
      }
    }
  }

  function dismissBanner(): void {
    bannerDismissed.value = true
  }

  function showBanner(): void {
    bannerDismissed.value = false
  }

  return {
    drafts,
    isOffline,
    bannerDismissed,
    allDraftList,
    protectedDraftList,
    hasRecoverableDrafts,
    hasNetworkProtectedDrafts,
    saveDraft,
    restoreDraft,
    clearDraft,
    clearAllDrafts,
    markNetworkProtected,
    setOffline,
    registerLiveDraft,
    protectAllActiveDrafts,
    initNetworkListeners,
    dismissBanner,
    showBanner,
  }
})
