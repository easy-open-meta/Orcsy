// 补齐语言包的历史欠账：0.26~0.33 之间陆续加入界面、但从未翻译的 79 条文案。
// 在 dashboard/ 目录下运行：
//   node --experimental-strip-types ../tools/i18n_patch_backfill.mjs
// 规则（见项目记忆 orcsy-dashboard-i18n / zhtw-locale-quality）：
//   - key = 简中原文，绝不能改；value 用 JSON.stringify 保证转义一致
//   - 追加前查重，避免 Duplicate key 告警
//   - zhTW 必须是地道繁中，不得残留简体字
//   - 文件保持原有 LF 行尾（索引为 LF；写成 CRLF 会产生全文件噪音 diff）
import fs from 'node:fs'
import path from 'node:path'

const EN = {
  // ---- App.vue 页脚 ----
  '产品主页': 'Product homepage',

  // ---- Dialogs.vue：项目弹窗（提交身份 / 模型协议） ----
  '提交作者名（留空 = 跟随全局）': 'Commit author name (empty = follow global)',
  '提交作者邮箱（留空 = 跟随全局）': 'Commit author email (empty = follow global)',
  '接口 base_url（留空继承预设/项目/全局）': 'API base_url (empty = inherit from preset / project / global)',
  '工具调用协议（留空 = 跟随全局）': 'Tool-calling protocol (empty = follow global)',
  '工具调用协议（留空继承全局）': 'Tool-calling protocol (empty = inherit global)',
  '填官方根地址即可（自动补 /v1)；': 'Enter the official root URL (/v1 is appended automatically); ',

  // ---- ProjectsView.vue：依赖图折叠条 ----
  '依赖图 (DAG)': 'Dependency graph (DAG)',
  '展开依赖图': 'Expand dependency graph',
  '收起依赖图': 'Collapse dependency graph',
  '个节点': 'nodes',

  // ---- SettingsView.vue：模型 / 工具协议 / extra_body ----
  '工具调用协议（OpenAI 兼容协议）': 'Tool-calling protocol (OpenAI-compatible API)',
  'native — 原生 function calling（默认）': 'native — native function calling (default)',
  'text — 文本协议兜底（解析器互斥的中转用）': 'text — text-protocol fallback (for relays whose parser conflicts with reasoning output)',
  'native = 原生 function calling（默认，官方/主流服务用这个）。text = 文本协议兜底：请求不带 tools，工具清单注入 system，模型在正文输出 <<TOOL_CALLS>> 标记块由程序解析执行——用于服务端工具解析器与推理输出互斥的中转（think 混入正文导致解析 400）。':
    'native = native function calling (the default; use this for official and mainstream services). text = text-protocol fallback: the request carries no tools, the tool list is injected into the system prompt, and the model emits <<TOOL_CALLS>> marker blocks in its reply for the program to parse and execute — for relays whose server-side tool parser conflicts with reasoning output (think blocks leaking into the body and causing a 400).',
  '扩展请求体 extra_body（JSON 对象，可选；逐键合并进 chat/completions 请求，同名键覆盖内置字段）':
    'Extra request body extra_body (JSON object, optional; merged key by key into the chat/completions request, same-named keys override built-in fields)',
  '扩展请求体不是合法 JSON，请修正后再保存': 'The extra request body is not valid JSON; fix it before saving',
  '扩展请求体必须是 JSON 对象（键值对）': 'The extra request body must be a JSON object (key-value pairs)',
  '中转/自建服务兼容开关。例：部分 vLLM 系中转 auto 工具选择下不返回结构化 tool_calls（或 <think> 混入正文导致解析 400），需 {"tool_choice": "required", "enable_thinking": false}。留空 = 不透传。':
    'Compatibility switch for relays / self-hosted services. Example: some vLLM-based relays return no structured tool_calls under automatic tool selection (or <think> leaks into the body and causes a 400), and need {"tool_choice": "required", "enable_thinking": false}. Empty = not passed through.',

  // ---- SettingsView.vue：子代理并发预算 ----
  '保存并发预算': 'Save concurrency budget',
  '限制真正打给厂商的在途请求数（与「单次最多派 4 个子代理」的熔断值无关）；厂商不公开并发上限，撞 429 自动对半降并发，成功后逐步爬回。保存后立即生效。':
    'Caps the number of in-flight requests actually sent to the vendor (independent of the "up to 4 sub-agents per call" limit). Vendors do not publish their concurrency limits, so on a 429 the limit is halved automatically and climbs back after successes. Takes effect immediately after saving.',
  '配额池在 Agent 首次发起 LLM 请求时自动创建（按 base_url + api_key + model 分池），无需手动建立。跑一轮任务后此处会显示实际生效的并发上限。':
    'Quota pools are created automatically the first time an Agent makes an LLM request (one pool per base_url + api_key + model); nothing to set up by hand. After one round of tasks the effective concurrency limit is shown here.',
  '当前生效的并发上限——可能低于配置值（自适应降速撞 429 后会临时对半砍，成功后逐步爬回）。多个模型/密钥各有独立配额池，取最小值为瓶颈。':
    'The concurrency limit currently in effect — it may be lower than the configured value (adaptive slowdown halves it temporarily after a 429 and climbs back after successes). Each model/key has its own quota pool; the smallest one is the bottleneck.',

  // ---- SettingsView.vue：提交身份 ----
  '提交作者名（Agent 自动提交的 git user.name；留空跟随环境）': 'Commit author name (git user.name for Agent commits; empty = follow the environment)',
  '提交作者邮箱（git user.email；留空跟随环境）': 'Commit author email (git user.email; empty = follow the environment)',
  '企业审计用它区分「Agent 提交」与「人工提交」；项目可在项目设置里单独覆盖。':
    'Corporate audits use this to tell "Agent commits" from "human commits"; each project can override it in its own settings.',
  'alice@example.com': 'alice@example.com',
  'email': 'email',

  // ---- SettingsView.vue：存储目标 / 备份 / 归档 ----
  '存储目标': 'Storage targets',
  '配置备份与项目任务归档共用这些目标；local 为内置本地目标（配置目录 backups/），无需声明。':
    'Config backups and project task archives share these targets; "local" is the built-in local target (backups/ in the config directory) and needs no declaration.',
  '密钥留空 = 保持不变。': 'Leave a secret empty = keep it unchanged.',
  '目标名': 'Target name',
  '如 my-s3 / my-webdav / my-local': 'e.g. my-s3 / my-webdav / my-local',
  '本地目录 (local)': 'Local directory (local)',
  'S3 兼容': 'S3-compatible',
  '目录（留空 = backups）': 'Directory (empty = backups)',
  'WebDAV 目录 URL': 'WebDAV directory URL',
  '用户名（留空 = 匿名）': 'Username (empty = anonymous)',
  '密码（留空 = 保持不变）': 'Password (empty = keep unchanged)',
  'Endpoint（空 = AWS）': 'Endpoint (empty = AWS)',
  'Bucket': 'Bucket',
  'Region': 'Region',
  'Access Key（留空 = 保持不变）': 'Access Key (empty = keep unchanged)',
  'Secret Key（留空 = 保持不变）': 'Secret Key (empty = keep unchanged)',
  'Session Token（可选）': 'Session Token (optional)',
  '添加目标': 'Add target',
  '配置备份 & 项目归档': 'Config backup & project archive',
  '启用配置备份': 'Enable config backup',
  '备份目标': 'Backup target',
  '保留份数': 'Copies to keep',
  '定时自动备份': 'Scheduled automatic backup',
  '间隔数值': 'Interval value',
  '间隔单位': 'Interval unit',
  '小时': 'Hours',
  '天': 'Days',
  '周': 'Weeks',
  '月': 'Months',
  '启用项目归档': 'Enable project archive',
  '归档目标': 'Archive target',
  '附带 runs 运行台账': 'Include the runs log',
  '保存备份与归档设置': 'Save backup & archive settings',
  '立即备份': 'Back up now',
  '选择要归档的项目': 'Choose a project to archive',
  '立即归档': 'Archive now',
  'local — 配置目录 backups/': 'local — backups/ in the config directory',
  '备份与归档设置已保存并立即生效': 'Backup & archive settings saved and applied immediately',
  '配置备份完成：': 'Config backup complete: ',
  '配置备份完成并推送到 ': 'Config backup complete and pushed to ',
  '项目归档完成：': 'Project archive complete: ',
  '项目归档完成并推送到 ': 'Project archive complete and pushed to ',
  '请先选择要归档的项目': 'Choose a project to archive first',
  '目标可访问，子目录/文件：': 'Target reachable, subdirectories/files: ',
  '目标可访问': 'Target reachable',

  // ---- SettingsView.vue：看板访问密码 ----
  '看板访问密码': 'Dashboard access password',
  '与调度/端口/日志保留解耦：此处的保存只提交密码改动。建议外网部署时设置强密码。':
    'Decoupled from scheduling / port / log retention: saving here submits only the password change. A strong password is recommended for internet-facing deployments.',
  '保存访问密码': 'Save access password',
  '密码未修改，无需保存': 'Password unchanged; nothing to save',

  // ---- UsageView.vue ----
  '点击展开/收起该角色的最近运行': 'Click to expand/collapse this role\'s recent runs',
  '该角色暂无运行记录': 'No runs recorded for this role yet',
}

