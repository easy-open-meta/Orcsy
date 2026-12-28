import { describe, expect, it as test } from 'vitest'
import { cmpVersion, fmtVer, fmtTokens, parseLogEntries, relTime } from '../utils'

describe('utils：版本/时间/token/日志格式化与边界输入', () => {
  test('cmpVersion 比较点分版本并容忍 v 前缀/缺段/非数字段', () => {
    expect(cmpVersion('0.14.0', '0.14')).toBe(0)
    expect(cmpVersion('V0.14.0', 'v0.14.0')).toBe(0)
    expect(cmpVersion('1.0', '1.0.1')).toBeLessThan(0)
    expect(cmpVersion('2.0', '1.9.9')).toBeGreaterThan(0)
    expect(cmpVersion('1.0.0-beta', '1.0.0')).toBe(0)
    expect(cmpVersion('', '')).toBe(0)
    expect(cmpVersion('', '1')).toBeLessThan(0)
  })

  test('fmtVer 剥掉 V/v 前缀，纯版本号原样返回', () => {
    expect(fmtVer('V0.32.0')).toBe('0.32.0')
    expect(fmtVer('v3.8.1')).toBe('3.8.1')
    expect(fmtVer('1.2.3')).toBe('1.2.3')
    expect(fmtVer('')).toBe('')
  })

  test('fmtTokens 英文单位边界：空/非正数返回空串，千进制与二进制整值', () => {
    expect(fmtTokens(null)).toBe('')
    expect(fmtTokens(undefined)).toBe('')
    expect(fmtTokens(Number.NaN)).toBe('')
    expect(fmtTokens(0)).toBe('')
    expect(fmtTokens(-10)).toBe('')
    expect(fmtTokens(999)).toBe('999')
    expect(fmtTokens(1000)).toBe('1K')
    expect(fmtTokens(128000)).toBe('128K')
    expect(fmtTokens(32768)).toBe('32K')
    expect(fmtTokens(1000448)).toBe('1M')
    expect(fmtTokens(1_000_000)).toBe('1M')
    expect(fmtTokens(2_000_000_000)).toBe('2B')
    expect(fmtTokens(1_000_000_000)).toBe('1B')
  })

  test('fmtTokens 中文单位：万/亿/万亿边界', () => {
    expect(fmtTokens(9999, 'zh')).toBe('9999')
    expect(fmtTokens(10000, 'zh')).toBe('1万')
    expect(fmtTokens(12345, 'zh')).toBe('1.2万')
    expect(fmtTokens(131072, 'zh')).toBe('13.1万')
    expect(fmtTokens(1.2e8, 'zh')).toBe('1.2亿')
    expect(fmtTokens(1e12, 'zh')).toBe('1万亿')
    expect(fmtTokens(1.5e12, 'zh')).toBe('1.5万亿')
  })

  test('parseLogEntries 按时间戳切分、续行归属上一条并倒序返回', () => {
    const text = [
      '2026-01-01 10:00:00 INFO first',
      '  continuation 1',
      '2026-01-01 10:00:05 ERROR 💭 thinking',
      'stack trace line',
    ].join('\n')
    const entries = parseLogEntries(text)
    expect(entries.map(e => e.head)).toEqual([
      '2026-01-01 10:00:05 ERROR 💭 thinking',
      '2026-01-01 10:00:00 INFO first',
    ])
    expect(entries[0].thinking).toBe(true)
    expect(entries[0].body).toBe('stack trace line')
    expect(entries[1].thinking).toBe(false)
    expect(entries[1].body).toBe('  continuation 1')
    expect(parseLogEntries('')).toHaveLength(1)
    expect(parseLogEntries('orphan line\nnext orphan')[0].body).toBe('next orphan')
  })

  test('relTime 对空值与未来/非法时间保持安全回退', () => {
    expect(relTime(null)).toBe('—')
    expect(relTime('')).toBe('—')
    expect(relTime('not-a-date')).toBe('not-a-date')
    const old = '2020-01-01 00:00:00'
    expect(relTime(old)).toBe(old)
  })
})
