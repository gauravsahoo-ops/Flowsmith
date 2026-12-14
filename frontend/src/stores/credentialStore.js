// credentialStore: credential metadata (id/name/type) — secrets never
// leave the backend (spec 12: metadata only, encrypted at rest).

import { create } from 'zustand'
import { api } from '../api'

export const useCredentialStore = create((set, get) => ({
  credentials: [],
  types: [],
  loaded: false,
  error: null,
  version: 0,

  async load() {
    const startedAt = get().version
    try {
      const [credentials, types] = await Promise.all([
        api.listCredentials(),
        api.listCredentialTypes(),
      ])
      // A create/update/delete that landed while this request was in flight is
      // newer than the response; do not let the stale list overwrite it.
      if (get().version !== startedAt) return get().credentials
      const safeCreds = Array.isArray(credentials) ? credentials : []
      const safeTypes = Array.isArray(types) ? types : []
      set({ credentials: safeCreds, types: safeTypes, loaded: true, error: null })
      return safeCreds
    } catch (err) {
      set({ error: err.message })
      return []
    }
  },

  async create(data) {
    const meta = await api.createCredential(data)
    set({ credentials: [...get().credentials, meta], version: get().version + 1 })
    return meta
  },

  async update(id, payload) {
    const meta = await api.updateCredential(id, payload)
    set({
      credentials: get().credentials.map((c) => (c.id === id ? { ...c, ...meta } : c)),
      version: get().version + 1,
    })
    return meta
  },


  async remove(id) {
    await api.deleteCredential(id)
    set({
      credentials: get().credentials.filter((c) => c.id !== id),
      version: get().version + 1,
    })
  },

  async logout(id) {
    const result = await api.logoutCredential(id)
    set({
      credentials: get().credentials.filter((c) => c.id !== id),
      version: get().version + 1,
    })
    return result
  },

  // Generic OAuth connect: provider is 'salesforce' | 'hubspot' | 'google_*'.
  async connectOAuth(provider, loginUrl, prompt, extra = {}) {
    const { authorize_url, state } = await api.connectOAuth(provider, loginUrl, prompt, extra)
    return { authorizeUrl: authorize_url, state }
  },
}))
