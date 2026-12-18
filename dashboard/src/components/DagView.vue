<script setup lang="ts">
import { computed, ref } from 'vue'

const props = defineProps<{
  tasks: { id: string; title: string; status: string; depends_on?: string[] }[]
}>()
const emit = defineEmits<{ (e: 'open', id: string): void }>()

const NODE_W = 168
const NODE_H = 42
const ROW_GAP = 72
const COL_GAP = 22
const DUMMY_W = 10
const PAD = 18
const EDGE_NEUTRAL = '#8891a5'

const ST_COLOR: Record<string, string> = {
  open: '#5b8cff',
  in_progress: '#f0a020',
  blocked: '#e05a4e',
  done: '#39ad5a',
  cancelled: '#9aa3b2',
  awaiting_approval: '#c08a2e',
}
const ST_TEXT: Record<string, string> = {
  open: '待办',
  in_progress: '执行中',
  blocked: '受阻',
  done: '已完成',
  cancelled: '已取消',
  awaiting_approval: '待审批',
}

type TaskT = (typeof props.tasks)[number]
interface SlotNode {
  id: string
  real: boolean
  task: TaskT | null
  level: number
  order: number
  x: number
  y: number
  w: number
}
interface EdgeRaw {
  from: SlotNode
  to: SlotNode
  st: string
  fromId: string
  toId: string
  chain: SlotNode[]
}
interface EdgeOut {
  d: string
  c: string
  st: string
  fromId: string
  toId: string
}

const hoverId = ref<string | null>(null)
const markerId = (st: string): string => ST_COLOR[st] ? `url(#dag-arrow-${st})` : 'url(#dag-arrow-other)'

