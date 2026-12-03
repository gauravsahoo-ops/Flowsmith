import { describe, it, expect } from 'vitest'
import {
  GOOGLE_MANAGED_OAUTH_TYPES,
  isGoogleManagedOAuth,
} from './googleCredentialTypes'

describe('Google credential routing', () => {
  it('treats the five Google Suite connectors as managed OAuth', () => {
    expect(GOOGLE_MANAGED_OAUTH_TYPES).toEqual([
      'google_calendar',
      'google_sheets',
      'gmail',
      'google_drive',
      'google_docs',
    ])
    for (const type of GOOGLE_MANAGED_OAUTH_TYPES) {
      expect(isGoogleManagedOAuth(type)).toBe(true)
    }
  })

  it('does not route API-key, service-account, or manual OAuth Google types through the Suite modal', () => {
    for (const type of [
      'google_translate',
      'google_perspective',
      'google_books',
      'google_cloud_natural_language',
      'google_firebase_cloud_firestore',
      'google_firebase_realtime_database',
      'google_ads',
      'google_analytics',
      'google_business_profile',
      'google_chat',
      'google_contacts',
      'google_slides',
      'google_tasks',
      'google_cloud_storage',
    ]) {
      expect(isGoogleManagedOAuth(type)).toBe(false)
    }
  })
})
