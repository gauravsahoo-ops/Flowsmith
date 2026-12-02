// brandingStore: custom company branding and white-labeling state.

import { create } from 'zustand'
import { api, getToken } from '../api'

export const DEFAULT_BRANDING = {
  appName: 'Flowsmith',
  tagline: 'Next-Gen Workflow Automation',
  logoUrl: null,
  logoData: null,
  faviconUrl: null,
  primaryColor: '#10b981',
  documentationUrl: null,
  supportEmail: null,
  copyrightText: null,
  customCss: null,
}

function hexToRgb(hex) {
  const clean = hex.replace('#', '')
  if (clean.length === 3) {
    const r = parseInt(clean[0] + clean[0], 16)
    const g = parseInt(clean[1] + clean[1], 16)
    const b = parseInt(clean[2] + clean[2], 16)
    return `${r}, ${g}, ${b}`
  }
  if (clean.length === 6) {
    const r = parseInt(clean.substring(0, 2), 16)
    const g = parseInt(clean.substring(2, 4), 16)
    const b = parseInt(clean.substring(4, 6), 16)
    return `${r}, ${g}, ${b}`
  }
  return '16, 185, 129'
}

function applyToDom(branding) {
  if (typeof document === 'undefined') return

  const appName = branding.appName || DEFAULT_BRANDING.appName
  const color = branding.primaryColor || DEFAULT_BRANDING.primaryColor

  // Update root CSS variables
  const root = document.documentElement
  root.style.setProperty('--brand-primary', color)
  root.style.setProperty('--brand-primary-rgb', hexToRgb(color))
  root.style.setProperty(
    '--brand-gradient',
    `linear-gradient(135deg, ${color} 0%, rgba(${hexToRgb(color)}, 0.75) 100%)`
  )
  root.style.setProperty(
    '--brand-shadow',
    `0 4px 14px rgba(${hexToRgb(color)}, 0.4)`
  )

  // Update the document title prefix while preserving the page suffix.
  const titleSuffix = document.title.includes(' | ')
    ? document.title.slice(document.title.indexOf(' | '))
    : ''
  document.title = `${appName}${titleSuffix}`

  // Update favicon if custom logo available, or revert to default
  const logo = branding.logoData || branding.logoUrl || branding.faviconUrl
  let link = document.querySelector("link[rel~='icon']")
  if (logo) {
    if (!link) {
      link = document.createElement('link')
      link.rel = 'icon'
      document.getElementsByTagName('head')[0].appendChild(link)
    }
    link.href = logo
  } else if (link) {
    link.href = '/vite.svg'
  }

  // Apply custom CSS overrides if provided
  let styleEl = document.getElementById('flowsmith-custom-css')
  if (branding.customCss) {
    if (!styleEl) {
      styleEl = document.createElement('style')
      styleEl.id = 'flowsmith-custom-css'
      document.head.appendChild(styleEl)
    }
    styleEl.textContent = branding.customCss
  } else if (styleEl) {
    styleEl.remove()
  }
}

function getStoredBranding() {
  // Branding is user/account scoped. Never read a previous user's cached brand
  // from localStorage; the authenticated store fetches /branding/me instead.
  if (typeof localStorage !== 'undefined') {
    try { localStorage.removeItem('flowsmith_branding') } catch {}
  }
  return DEFAULT_BRANDING
}

const initial = getStoredBranding()
if (typeof document !== 'undefined') {
  applyToDom(initial)
}