const layout = computed(() => {
  const tasks = props.tasks
  const ids = new Set(tasks.map(t => t.id))
  const deps = new Map<string, string[]>()
  for (const t of tasks) {
    // 去重并忽略自依赖，避免同一对节点画出重叠边
    deps.set(t.id, [...new Set((t.depends_on || []).filter(d => ids.has(d) && d !== t.id))])
  }

  // 层级 = 最长路径（从无依赖的根起）；访问中回边计 0 防环死循环
  const level = new Map<string, number>()
  const visiting = new Set<string>()
  const lvl = (id: string): number => {
    if (level.has(id)) return level.get(id)!
    if (visiting.has(id)) return 0
    visiting.add(id)
    const ds = deps.get(id) || []
    const l = ds.length ? Math.max(...ds.map(d => lvl(d) + 1)) : 0
    visiting.delete(id)
    level.set(id, l)
    return l
  }
  tasks.forEach(t => lvl(t.id))

  const maxL = Math.max(0, ...[...level.values()])
  const layers: SlotNode[][] = Array.from({ length: maxL + 1 }, () => [])
  const realById = new Map<string, SlotNode>()
  let orderSeq = 0
  for (const t of tasks) {
    const l = level.get(t.id) || 0
    const node: SlotNode = {
      id: t.id, real: true, task: t, level: l, order: orderSeq++,
      x: 0, y: 0, w: NODE_W,
    }
    layers[l].push(node)
    realById.set(t.id, node)
  }

  // 跨层长边插入虚拟占位节点：中间层为该边保留空槽，路径穿过空槽而不是压过节点卡
  const rawEdges: EdgeRaw[] = []
  let dummySeq = 0
  for (const t of tasks) {
    const to = realById.get(t.id)
    if (!to) continue
    for (const dep of deps.get(t.id) || []) {
      const from = realById.get(dep)
      if (!from || to.level <= from.level) continue
      const chain: SlotNode[] = [from]
      for (let lv = from.level + 1; lv < to.level; lv++) {
        const dummy: SlotNode = {
          id: `__d${dummySeq++}`, real: false, task: null, level: lv,
          order: orderSeq++, x: 0, y: 0, w: DUMMY_W,
        }
        layers[lv].push(dummy)
        chain.push(dummy)
      }
      chain.push(to)
      rawEdges.push({ from, to, st: t.status, fromId: from.id, toId: to.id, chain })
    }
  }

  // 邻接表用于重心排序（减少边交叉）
  const up = new Map<string, SlotNode[]>()
  const down = new Map<string, SlotNode[]>()
  for (const e of rawEdges) {
    for (let i = 1; i < e.chain.length; i++) {
      const a = e.chain[i - 1]
      const b = e.chain[i]
      if (!down.has(a.id)) down.set(a.id, [])
      down.get(a.id)!.push(b)
      if (!up.has(b.id)) up.set(b.id, [])
      up.get(b.id)!.push(a)
    }
  }

  const pos = new Map<string, number>()
  const refreshPos = (layer: SlotNode[]): void => {
    layer.forEach((n, i) => pos.set(n.id, i))
  }
  layers.forEach(layer => {
    layer.sort((a, b) => a.order - b.order)
    refreshPos(layer)
  })

  const sortByBarycenter = (li: number, dir: 'up' | 'down'): void => {
    const layer = layers[li]
    if (layer.length <= 1) return
    const adj = dir === 'down' ? up : down
    const measured = layer.map((n, idx) => {
      const nb = adj.get(n.id) || []
      const vals = nb.map(x => pos.get(x.id)).filter((v): v is number => v !== undefined)
      const bary = vals.length ? vals.reduce((s, v) => s + v, 0) / vals.length : idx
      return { n, bary, cur: idx }
    })
    measured.sort((a, b) => (a.bary - b.bary) || (a.cur - b.cur))
    layers[li] = measured.map(m => m.n)
    refreshPos(layers[li])
  }
  for (let iter = 0; iter < 3; iter++) {
    for (let li = 1; li <= maxL; li++) sortByBarycenter(li, 'down')
    for (let li = maxL - 1; li >= 0; li--) sortByBarycenter(li, 'up')
  }

  // 横向按槽宽排布，每层水平居中
  const layerWidth = (layer: SlotNode[]): number =>
    layer.reduce((sum, n) => sum + n.w, 0) + Math.max(0, layer.length - 1) * COL_GAP
  const maxW = Math.max(0, ...layers.map(layerWidth))
  for (const layer of layers) {
    let x = PAD + (maxW - layerWidth(layer)) / 2
    for (const n of layer) {
      n.x = x
      n.y = PAD + n.level * (NODE_H + ROW_GAP)
      x += n.w + COL_GAP
    }
  }

  const cx = (n: SlotNode): number => n.x + n.w / 2
  const nextPoint = (e: EdgeRaw): SlotNode => e.chain[1] || e.to
  const prevPoint = (e: EdgeRaw): SlotNode => e.chain[e.chain.length - 2] || e.from
  const outByFrom = new Map<string, EdgeRaw[]>()
  const inByTo = new Map<string, EdgeRaw[]>()
  for (const e of rawEdges) {
    if (!outByFrom.has(e.fromId)) outByFrom.set(e.fromId, [])
    outByFrom.get(e.fromId)!.push(e)
    if (!inByTo.has(e.toId)) inByTo.set(e.toId, [])
    inByTo.get(e.toId)!.push(e)
  }

  // 同节点多条出入边在底边/顶边均匀分散端口，按对端 x 排序减少打结
  const fromPort = new Map<EdgeRaw, number>()
  const toPort = new Map<EdgeRaw, number>()
  const spreadPorts = (id: string, list: EdgeRaw[], otherX: (e: EdgeRaw) => number,
                      out: Map<EdgeRaw, number>): void => {
    const node = realById.get(id)
    if (!node || !list.length) return
    const sorted = [...list].sort((a, b) => otherX(a) - otherX(b) || a.toId.localeCompare(b.toId))
    const margin = Math.min(16, NODE_W * 0.16)
    const left = node.x + margin
    const right = node.x + NODE_W - margin
    sorted.forEach((e, i) => {
      const frac = (i + 1) / (sorted.length + 1)
      out.set(e, left + (right - left) * frac)
    })
  }
  for (const [id, list] of outByFrom) spreadPorts(id, list, e => cx(nextPoint(e)), fromPort)
  for (const [id, list] of inByTo) spreadPorts(id, list, e => cx(prevPoint(e)), toPort)

  const edges: EdgeOut[] = rawEdges.map(e => {
    const startX = fromPort.get(e) ?? cx(e.from)
    const endX = toPort.get(e) ?? cx(e.to)
    const pts = [
      { x: startX, y: e.from.y + NODE_H },
      ...e.chain.slice(1, -1).map(d => ({ x: cx(d), y: d.y + NODE_H / 2 })),
      { x: endX, y: e.to.y },
    ]
    let d = `M ${pts[0].x.toFixed(1)} ${pts[0].y.toFixed(1)}`
    for (let i = 1; i < pts.length; i++) {
      const p = pts[i - 1]
      const q = pts[i]
      const dy = q.y - p.y
      const handle = Math.max(18, dy * 0.48)
      d += ` C ${p.x.toFixed(1)} ${(p.y + handle).toFixed(1)}, `
        + `${q.x.toFixed(1)} ${(q.y - handle).toFixed(1)}, `
        + `${q.x.toFixed(1)} ${q.y.toFixed(1)}`
    }
    return {
      d,
      c: ST_COLOR[e.to.task?.status || ''] || EDGE_NEUTRAL,
      st: e.st,
      fromId: e.fromId,
      toId: e.toId,
    }
  })

  const nodes = layers.flat().filter(n => n.real).map(n => ({
    t: n.task as TaskT, x: n.x, y: n.y,
  }))
  const w = PAD * 2 + maxW
  const h = PAD * 2 + (maxL + 1) * (NODE_H + ROW_GAP) - ROW_GAP
  return { nodes, edges, w, h }
})

