export const SCHEDULE_INTERVAL_OPTIONS = [
  { value: 'seconds', label: 'Seconds', hint: 'Seconds Between Triggers', min: 1, max: 59 },
  { value: 'minutes', label: 'Minutes', hint: 'Minutes Between Triggers', min: 1, max: 59 },
  { value: 'hours', label: 'Hours', hint: 'Hours Between Triggers', min: 1, max: 23 },
  { value: 'days', label: 'Days', hint: 'Days Between Triggers', min: 1, max: 31 },
  { value: 'weeks', label: 'Weeks', hint: 'Weeks Between Triggers', min: 1, max: 52 },
  { value: 'months', label: 'Months', hint: 'Months Between Triggers', min: 1, max: 12 },
  { value: 'cron', label: 'Custom (Cron)', hint: 'Cron Expression', min: 1, max: 59 },
]

export const SCHEDULE_TIMEZONES = [
  'UTC',
  'America/New_York',
  'America/Chicago',
  'America/Denver',
  'America/Los_Angeles',
  'America/Sao_Paulo',
  'Europe/London',
  'Europe/Paris',
  'Europe/Berlin',
  'Asia/Dubai',
  'Asia/Kolkata',
  'Asia/Singapore',
  'Asia/Tokyo',
  'Australia/Sydney',
]

export function createScheduleRule(interval = 'minutes', value = 5) {
  return {
    id: Math.random().toString(36).slice(2, 10),
    interval,
    value: interval === 'cron' ? undefined : value,
    cron: interval === 'cron' ? '*/5 * * * *' : undefined,
    timezone: 'UTC',
    start_at: null,
    collapsed: false,
  }
}

export function scheduleRuleSummary(rule) {
  if (rule?.interval === 'cron') {
    return `${rule.cron || 'Custom cron'} (${rule.timezone || 'UTC'})`
  }
  const option = SCHEDULE_INTERVAL_OPTIONS.find((item) => item.value === rule?.interval)
  const label = option ? option.label.toLowerCase() : (rule?.interval || 'interval')
  const value = Number(rule?.value)
  const suffix = value > 1 && !label.endsWith('s') ? 's' : ''
  return `Every ${Number.isFinite(value) ? value : ''} ${label}${suffix} (${rule?.timezone || 'UTC'})`
}

export function scheduleParamsFromRecommendation(parameters) {
  const rawRules = Array.isArray(parameters?.rules) && parameters.rules.length
    ? parameters.rules
    : (parameters?.cron
      ? [{ id: 'legacy', interval: 'cron', cron: parameters.cron, timezone: parameters.timezone || 'UTC' }]
      : [{ id: 'rule0', interval: 'days', value: 1, timezone: 'UTC', collapsed: false }])

  return {
    rules: rawRules.map((rule, index) => {
      const interval = SCHEDULE_INTERVAL_OPTIONS.some((item) => item.value === rule?.interval)
        ? rule.interval
        : 'days'
      const base = {
        id: rule?.id || `rule${index}`,
        interval,
        timezone: rule?.timezone || 'UTC',
        start_at: rule?.start_at || null,
        collapsed: Boolean(rule?.collapsed),
      }
      if (interval === 'cron') {
        return { ...base, cron: rule?.cron || '*/5 * * * *' }
      }
      return { ...base, value: rule?.value ?? 1 }
    }),
  }
}

export function validateScheduleRules(rules) {
  if (!Array.isArray(rules) || rules.length === 0) {
    return 'Add at least one schedule rule.'
  }
  for (let index = 0; index < rules.length; index += 1) {
    const rule = rules[index]
    const label = `Rule ${index + 1}`
    const option = SCHEDULE_INTERVAL_OPTIONS.find((item) => item.value === rule?.interval)
    if (!option) {
      return `${label}: choose a valid interval.`
    }
    if (!rule?.timezone) {
      return `${label}: choose a timezone.`
    }
    if (rule.start_at) {
      const parsed = new Date(String(rule.start_at))
      if (Number.isNaN(parsed.getTime())) {
        return `${label}: enter a valid start date and time.`
      }
    }
    if (rule.interval === 'cron') {
      const cron = String(rule.cron || '').trim()
      if (!cron) {
        return `${label}: enter a cron expression.`
      }
      const fields = cron.split(/\s+/)
      if (fields.length < 5 || fields.length > 6) {
        return `${label}: cron expressions need 5 fields (minute hour day month weekday).`
      }
      continue
    }
    const value = Number(rule.value)
    if (rule.value === '' || rule.value === null || rule.value === undefined || !Number.isInteger(value)) {
      return `${label}: enter a ${option.label.toLowerCase()} value.`
    }
    if (value < option.min || value > option.max) {
      return `${label}: ${option.label.toLowerCase()} must be between ${option.min} and ${option.max}.`
    }
  }
  return null
}
