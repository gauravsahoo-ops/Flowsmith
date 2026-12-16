import { describe, expect, it } from 'vitest'
import {
  scheduleParamsFromRecommendation,
  scheduleRuleSummary,
  validateScheduleRules,
} from './scheduleRules'

describe('scheduleRules', () => {
  it('defaults to a daily UTC rule when recommendation parameters are empty', () => {
    const params = scheduleParamsFromRecommendation(null)
    expect(params.rules).toHaveLength(1)
    expect(params.rules[0]).toMatchObject({
      id: 'rule0',
      interval: 'days',
      value: 1,
      timezone: 'UTC',
    })
  })

  it('preserves server recommended rules and normalizes legacy cron parameters', () => {
    const params = scheduleParamsFromRecommendation({
      rules: [
        { id: 'morning', interval: 'cron', cron: '0 9 * * *', timezone: 'Asia/Kolkata' },
      ],
    })
    expect(params.rules[0]).toMatchObject({
      id: 'morning',
      interval: 'cron',
      cron: '0 9 * * *',
      timezone: 'Asia/Kolkata',
    })

    const legacy = scheduleParamsFromRecommendation({
      cron: '*/15 * * * *',
      timezone: 'Europe/London',
    })
    expect(legacy.rules[0]).toMatchObject({
      interval: 'cron',
      cron: '*/15 * * * *',
      timezone: 'Europe/London',
    })
  })

  it('validates interval bounds and cron rules before activation', () => {
    expect(validateScheduleRules([])).toContain('at least one')
    expect(validateScheduleRules([
      { interval: 'minutes', value: 0, timezone: 'UTC' },
    ])).toContain('between 1 and 59')
    expect(validateScheduleRules([
      { interval: 'cron', cron: '* * *', timezone: 'UTC' },
    ])).toContain('5 fields')
    expect(validateScheduleRules([
      { interval: 'cron', cron: '0 9 * * 1-5', timezone: 'Asia/Kolkata' },
      { interval: 'days', value: 2, timezone: 'UTC' },
    ])).toBeNull()
  })

  it('summarizes rules with their timezone', () => {
    expect(scheduleRuleSummary({
      interval: 'cron',
      cron: '0 9 * * *',
      timezone: 'Asia/Kolkata',
    })).toBe('0 9 * * * (Asia/Kolkata)')
    expect(scheduleRuleSummary({
      interval: 'hours',
      value: 6,
      timezone: 'UTC',
    })).toBe('Every 6 hours (UTC)')
  })
})
