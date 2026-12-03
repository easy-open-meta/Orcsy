// 直接求值补丁脚本里的 EN / TW 两张表，看求值后的 key 数量与重复情况。
// 用法（仓库根目录）：node tools/find_i18n_dups.mjs
import fs from 'node:fs'
import path from 'node:path'

const file = path.resolve('tools/i18n_patch_backfill.mjs')
const src = fs.readFileSync(file, 'utf8')

for (const name of ['EN', 'TW']) {
  const start = src.indexOf('const ' + name + ' = {')
  const end = src.indexOf('\n}\n', start) + 2
  const literal = src.slice(start + ('const ' + name + ' = ').length, end)
  const obj = (0, eval)('(' + literal + ')')
  const keys = Object.keys(obj)
  // 字面量里以两个空格 + 引号开头的行数 = 肉眼可见的条目数
  const rawCount = literal.split('\n').filter(l => /^  ["']/.test(l)).length
  console.log(name, 'literal entries:', rawCount, '| evaluated keys:', keys.length, '| unique:', new Set(keys).size)
  if (rawCount !== keys.length) {
    console.log('  -> 有', rawCount - keys.length, '条在求值时被合并/丢失；逐条对比：')
    for (const l of literal.split('\n')) {
      if (!/^  ["']/.test(l)) continue
      const q = l[2]
      // 取出引号结束前的原始 key 文本
      let j = 3
      while (j < l.length && !(l[j] === q && l[j - 1] !== '\\')) j++
      const rawKey = l.slice(2, j + 1)
      let val
      try { val = (0, eval)('(' + rawKey + ')') } catch (e) { val = '<<eval error: ' + e.message + '>>' }
      const count = keys.filter(k => k === val).length
      if (count !== 1) console.log('   raw:', rawKey.slice(0, 90), '\n     -> evaluated matches:', count)
    }
  }
}