export const useBrandingStore = create((set) => ({
  appName: initial.appName,
  tagline: initial.tagline,
  logoUrl: initial.logoUrl,
  logoData: initial.logoData,
  faviconUrl: initial.faviconUrl,
  primaryColor: initial.primaryColor,
  documentationUrl: initial.documentationUrl,
  supportEmail: initial.supportEmail,
  copyrightText: initial.copyrightText,
  customCss: initial.customCss,
  loading: false,
  error: null,

  init: async () => {
    try {
      set({ loading: true, error: null })
      const res = getToken() ? await api.getMyBranding() : await api.getBranding()
      if (res) {
        const next = {
          appName: res.app_name || DEFAULT_BRANDING.appName,
          tagline: res.tagline || DEFAULT_BRANDING.tagline,
          logoUrl: res.logo_url || null,
          logoData: res.logo_data || null,
          faviconUrl: res.favicon_url || null,
          primaryColor: res.primary_color || DEFAULT_BRANDING.primaryColor,
          documentationUrl: res.documentation_url || null,
          supportEmail: res.support_email || null,
          copyrightText: res.copyright_text || null,
          customCss: res.custom_css || null,
        }
        set(next)
        applyToDom(next)
      }
    } catch (err) {
      set({ error: err.message })
    } finally {
      set({ loading: false })
    }
  },

  loadTenantBranding: async (tenantCode) => {
    if (!tenantCode) return null
    try {
      const res = await api.getTenantLookup(tenantCode)
      const branding = res?.branding || res?.data?.branding
      if (!branding) return null
      const next = {
        appName: branding.app_name || DEFAULT_BRANDING.appName,
        tagline: branding.tagline || DEFAULT_BRANDING.tagline,
        logoUrl: branding.logo_url || null,
        logoData: branding.logo_data || null,
        faviconUrl: branding.favicon_url || null,
        primaryColor: branding.primary_color || DEFAULT_BRANDING.primaryColor,
        documentationUrl: branding.documentation_url || null,
        supportEmail: branding.support_email || null,
        copyrightText: branding.copyright_text || null,
        customCss: branding.custom_css || null,
      }
      set(next)
      applyToDom(next)
      return res
    } catch (err) {
      set({ error: err.message })
      return null
    }
  },

  updateBranding: async (payload) => {
    set({ loading: true, error: null })
    try {
      const backendPayload = {
        app_name: payload.appName,
        tagline: payload.tagline,
        logo_url: payload.logoUrl,
        logo_data: payload.logoData,
        favicon_url: payload.faviconUrl,
        primary_color: payload.primaryColor,
        documentation_url: payload.documentationUrl,
        support_email: payload.supportEmail,
        copyright_text: payload.copyrightText,
        custom_css: payload.customCss,
        ...(payload.tenantId ? { tenant_id: payload.tenantId } : {}),
      }
      const res = await api.updateBranding(backendPayload)
      const next = {
        appName: res.app_name || DEFAULT_BRANDING.appName,
        tagline: res.tagline || DEFAULT_BRANDING.tagline,
        logoUrl: res.logo_url || null,
        logoData: res.logo_data || null,
        faviconUrl: res.favicon_url || null,
        primaryColor: res.primary_color || DEFAULT_BRANDING.primaryColor,
        documentationUrl: res.documentation_url || null,
        supportEmail: res.support_email || null,
        copyrightText: res.copyright_text || null,
        customCss: res.custom_css || null,
      }
      set(next)
      applyToDom(next)
      return next
    } catch (err) {
      set({ error: err.message })
      throw err
    } finally {
      set({ loading: false })
    }
  },

  resetBranding: async () => {
    set({ loading: true, error: null })
    try {
      const res = await api.resetBranding()
      const next = {
        appName: res.app_name || DEFAULT_BRANDING.appName,
        tagline: res.tagline || DEFAULT_BRANDING.tagline,
        logoUrl: null,
        logoData: null,
        faviconUrl: null,
        primaryColor: res.primary_color || DEFAULT_BRANDING.primaryColor,
        documentationUrl: null,
        supportEmail: null,
        copyrightText: null,
        customCss: null,
      }
      set(next)
      applyToDom(next)
      return next
    } catch (err) {
      set({ error: err.message })
      throw err
    } finally {
      set({ loading: false })
    }
  },
}))

if (typeof window !== 'undefined' && import.meta.env?.DEV) {
  window.__brandingStore = useBrandingStore
}
