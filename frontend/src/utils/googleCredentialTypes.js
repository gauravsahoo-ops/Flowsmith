export const GOOGLE_MANAGED_OAUTH_TYPES = Object.freeze([
  'google_calendar',
  'google_sheets',
  'gmail',
  'google_drive',
  'google_docs',
  'google_ads',
  'google_analytics',
])

export function isGoogleManagedOAuth(type) {
  return GOOGLE_MANAGED_OAUTH_TYPES.includes(type)
}
