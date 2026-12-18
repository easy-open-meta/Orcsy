// 模型推理档位（reasoning_effort）能力判断与选项，与后端 orcsy/model_tiers.py 对齐。
// 只有支持的厂商模型才展示档位下拉；未知模型仍可用 extra_body 透传厂商参数。
import { tNow as it } from './lang'

export type ReasoningEffort = '' | 'low' | 'medium' | 'high'

export interface TierCapability {
  supported: boolean
  needsThinking: boolean
  param: string
}

const OPENAI_REASONING_RE = /(?:^|[/:_-])(?:gpt-5|o[134])(?:$|[-_.:])/i

export function isOpenAIReasoningModel(model: string): boolean {
  return OPENAI_REASONING_RE.test((model || '').trim())
}

export function tierCapability(
  provider: string | null | undefined,
  model: string | null | undefined,
): TierCapability {
  const prov = (provider || 'openai').trim().toLowerCase()
  const mid = (model || '').trim()
  if (!mid) return { supported: false, needsThinking: false, param: '' }
  if (prov === 'openai' && isOpenAIReasoningModel(mid)) {
    return { supported: true, needsThinking: false, param: 'reasoning_effort' }
  }
  if (prov === 'anthropic') {
    return { supported: true, needsThinking: true, param: 'thinking.budget_tokens' }
  }
  return { supported: false, needsThinking: false, param: '' }
}

export function tierSelectOptions(emptyLabel?: string): Array<{ label: string; value: ReasoningEffort }> {
  return [
    { label: emptyLabel || it('自动（厂商默认）'), value: '' },
    { label: it('低 (low)'), value: 'low' },
    { label: it('中 (medium)'), value: 'medium' },
    { label: it('高 (high)'), value: 'high' },
  ]
}

export function tierHintText(cap: TierCapability): string {
  if (!cap.supported) return ''
  if (cap.needsThinking) {
    return it('Anthropic 通过 thinking.budget_tokens 预算实现档位（低 25% / 中 50% / 高 75% of max_tokens），需开启「请求侧开启模型思考」后生效。')
  }
  return it('OpenAI 推理模型（gpt-5 / o1 / o3 / o4 等）映射为请求参数 reasoning_effort；留空 = 不传，使用厂商默认。extra_body 同名键可覆盖。')
}
