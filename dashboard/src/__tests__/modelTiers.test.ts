import { describe, expect, it as test } from 'vitest'
import {
  capabilityKey,
  lookupTierCapability,
  normalizeTierCapability,
  recordModelTierCaps,
  tierHintText,
  tierSelectOptions,
} from '../modelTiers'

describe('modelTiers：档位推导与厂商映射', () => {
  test('normalizeTierCapability 对未知/非法输入回退为不支持', () => {
    expect(normalizeTierCapability(null).supported).toBe(false)
    expect(normalizeTierCapability('low')).toEqual({
      supported: false, needsThinking: false, param: '', values: [],
    })
    expect(normalizeTierCapability({ supported: true, values: [] }).supported).toBe(false)
  })

  test('normalizeTierCapability 归一化 values：去空、小写、去重且保序', () => {
    const cap = normalizeTierCapability({
      supported: true, needs_thinking: true, param: 'reasoning_effort',
      values: [' Low ', 'LOW', '', 'high', null, 'medium', 'high'],
    })
    expect(cap).toEqual({
      supported: true, needsThinking: true, param: 'reasoning_effort',
      values: ['low', 'high', 'medium'],
    })
  })

  test('capabilityKey 归一化厂商/地址/模型大小写与尾斜杠', () => {
    expect(capabilityKey('OpenAI', 'https://API.Example.com/v1/', 'GPT-4o'))
      .toBe('openai|https://api.example.com/v1|gpt-4o')
    expect(capabilityKey('', '', '')).toBe('openai||')
    expect(capabilityKey(null, null, undefined)).toBe('openai||')
  })

  test('recordModelTierCaps 按 厂商|地址|模型 写入，lookup 按同样键取值', () => {
    const local: Record<string, ReturnType<typeof normalizeTierCapability>> = {}
    recordModelTierCaps(local, 'anthropic', 'https://api.anthropic.com', [
      { id: 'claude-sonnet', tier: { supported: true, values: ['low', 'high'], needs_thinking: true } },
      { id: 'claude-haiku', tier: { supported: true, values: ['off'] } },
      { id: '', tier: { supported: true, values: ['x'] } },
    ])
    expect(Object.keys(local).sort()).toEqual([
      'anthropic|https://api.anthropic.com|claude-haiku',
      'anthropic|https://api.anthropic.com|claude-sonnet',
    ])
    const sonnet = lookupTierCapability('anthropic', 'https://api.anthropic.com', 'claude-sonnet', local)
    expect(sonnet.supported && sonnet.needsThinking && sonnet.values).toEqual(['low', 'high'])
    expect(lookupTierCapability('anthropic', 'https://api.anthropic.com', 'unknown', local).supported).toBe(false)
  })

  test('lookup 优先本地缓存，未命中回退已保存快照，再回退不支持', () => {
    const local = { 'openai|https://a/v1|m': normalizeTierCapability({ supported: true, values: ['low'] }) }
    const saved = {
      'openai|https://a/v1|m': { supported: true, values: ['high'] },
      'openai|https://b/v1|m2': { supported: true, values: ['medium'] },
    }
    expect(lookupTierCapability('openai', 'https://a/v1', 'm', local, saved).values).toEqual(['low'])
    expect(lookupTierCapability('openai', 'https://b/v1', 'm2', local, saved).values).toEqual(['medium'])
    expect(lookupTierCapability('openai', 'https://c/v1', 'm3', local, saved).supported).toBe(false)
  })

  test('tierSelectOptions 生成自动选项 + 能力档位，未支持时只有自动项', () => {
    const cap = normalizeTierCapability({ supported: true, values: ['low', 'high', 'custom-level'] })
    const opts = tierSelectOptions(cap)
    expect(opts.map(o => o.value)).toEqual(['', 'low', 'high', 'custom-level'])
    expect(opts[0].label).toBe('自动（厂商默认）')
    expect(opts[1].label).toBe('低 (low)')
    expect(opts[2].label).toBe('高 (high)')
    expect(opts[3].label).toBe('custom-level')
    expect(tierSelectOptions(cap, '默认').map(o => o.label)).toEqual(
      ['默认', '低 (low)', '高 (high)', 'custom-level'])
    expect(tierSelectOptions(normalizeTierCapability({})).map(o => o.value)).toEqual([''])
  })

  test('tierHintText 对不支持为空串，需思考与普通档位给出不同提示', () => {
    expect(tierHintText(normalizeTierCapability({}))).toBe('')
    const thinking = tierHintText(normalizeTierCapability({
      supported: true, values: ['low'], needs_thinking: true,
    }))
    const plain = tierHintText(normalizeTierCapability({ supported: true, values: ['low'] }))
    expect(thinking).toContain('thinking')
    expect(plain).toContain('extra_body')
    expect(thinking).not.toBe(plain)
  })
})
