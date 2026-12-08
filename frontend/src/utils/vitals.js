/**
 * Lightweight Core Web Vitals beacon.
 *
 * Inactive unless VITE_RUM_ENDPOINT is configured. Metrics are buffered and
 * sent once per page via sendBeacon on hide/pagehide, so the measurement
 * itself does not compete with rendering or API traffic.
 */
export function initVitals() {
  const endpoint = import.meta.env.VITE_RUM_ENDPOINT
  if (!endpoint || typeof window === 'undefined' || typeof document === 'undefined') {
    return () => {}
  }

  const metrics = {}
  const record = (name, value) => {
    if (typeof value === 'number' && Number.isFinite(value)) metrics[name] = value
  }
  const observers = []

  try {
    const nav = performance.getEntriesByType('navigation')[0]
    if (nav) {
      record('ttfb', nav.responseStart)
      record('dom_content_loaded', nav.domContentLoadedEventEnd)
      record('load', nav.loadEventEnd)
    }
    const paint = performance.getEntriesByType('paint')
    for (const entry of paint) {
      if (entry.name === 'first-contentful-paint') record('fcp', entry.startTime)
    }
  } catch { /* metrics are best effort */ }

  const observe = (type, handler) => {
    try {
      const observer = new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) handler(entry)
      })
      observer.observe({ type, buffered: true })
      observers.push(observer)
    } catch { /* unsupported browser */ }
  }

  observe('largest-contentful-paint', (entry) => record('lcp', entry.startTime))
  observe('layout-shift', (entry) => {
    if (!entry.hadRecentInput) metrics.cls = (metrics.cls || 0) + entry.value
  })
  observe('event', (entry) => {
    if (entry.duration > (metrics.inp || 0)) metrics.inp = entry.duration
  })

  let flushed = false
  const flush = () => {
    if (flushed || Object.keys(metrics).length === 0) return
    flushed = true
    const payload = JSON.stringify({
      path: window.location.pathname,
      metrics,
      ts: Date.now(),
    })
    try {
      if (navigator.sendBeacon) {
        navigator.sendBeacon(endpoint, payload)
      } else {
        fetch(endpoint, { method: 'POST', body: payload, keepalive: true }).catch(() => {})
      }
    } catch { /* never break the app for telemetry */ }
    for (const observer of observers) observer.disconnect()
  }

  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') flush()
  }, { capture: true })
  window.addEventListener('pagehide', flush)
  return flush
}
