// 扫描 dashboard/src 里所有 it()/t()/itFmt()/tFmt() 的简中 key，列出语言包里缺失的条目。
// 用法（在 dashboard/ 目录下）：node ../tools/i18n_missing.mjs [--json <path>]
import fs from 'node:fs'
import path from 'node:path'

const files = []
const walk = d => {
  for (const f of fs.readdirSync(d)) {
    const p = path.join(d, f)
    const s = fs.statSync(p)
    if (s.isDirectory()) { if (f !== 'locales') walk(p) }
    else if (/\.(vue|ts)$/.test(f)) files.push(p)
  }
}
walk('src')

const keyRe = /\b(?:it|t|itFmt|tFmt)\(\s*(['"`])((?:\\[\s\S]|(?!\1)[^\\])*)\1/g
const keys = new Map() // key -> [files]
for (const f of files) {
  const s = fs.readFileSync(f, 'utf8')
  let m
  while ((m = keyRe.exec(s))) {
    const raw = m[2]
    if (!keys.has(raw)) keys.set(raw, new Set())
    keys.get(raw).add(f.replace(/\\/g, '/').replace(/^src\//, ''))
  }
}
const unesc = k => {
  try { return JSON.parse('"' + k.replace(/\/g, '\\').replace(/\n/g, '\n').replace(/"/g, '\\"') + '"') } catch { return k }
}

// 把语言包当 JS 求值来取 key（最可靠：转义、引号混用、跨行都能正确处理），
// 而不是用逐行正则去猜——逐行正则会把含 \n 的 key 认错，产生误报。
const loadPack = async f => {
  const mod = await import('file://' + path.resolve(f).replace(/\\/g, '/'))
  return new Map(Object.entries(mod.default))
}

const en = await loadPack('src/locales/en.ts')
const tw = await loadPack('src/locales/zhTW.ts')
const rows = []
for (const [raw, where] of keys) {
  const k = unesc(raw)
  const missEn = !en.has(k)
  const missTw = !tw.has(k)
  if (missEn || missTw) rows.push({ key: k, missEn, missTw, where: [...where] })
}

const jsonOut = process.argv.indexOf('--json')
if (jsonOut >= 0) {
  fs.writeFileSync(process.argv[jsonOut + 1], JSON.stringify(rows, null, 1), 'utf8')
  console.log(`wrote ${rows.length} rows`)
} else {
  for (const r of rows) {
    console.log(`[${r.missEn ? 'EN' : '  '}][${r.missTw ? 'TW' : '  '}] ${r.where.join(', ')}`)
    console.log('    ' + JSON.stringify(r.key))
  }
}
console.log(`total keys: ${keys.size}; rows: ${rows.length}; missing en: ${rows.filter(r => r.missEn).length}; missing zhTW: ${rows.filter(r => r.missTw).length}`)
