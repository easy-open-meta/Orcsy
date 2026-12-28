// 模型推理档位（reasoning_effort）能力判断与选项，与后端 orcsy/model_tiers.py 对齐。
// 只有厂商模型列表明确回报了 reasoning_levels / supported_reasoning_levels 才展示档位选择；
// 不再按模型名（GPT/Claude）硬编码猜测，未知模型一律不显示。
import { tNow as it } from './lang'

export type ReasoningEffort = string

export interface TierCapability {
  supported: boolean
  needsThinking: boolean
  param: string
  values: string[]
}

export interface ModelTierSource {
  id: string
  tier?: unknown
}

export const EMPTY_TIER_CAPABILITY: TierCapability = {
  supported: false,
  needsThinking: false,
  param: '',
  values: [],
}

export function normalizeTierCapability(raw: unknown): TierCapability {
  if (!raw || typeof raw !== 'object') return { ...EMPTY_TIER_CAPABILITY }
  const r = raw as Record<string, unknown>
  const rawValues = Array.isArray(r.values) ? r.values : []
  const values: string[] = []
  const seen = new Set<string>()
  for (const v of rawValues) {
    const s = String(v ?? '').trim().toLowerCase()
    if (s && !seen.has(s)) {
      seen.add(s)
      values.push(s)
    }
  }
  const supported = !!r.supported && values.length > 0
  return {
    supported,
    // 后端/模型列表用 snake_case（needs_thinking）；本地已归一对象为 camelCase（needsThinking）
    needsThinking: !!(r.needs_thinking ?? r.needsThinking),
    param: String(r.param ?? ''),
    values: supported ? values : [],
  }
}

/** 与后端 orcsy.model_tiers.capability_key 相同的归一化缓存键 */
export function capabilityKey(
  provider: string | null | undefined,
  baseUrl: string | null | undefined,
  model: string | null | undefined,
): string {
  const prov = (provider || 'openai').trim().toLowerCase() || 'openai'
  const base = (baseUrl || '').trim().replace(/\/+$/, '').toLowerCase()
  const mid = (model || '').trim().toLowerCase()
  return `${prov}|${base}|${mid}`
}

export function recordModelTierCaps(
  target: Record<string, TierCapability>,
  provider: string,
  baseUrl: string,
  models: ModelTierSource[],
): void {
  for (const m of models) {
    const mid = String(m.id || '').trim()
    if (!mid) continue
    target[capabilityKey(provider, baseUrl, mid)] = normalizeTierCapability(m.tier)
  }
}

export function lookupTierCapability(
  provider: string | null | undefined,
  baseUrl: string | null | undefined,
  model: string | null | undefined,
  local?: Record<string, TierCapability> | null,
  saved?: Record<string, unknown> | null,
): TierCapability {
  const key = capabilityKey(provider, baseUrl, model)
  const raw = local?.[key] ?? saved?.[key]
  return normalizeTierCapability(raw)
}

function tierLevelLabel(level: string): string {
  switch (level) {
    case 'none': return it('无 (none)')
    case 'off': return it('关闭 (off)')
    case 'disabled': return it('禁用 (disabled)')
    case 'auto': return it('自动 (auto)')
    case 'minimal': return it('最低 (minimal)')
    case 'low': return it('低 (low)')
    case 'medium': return it('中 (medium)')
    case 'high': return it('高 (high)')
    case 'xhigh': return it('超高 (xhigh)')
    case 'max': return it('最高 (max)')
    case 'ultra': return it('极限 (ultra)')
    case 'persistent': return it('持续 (persistent)')
    default: return level
  }
}

export function tierSelectOptions(
  cap: TierCapability,
  emptyLabel?: string,
): Array<{ label: string; value: ReasoningEffort }> {
  const opts: Array<{ label: string; value: ReasoningEffort }> = [
    { label: emptyLabel || it('自动（厂商默认）'), value: '' },
  ]
  for (const level of cap.supported ? cap.values : []) {
    opts.push({ label: tierLevelLabel(level), value: level })
  }
  return opts
}

export function tierHintText(cap: TierCapability): string {
  if (!cap.supported) return ''
  if (cap.needsThinking) {
    return it('Anthropic 通过 thinking.budget_tokens 预算实现档位（低 25% / 中 50% / 高 75% of max_tokens），需开启「请求侧开启模型思考」后生效。')
  }
  return it('档位选项来自厂商模型列表回报；留空 = 不传，使用厂商默认。extra_body 同名键可覆盖。')
}