const TW = {
  // ---- App.vue 頁尾 ----
  '产品主页': '產品首頁',

  // ---- Dialogs.vue：專案彈窗（提交身分 / 模型協定） ----
  '提交作者名（留空 = 跟随全局）': '提交作者名稱（留空 = 跟隨全域）',
  '提交作者邮箱（留空 = 跟随全局）': '提交作者電子郵件（留空 = 跟隨全域）',
  '接口 base_url（留空继承预设/项目/全局）': 'API base_url（留空則繼承預設／專案／全域）',
  '工具调用协议（留空 = 跟随全局）': '工具呼叫協定（留空 = 跟隨全域）',
  '工具调用协议（留空继承全局）': '工具呼叫協定（留空則繼承全域）',
  '填官方根地址即可（自动补 /v1)；': '填入官方根網址即可（會自動補 /v1）；',

  // ---- ProjectsView.vue：依賴圖摺疊列 ----
  '依赖图 (DAG)': '依賴圖 (DAG)',
  '展开依赖图': '展開依賴圖',
  '收起依赖图': '收合依賴圖',
  '个节点': '個節點',

  // ---- SettingsView.vue：模型 / 工具協定 / extra_body ----
  '工具调用协议（OpenAI 兼容协议）': '工具呼叫協定（OpenAI 相容協定）',
  'native — 原生 function calling（默认）': 'native — 原生 function calling（預設）',
  'text — 文本协议兜底（解析器互斥的中转用）': 'text — 文字協定備援（供解析器互斥的中轉使用）',
  'native = 原生 function calling（默认，官方/主流服务用这个）。text = 文本协议兜底：请求不带 tools，工具清单注入 system，模型在正文输出 <<TOOL_CALLS>> 标记块由程序解析执行——用于服务端工具解析器与推理输出互斥的中转（think 混入正文导致解析 400）。':
    'native = 原生 function calling（預設；官方與主流服務使用此方式）。text = 文字協定備援：請求不帶 tools，工具清單注入 system，模型在內文輸出 <<TOOL_CALLS>> 標記區塊，由程式解析後執行——用於伺服器端工具解析器與推理輸出互斥的中轉（think 混入內文導致解析 400）。',
  '扩展请求体 extra_body（JSON 对象，可选；逐键合并进 chat/completions 请求，同名键覆盖内置字段）':
    '擴充請求主體 extra_body（JSON 物件，選填；逐鍵合併進 chat/completions 請求，同名鍵會覆寫內建欄位）',
  '扩展请求体不是合法 JSON，请修正后再保存': '擴充請求主體不是合法的 JSON，請修正後再儲存',
  '扩展请求体必须是 JSON 对象（键值对）': '擴充請求主體必須是 JSON 物件（鍵值對）',
  '中转/自建服务兼容开关。例：部分 vLLM 系中转 auto 工具选择下不返回结构化 tool_calls（或 <think> 混入正文导致解析 400），需 {"tool_choice": "required", "enable_thinking": false}。留空 = 不透传。':
    '中轉／自建服務的相容性開關。例：部分 vLLM 系中轉在 auto 工具選擇下不回傳結構化 tool_calls（或 <think> 混入內文導致解析 400），需要 {"tool_choice": "required", "enable_thinking": false}。留空 = 不透傳。',

  // ---- SettingsView.vue：子代理並發預算 ----
  '保存并发预算': '儲存並發預算',
  '限制真正打给厂商的在途请求数（与「单次最多派 4 个子代理」的熔断值无关）；厂商不公开并发上限，撞 429 自动对半降并发，成功后逐步爬回。保存后立即生效。':
    '限制實際打到供應商的在途請求數（與「單次最多派 4 個子代理」的熔斷值無關）；供應商不公開並發上限，撞到 429 會自動將並發減半，成功後逐步回升。儲存後立即生效。',
  '配额池在 Agent 首次发起 LLM 请求时自动创建（按 base_url + api_key + model 分池），无需手动建立。跑一轮任务后此处会显示实际生效的并发上限。':
    '配額池會在 Agent 首次發起 LLM 請求時自動建立（依 base_url + api_key + model 分池），無需手動建立。跑過一輪任務後，這裡會顯示實際生效的並發上限。',
  '当前生效的并发上限——可能低于配置值（自适应降速撞 429 后会临时对半砍，成功后逐步爬回）。多个模型/密钥各有独立配额池，取最小值为瓶颈。':
    '目前生效的並發上限——可能低於設定值（自適應降速在撞到 429 後會暫時減半，成功後逐步回升）。多個模型／金鑰各有獨立的配額池，以最小值為瓶頸。',

  // ---- SettingsView.vue：提交身分 ----
  '提交作者名（Agent 自动提交的 git user.name；留空跟随环境）': '提交作者名稱（Agent 自動提交的 git user.name；留空則跟隨環境）',
  '提交作者邮箱（git user.email；留空跟随环境）': '提交作者電子郵件（git user.email；留空則跟隨環境）',
  '企业审计用它区分「Agent 提交」与「人工提交」；项目可在项目设置里单独覆盖。':
    '企業稽核用它區分「Agent 提交」與「人工提交」；專案可在專案設定中單獨覆寫。',
  'alice@example.com': 'alice@example.com',
  'email': 'email',

  // ---- SettingsView.vue：儲存目標 / 備份 / 封存 ----
  '存储目标': '儲存目標',
  '配置备份与项目任务归档共用这些目标；local 为内置本地目标（配置目录 backups/），无需声明。':
    '設定備份與專案任務封存共用這些目標；local 為內建的本機目標（設定目錄 backups/），無需宣告。',
  '密钥留空 = 保持不变。': '金鑰留空 = 保持不變。',
  '目标名': '目標名稱',
  '如 my-s3 / my-webdav / my-local': '如 my-s3 / my-webdav / my-local',
  '本地目录 (local)': '本機目錄 (local)',
  'S3 兼容': 'S3 相容',
  '目录（留空 = backups）': '目錄（留空 = backups）',
  'WebDAV 目录 URL': 'WebDAV 目錄 URL',
  '用户名（留空 = 匿名）': '使用者名稱（留空 = 匿名）',
  '密码（留空 = 保持不变）': '密碼（留空 = 保持不變）',
  'Endpoint（空 = AWS）': 'Endpoint（空 = AWS）',
  'Bucket': 'Bucket',
  'Region': 'Region',
  'Access Key（留空 = 保持不变）': 'Access Key（留空 = 保持不變）',
  'Secret Key（留空 = 保持不变）': 'Secret Key（留空 = 保持不變）',
  'Session Token（可选）': 'Session Token（選填）',
  '添加目标': '新增目標',
  '配置备份 & 项目归档': '設定備份與專案封存',
  '启用配置备份': '啟用設定備份',
  '备份目标': '備份目標',
  '保留份数': '保留份數',
  '定时自动备份': '排程自動備份',
  '间隔数值': '間隔數值',
  '间隔单位': '間隔單位',
  '小时': '小時',
  '天': '天',
  '周': '週',
  '月': '個月',
  '启用项目归档': '啟用專案封存',
  '归档目标': '封存目標',
  '附带 runs 运行台账': '附帶 runs 執行紀錄',
  '保存备份与归档设置': '儲存備份與封存設定',
  '立即备份': '立即備份',
  '选择要归档的项目': '選擇要封存的專案',
  '立即归档': '立即封存',
  'local — 配置目录 backups/': 'local — 設定目錄 backups/',
  '备份与归档设置已保存并立即生效': '備份與封存設定已儲存並立即生效',
  '配置备份完成：': '設定備份完成：',
  '配置备份完成并推送到 ': '設定備份完成並推送到 ',
  '项目归档完成：': '專案封存完成：',
  '项目归档完成并推送到 ': '專案封存完成並推送到 ',
  '请先选择要归档的项目': '請先選擇要封存的專案',
  '目标可访问，子目录/文件：': '目標可存取，子目錄／檔案：',
  '目标可访问': '目標可存取',

  // ---- SettingsView.vue：看板存取密碼 ----
  '看板访问密码': '看板存取密碼',
  '与调度/端口/日志保留解耦：此处的保存只提交密码改动。建议外网部署时设置强密码。':
    '與排程／連接埠／日誌保留分離：此處的儲存只送出密碼變更。建議對外網路部署時設定強密碼。',
  '保存访问密码': '儲存存取密碼',
  '密码未修改，无需保存': '密碼未變更，無需儲存',

  // ---- UsageView.vue ----
  '点击展开/收起该角色的最近运行': '點擊展開／收合該角色的最近執行紀錄',
  '该角色暂无运行记录': '該角色尚無執行紀錄',
}

