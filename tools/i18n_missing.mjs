// 扫描 dashboard/src 里所有 it()/t()/itFmt()/tFmt() 的简中 key，列出语言包里缺失的条目。
// 用法（在 dashboard/ 目录下）：node ../tools/i18n_missing.mjs [--json <path>]
// 退出码：有缺译、语言包内重复 key，或 en / zhTW 两包 key 不对称时为 1（可直接用作 CI 门禁）。
// 语言包是 .ts，靠 Node 的类型剥离直接 import：需要 Node 22.18+，更低版本加 --experimental-strip-types。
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
// 按源码字面量求值取真实字符串（转义序列、引号混用都按 JS 语义处理）。捕获组止于
// 未转义的同类引号，拼回去仍是单个字符串字面量，不存在逃逸出字面量的输入。
const literal = (quote, raw) => {
  try { return (0, eval)(quote + raw + quote) } catch { return null }
}
const keys = new Map() // key -> [files]
const dynamic = new Set() // 含 ${…} 的模板串：运行时才知道全文，无法静态比对
for (const f of files) {
  const s = fs.readFileSync(f, 'utf8')
  let m
  while ((m = keyRe.exec(s))) {
    const k = literal(m[1], m[2])
    if (k === null || k.includes('${')) { dynamic.add(f.replace(/\\/g, '/').replace(/^src\//, '')); continue }
    if (!keys.has(k)) keys.set(k, new Set())
    keys.get(k).add(f.replace(/\\/g, '/').replace(/^src\//, ''))
  }
}

// 把语言包当 JS 求值来取 key（转义、引号混用、跨行都能正确处理），而不是用逐行
// 正则去猜。求值后重复 key 已被后者覆盖，所以重复要另按源码逐行扫。
const loadPack = async f => {
  const mod = await import('file://' + path.resolve(f).replace(/\\/g, '/'))
  return new Map(Object.entries(mod.default))
}
const entryRe = /^\s*(['"])((?:\\[\s\S]|(?!\1)[^\\])*)\1\s*:/gm
const duplicateKeys = f => {
  const seen = new Map()
  const s = fs.readFileSync(f, 'utf8')
  let m
  while ((m = entryRe.exec(s))) {
    const k = literal(m[1], m[2])
    if (k === null) continue
    seen.set(k, (seen.get(k) || 0) + 1)
  }
  return [...seen].filter(([, n]) => n > 1).map(([k]) => k)
}

const enPath = 'src/locales/en.ts'
const twPath = 'src/locales/zhTW.ts'
const [en, tw] = await Promise.all([loadPack(enPath), loadPack(twPath)])

const rows = []
for (const [k, where] of keys) {
  const missEn = !en.has(k)
  const missTw = !tw.has(k)
  if (missEn || missTw) rows.push({ key: k, missEn, missTw, where: [...where] })
}
// 两包不对称：一包有、另一包没有的 key，后者会回退简中，按缺译处理
for (const k of en.keys()) if (!tw.has(k)) rows.push({ key: k, missEn: false, missTw: true, where: [`(only in ${enPath})`] })
for (const k of tw.keys()) if (!en.has(k)) rows.push({ key: k, missEn: true, missTw: false, where: [`(only in ${twPath})`] })

const dups = [[enPath, duplicateKeys(enPath)], [twPath, duplicateKeys(twPath)]]

const jsonOut = process.argv.indexOf('--json')
if (jsonOut >= 0) {
  fs.writeFileSync(process.argv[jsonOut + 1], JSON.stringify(rows, null, 1), 'utf8')
  console.log(`wrote ${rows.length} rows`)
} else {
  for (const r of rows) {
    console.log(`[${r.missEn ? 'EN' : '  '}][${r.missTw ? 'TW' : '  '}][${r.where[0].startsWith('(only') ? 'ASYM' : 'CALL'}] ${r.where.join(', ')}`)
    console.log('    ' + JSON.stringify(r.key))
  }
  for (const [f, ks] of dups) for (const k of ks) console.log(`[DUP] ${f}: ${JSON.stringify(k)}`)
}
for (const f of dynamic) console.log(`[SKIP] 含 ${'${'}…} 的动态 key（未比对）: ${f}`)
console.log(`total keys: ${keys.size}; rows: ${rows.length}; missing en: ${rows.filter(r => r.missEn).length}; missing zhTW: ${rows.filter(r => r.missTw).length}; duplicate keys: ${dups.reduce((n, [, ks]) => n + ks.length, 0)}`)
process.exit(rows.length || dups.some(([, ks]) => ks.length) ? 1 : 0)