// 估算渲染宽度（CJK/全角 ≈ 1em，ASCII ≈ 0.6em）：DAG 节点文字按宽度截断。
// 旧实现按字符数截断（标题 24 字 / ID 26 字），长中文标题在 12px 字号下宽约
// 288px，远超 168px 节点宽——文字溢出节点、与相邻节点文字重叠
function textWidth(s: string, fontSize: number): number {
  let w = 0
  for (const ch of s) w += ch.charCodeAt(0) > 0x2e7f ? fontSize : fontSize * 0.6
  return w
}

function truncToWidth(s: string, maxW: number, fontSize: number): string {
  if (textWidth(s, fontSize) <= maxW) return s
  let out = ''
  let w = 0
  for (const ch of s) {
    const cw = ch.charCodeAt(0) > 0x2e7f ? fontSize : fontSize * 0.6
    if (w + cw > maxW - fontSize) return out + '…'
    out += ch
    w += cw
  }
  return out
}
</script>

<template>
  <div v-if="tasks.length" class="dag-wrap">
    <svg :width="layout.w" :height="layout.h" class="dag-svg">
      <defs>
        <marker v-for="(color, st) in ST_COLOR" :key="'mk-' + st"
                :id="'dag-arrow-' + st" viewBox="0 0 10 10" refX="9" refY="5"
                markerWidth="7" markerHeight="7" orient="auto">
          <path d="M 0 0 L 10 5 L 0 10 z" :fill="color" />
        </marker>
        <marker id="dag-arrow-other" viewBox="0 0 10 10" refX="9" refY="5"
                markerWidth="7" markerHeight="7" orient="auto">
          <path d="M 0 0 L 10 5 L 0 10 z" :fill="EDGE_NEUTRAL" />
        </marker>
      </defs>
      <path v-for="(e, i) in layout.edges" :key="'e' + i" class="dag-edge"
            :class="{
              active: hoverId && (e.fromId === hoverId || e.toId === hoverId),
              dim: hoverId && e.fromId !== hoverId && e.toId !== hoverId,
            }"
            :d="e.d" :stroke="e.c" :marker-end="markerId(e.st)" />
      <g v-for="n in layout.nodes" :key="n.t.id" class="dag-node"
         :class="{ hovered: hoverId === n.t.id, dim: hoverId && hoverId !== n.t.id }"
         @click="emit('open', n.t.id)"
         @mouseenter="hoverId = n.t.id" @mouseleave="hoverId = null">
        <rect :x="n.x" :y="n.y" :width="NODE_W" :height="NODE_H" rx="9"
              :fill="ST_COLOR[n.t.status] || '#888'" fill-opacity="0.14"
              :stroke="ST_COLOR[n.t.status] || '#888'" stroke-width="1.4" />
        <text :x="n.x + 10" :y="n.y + 18" class="dag-node-title">{{ truncToWidth(n.t.title, NODE_W - 20, 12) }}</text>
        <text :x="n.x + 10" :y="n.y + 34" class="dag-node-meta">{{ truncToWidth(n.t.id + ' · ' + (ST_TEXT[n.t.status] || n.t.status), NODE_W - 20, 10) }}</text>
      </g>
    </svg>
    <div class="dag-empty" v-if="!layout.nodes.length">{{ '暂无任务节点' }}</div>
  </div>
  <div v-else class="dag-empty">{{ '暂无任务节点' }}</div>
</template>

<style scoped>
.dag-wrap { overflow: auto; border: 1px solid var(--line, #e2e6ef); border-radius: 8px; background: var(--bg-deep, rgba(127, 145, 180, 0.06)); max-height: 420px; }
.dag-svg { display: block; }
.dag-node { cursor: pointer; transition: opacity .15s; }
.dag-node:hover rect, .dag-node.hovered rect { fill-opacity: 0.26; }
.dag-node.dim { opacity: 0.55; }
.dag-node-title { font-size: 12px; fill: var(--text, #2a3550); font-weight: 600; }
.dag-node-meta { font-size: 10px; fill: var(--dim, #8891a5); }
.dag-edge { fill: none; stroke-width: 1.5; opacity: 0.62; stroke-linecap: round; pointer-events: stroke; transition: opacity .15s, stroke-width .15s; }
.dag-edge.active { opacity: 1; stroke-width: 2.2; }
.dag-edge.dim { opacity: 0.14; }
.dag-empty { padding: 10px 12px; font-size: 12px; color: var(--dim, #8891a5); }
</style>
