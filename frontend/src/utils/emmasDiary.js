export const EMMAS_DIARY_OPERATION = 'upsert_product'

export const EMMAS_DIARY_STAGING_URL =
  'https://stagingeapi.emmasdiary.co.uk/v1/shop.asmx/pushproducts'
export const EMMAS_DIARY_PRODUCTION_URL =
  'https://eapi.emmasdiary.co.uk/v1/shop.asmx/pushproducts'

export const EMMAS_DIARY_ENVIRONMENT_URLS = {
  staging: EMMAS_DIARY_STAGING_URL,
  production: EMMAS_DIARY_PRODUCTION_URL,
}

export const EMMAS_DIARY_ENVIRONMENT_OPTIONS = [
  { value: 'staging', label: 'Staging' },
  { value: 'production', label: 'Production' },
]

export const EMMAS_DIARY_METHOD_OPTIONS = [
  { value: EMMAS_DIARY_OPERATION, label: 'Upsert Product' },
]

export const EMMAS_DIARY_PRODUCT_FIELD_SUGGESTIONS = [
  'ProductMerchantID',
  'BrandName',
  'EmmasDiaryCategory',
  'EmmasDiarySubCategory',
  'Title',
  'ProductDescription',
  'Features',
  'Dimensions',
  'ExternalMerchantURL',
  'ProductImageMerchantURL1',
  'ProductImageMerchantURL2',
  'ProductImageMerchantURL3',
  'ProductImageMerchantURL4',
  'ProductImageMerchantURL5',
  'StockStatus',
  'RRP',
  'SalePrice',
  'ProductMerchantName',
  'ProductOfferCode',
]

export function normalizeEmmasDiaryEnvironment(value) {
  const normalized = String(value || '').trim().toLowerCase()
  return normalized === 'production' ? 'production' : 'staging'
}

export function emmasDiaryUrlForEnvironment(value) {
  return EMMAS_DIARY_ENVIRONMENT_URLS[normalizeEmmasDiaryEnvironment(value)]
}

export function normalizeEmmasDiaryFields(value) {
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    return value
  }
  if (typeof value === 'string' && value.trim()) {
    try {
      const parsed = JSON.parse(value)
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        return parsed
      }
    } catch {
      return {}
    }
  }
  return {}
}