function patch(file, pack, label) {
  let src = fs.readFileSync(file, 'utf8')
  const eol = src.includes('\r\n') ? '\r\n' : '\n'
  src = src.replace(/\r\n/g, '\n')
  const end = src.lastIndexOf('\n} as Record<string, string>')
  if (end < 0) throw new Error(file + ': 找不到对象收尾')

  // 现有 key：从源码按字面解析（与语言包求值结果一致的方式是直接 import，这里用轻量正则 + JSON 等价判断兜底）
  const existing = new Set()
  const re = /^[ \t]*(["'])((?:\\[\s\S]|(?!\1)[^\\])*)\1[ \t]*:/gm
  let m
  while ((m = re.exec(src))) {
    try { existing.add(JSON.parse('"' + m[2].replace(/\/g/, '\\').replace(/\n/g, '\n').replace(/"/g, '\\"') + '"')) } catch { existing.add(m[2]) }
  }

  const lines = []
  const dup = []
  const keys = Object.keys(pack)
  if (new Set(keys).size !== keys.length) throw new Error(label + ': 翻译表内有重复 key')
  for (const k of keys) {
    if (existing.has(k)) { dup.push(k); continue }
    lines.push(`  ${JSON.stringify(k)}: ${JSON.stringify(pack[k])},`)
  }
  if (lines.length === 0) {
    // 幂等：全部条目已在语言包里时不再动文件（否则会追加空注释块）
    console.log(`${label}: +0  (already present, skipped: ${dup.length})`)
    return
  }
  const block = '\n  // 历史欠账补齐：0.26~0.33 的备份归档 / 存储目标 / 并发预算 / 工具协议 / 依赖图等\n' + lines.join('\n')
  src = src.slice(0, end) + block + src.slice(end)
  fs.writeFileSync(file, eol === '\r\n' ? src.replace(/\n/g, '\r\n') : src)
  console.log(`${label}: +${lines.length}${dup.length ? `  (already present, skipped: ${dup.length})` : ''}`)
  for (const k of keys) if (!EN[k] || !TW[k]) throw new Error('EN / TW 翻译表 key 不一致: ' + k)
}

const allEn = Object.keys(EN), allTw = Object.keys(TW)
if (allEn.length !== allTw.length || allEn.some(k => !(k in TW))) {
  throw new Error(`EN/TW key 集合不一致: en=${allEn.length} tw=${allTw.length}`)
}
patch('src/locales/en.ts', EN, 'en')
patch('src/locales/zhTW.ts', TW, 'zhTW')
console.log(`total: ${allEn.length}`)
