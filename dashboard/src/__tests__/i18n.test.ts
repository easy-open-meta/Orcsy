import { describe, expect, it as test } from 'vitest'
import en from '../locales/en'
import zhTW from '../locales/zhTW'

function pPlaceholders(text: string): string[] {
  return [...new Set(String(text).match(/\{p\d+\}/g) || [])].sort()
}

describe('i18n：语言包键对称性与占位符匹配', () => {
  test('en / zhTW 键集合完全对称（无单边缺失）', () => {
    const enKeys = Object.keys(en).sort()
    const twKeys = Object.keys(zhTW).sort()
    expect(enKeys.filter(k => !(k in zhTW))).toEqual([])
    expect(twKeys.filter(k => !(k in en))).toEqual([])
    expect(enKeys).toEqual(twKeys)
  })

  test('每条译文的 {pN} 占位符与原键完全一致', () => {
    for (const [lang, pack] of [['en', en], ['zhTW', zhTW]] as const) {
      const bad: string[] = []
      for (const [key, value] of Object.entries(pack)) {
        const want = pPlaceholders(key)
        const got = pPlaceholders(String(value))
        if (want.join(',') !== got.join(',')) bad.push(`${lang}: ${key}`)
      }
      expect(bad).toEqual([])
    }
  })

  test('关键新增预设 / 专家折叠文案均已提供英繁翻译', () => {
    for (const key of [
      '配置场景预设', '应用此预设', '确认应用配置预设',
      '展开高级 / 专家设置', '收起高级 / 专家设置',
    ]) {
      expect(en[key], `en missing ${key}`).toBeTruthy()
      expect(zhTW[key], `zhTW missing ${key}`).toBeTruthy()
    }
  })
})
