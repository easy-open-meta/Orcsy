"""CLI 默认配置模板（`CONFIG_NAME` / `CONFIG_EXAMPLE`；从 orcsy/__main__.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

CONFIG_NAME = "config.yaml"
CONFIG_EXAMPLE = """\
# orcsy 配置文件
# 复制为 config.yaml 后按需修改；含 api_key 的文件不要提交到仓库。

llm:
  # 协议类型：openai（OpenAI 兼容，覆盖 DeepSeek/GLM/Kimi/通义/Ollama/vLLM 等）或 anthropic
  provider: openai
  # 二选一：首次启动会把明文 api_key 迁入 OS 凭据库（Windows 凭据管理器 /
  # macOS Keychain / Linux Secret Service），成功后此处自动改写为：
  #   api_key_ref: "secret://orcsy/llm/default"
  # 也可直接填 api_key_ref（Docker/headless 用 ORCSY_SECRET_BACKEND=env 注入）。
  api_key: "sk-xxxx"
  # OpenAI 兼容服务示例：
  #   DeepSeek:  https://api.deepseek.com/v1        model: deepseek-chat
  #   GLM智谱:   https://open.bigmodel.cn/api/paas/v4  model: glm-4-plus
  #   Kimi:      https://api.moonshot.cn/v1         model: moonshot-v1-32k
  #   OpenAI:    https://api.openai.com/v1          model: gpt-4o
  #   Ollama:    http://127.0.0.1:11434/v1          model: qwen2.5-coder:14b
  base_url: https://api.deepseek.com/v1
  model: deepseek-chat
  temperature: 0.2
  max_tokens: 8192
  max_context_tokens: 131072 # 模型上下文窗口（tokens）；看板选模型时可自动填充
  enable_thinking: false     # 请求侧开启模型思考（anthropic 必须；多数兼容服务默认返回）
  reasoning_effort: ""       # 模型推理档位：仅模型列表回报 reasoning_levels/
                             # supported_reasoning_levels 时看板才显示选项；留空=不传
                             # （OpenAI 兼容映射 reasoning_effort；anthropic 映射 thinking 预算比例，需开启思考）
  timeout_seconds: 300       # 单次模型请求超时（秒）；-1 = 不超时（挂起时看板「强制停止」
                             # 可打断）；思考型模型/长任务建议 600~900 或 -1
  retry_count: 5             # 厂商故障（429/5xx/超时/网络）原地重试次数（不含首次；0 = 不重试）
  retry_cooldown_seconds: 0  # 每次重试前至少等待秒数；0 = 内置指数退避（2/4/8/15/30s）
  tool_protocol: native      # 工具调用协议：native=原生 function calling；text=文本
                             # 协议兜底（服务端工具解析器与推理输出互斥的中转用）
  extra_body: {}             # 扩展请求体（OpenAI 兼容）：逐键合并进 chat/completions；
                             # 中转兼容开关，例 {"tool_choice": "required",
                             # "enable_thinking": false}

scheduler:
  interval_seconds: 300      # 每轮扫描间隔（秒）
  max_parallel_agents: 1     # 并行 Agent 数：1 串行；>1 时多项目同时执行
  run_once: false            # true 时只执行一轮就退出（适合手动触发/定时任务外部调度）

logging:
  level: INFO
  file: logs/orcsy.log
  retention_days: 7          # 日志保留天数：写满 N 天归档进 logs/archive/，超过 N 天的旧日志清理；0 关闭
  max_total_mb: 200          # 日志总占用上限（MB）：活动日志+滚动备份+归档合计超限即从最旧删起；0 不限制

runlog:                      # 运行台账：每个任务一个 run 目录（事件流 / diff / 测试 / 审查 / 用量）
  enabled: true              # 关闭后不写台账（看板回放为空），不影响任务执行
  # dir: ""                  # 自定义目录；留空 = 配置文件同级 runs/（不写入受管仓库；看板「设置 → 运行台账」亦可修改）
  retention_days: 30         # 保留天数；0 = 不按时间清理
  max_total_mb: 500          # 总占用上限（MB）：超限从最旧 run 删起；0 = 不限制

budget:                      # 预算硬闸：超限停止执行；默认关闭
  enabled: false
  max_tokens_per_task: 0             # 单任务上限（prompt+completion tokens）；0 = 不限制
  max_tokens_per_project_per_day: 0  # 单项目当日上限（本地自然日）；0 = 不限制
  max_cost_per_task_cny: 0           # 单任务成本上限（元）；需在 prices 配单价才生效
  usd_to_cny_source: auto            # 汇率来源：auto 自动获取（中国货币网中间价，备用 jsDelivr）/ manual 手动
  usd_to_cny: 7.2                    # 汇率/回退值：manual 模式使用；auto 模式获取成功后会同步为最近一次成功汇率
  # prices:                          # 每百万 tokens 的单价（币种缺省人民币；美元单价另标 currency: usd）
  #   deepseek-chat: {prompt: 1.0, completion: 2.0, cache: 0.2}  # cache 缺省=按 prompt 单价
  #   gpt-5: {prompt: 1.25, completion: 10.0, currency: usd}      # 按美元计价的外国模型

resilience:                  # 熔断停机：连续失败/窗口失败率触发项目暂停
  enabled: true
  max_consecutive_failures: 3      # 连续失败次数；0 = 不按此规则
  window_minutes: 120              # 失败率统计窗口（分钟）
  max_failure_rate: 0.6            # 窗口内失败率阈值；0 = 不按此规则
  min_samples: 5                   # 窗口内最少样本数
  auto_resume: false               # true = 窗口结束后自动恢复（默认人工恢复）

egress:                      # 统一出口白名单：应用自身发起的 HTTP 只允许白名单主机
  mode: allowlist            # allowlist（默认）| off（排障用，全部放行且不写拒绝审计）
  extra_hosts: []            # 追加主机：网页抓取、内网代理等（如 api.example.com / *.example.com）
                             # 模型/Issue/镜像/更新源主机按各自配置自动放行，无需重复填写；
                             # 回环地址（127.0.0.1/localhost）不是出网，始终放行；
                             # Agent 子进程（npm/pip/git）的出网不在应用层拦截范围
  audit: true                # 拒绝时写 logs/audit.jsonl（action=egress.deny）

web:
  host: 127.0.0.1            # 看板监听地址；手机远程访问改为 0.0.0.0（绑定全部网卡，
                             # 需先设置 auth_password 或 api_keys），启动后终端会打印
                             # 局域网地址与手机扫码二维码，看板右上角「手机连接」同理
  port: 5116                 # 看板端口（被占用时可改这里，或启动时用 --port 覆盖）
  open_browser: true         # 启动时自动打开浏览器
  auth_password: ""          # 看板登录密码：非空则所有页面/API 需先登录；
                             # host 非回环（0.0.0.0 / 局域网 IP）时必须设置（或配置 api_keys），否则拒绝启动；
                             # 留空 = 关闭鉴权，仅限 127.0.0.1 本机使用（零打扰）；
                             # 密码以 PBKDF2 密文存储，忘记时运行 orcsy reset-password 快捷重置
  # api_keys:                # 静态 API 密钥列表（供第三方系统、CI/CD、Webhook 自动化调用）：
  #   - "sk-orcsy-app-xxxxxxxx" # 请求时通过 Authorization: Bearer <key> 或 X-API-Key: <key> 鉴权，
  #                           # 免去模拟登录换取 Cookie 的流程，重启服务后凭证永久有效。
  # cors_origins:            # 跨域资源共享允许的来源列表（默认 ["*"] 允许任意来源）：
  #   - "*"                  # 支持企业内网 Portal、第三方前端单页直接以跨域 AJAX/fetch 调用系统 API
  # trusted_proxies:         # 受信任的反向代理 IP（单 IP 或 CIDR 网段）。手机经
  #   - "127.0.0.1"          # Nginx/Caddy/FRP 反代接入时，反代的对端 IP 恒为
  #   - "::1"                # 127.0.0.1——只有对端在此名单内才采信 X-Forwarded-For
  #   - "172.17.0.0/16"      # 解析真实客户端 IP（登录限速按真实 IP 计数，避免
                             # 反代部署误锁 127.0.0.1 导致本机也进不去的 DoS）。
                             # 默认信任本机回环；置空列表 [] = 完全不采信转发头
  # public_url: ""           # 可选：对外暴露的访问地址（如 https://orcsy.example.com），
                             # 用于「手机连接」二维码与连接向导展示；留空 = 仅展示
                             # 局域网/本机地址

# tools:                     # Agent 工具开关（全局默认）：未列出的常规工具默认启用。
#   browser: true            # 可一键按组开关：browser（10个浏览器工具）/ dev_server（3个后台服务工具）；
#   dev_server: true         # 亦可单独开关 http_request；本地调试类工具默认关闭，按需激活。
#   run_command: false       # 常规工具默认启用，可置 false 单独禁用：list_dir / read_file /
#   web_fetch: false         #   write_file / edit_file / multi_edit / delete_file / move_file /
#                            #   grep / find_files / run_command / read_skill / web_fetch；
#                            #   finish 是任务结束的协议工具，不可禁用

# commands:                  # 命令白名单开关（对默认白名单逐命令禁用/启用）：
#   git: false               # 例：禁用 git（run_command 将拒绝一切 git 命令）；
#   msbuild: false           # 未列出的命令保持默认放行。项目级 allowed_commands
#                            # 仍可整表替换默认（见 projects 示例）
#                            # 默认白名单含 python/node/cargo/go/dotnet/mvn/
#                            # gradle/cmake/git、winget/scoop/choco 等包管理器、
#                            # powershell/curl/tar/setx（env-setup 镜像直下需要）
#                            # 及 where/cmd/dir、ls/cat/wc/head/tail/grep 等
#                            # 只读探测/统计命令（sed/awk/rm 等可写盘的不放）

# env:                       # 注入 Agent 子进程（run_command）的环境变量：
#   vars:                    #   国内网络拉依赖失败（EOF/超时）时配镜像/代理即可，
#     GOPROXY: https://goproxy.cn,direct      # Go 模块镜像
#     # HTTP_PROXY: http://127.0.0.1:7890    # 有代理时（Node/Python 一并生效）
#     # PIP_INDEX_URL: https://pypi.tuna.tsinghua.edu.cn/simple
#                            # 不允许覆盖 PATH/SYSTEMROOT/COMSPEC/WINDIR
#   path_autofix: false      # 任务启动时自动扫描本机工具（node/npm/go/java 等），
#                            # 缺失目录追加写入用户 PATH（HKCU，只增不删、写前
#                            # 备份）；默认 false——系统级修改，看板设置页可开

# mirrors:                   # 镜像源管理（看板设置页「镜像源管理与测速选源」可视化编辑）：
#   custom:                  #   用户添加的镜像源（按类别分组）；Agent 下载安装包/配依赖
#     goproxy:               #   代理前测速，自动用最快的源。类别：go_dist（Go 安装包）/
#       - https://goproxy.internal.example.com/  # goproxy（Go 模块代理）/ npm / pip /
#   disabled:                #   node_dist（Node 安装包）/ jdk / python_dist（Python 安装包）
#     - https://goproxy.io   #   disabled 为禁用的源 URL（内置/自定义皆可禁用）；
#                            #   测速结果存同目录 mirror_speeds.json，不写入本文件

permissions:
  mode: full_access          # Agent 访问权限（全局默认）：
                             #   full_access   完全访问——不询问，减少确认次数（默认，与历史行为一致）
                             #   autonomous    自主模式——仅高风险操作询问（delete_file / move_file / run_command）
                             #   ask_on_change 变更前询问——一切变更操作询问（写/改/删/移文件、执行命令）
                             # 询问 = 任务挂起等待看板顶栏「🔔 待审批」批准/拒绝；项目级可用
                             # projects[].permission_mode 覆盖
  timeout_minutes: 30        # 审批挂起超时（分钟，1~1440）：无人响应自动拒绝，任务不会永久挂起

operation_policy:            # 操作级风险策略（SEC-02，默认关闭；开启后 deny 优先）
  enabled: false             # full_access 也不绕过 deny；commit/merge 默认询问、deploy 默认拒绝
  rules:                     # 风险档：read / test / local_write / commit / merge / deploy
    read: allow              # 只读
    test: allow              # 测试命令
    local_write: allow       # 本地写文件/构建/安装
    commit: ask              # git commit / tag
    merge: ask               # git merge / rebase / pull
    deploy: deny             # git push / npm publish / kubectl / helm / scp 等
  deny_patterns: []          # 额外拒绝的 glob（对完整命令字符串匹配，如 "git push --force*"）

exec_sandbox:                # 最小权限执行层（SEC-03，默认关闭；仅作用于 Agent run_command）
  enabled: false
  scrub_env: true            # 移除敏感环境变量（KEY/TOKEN/SECRET/PASSWORD/CREDENTIAL/AUTH）
  env_deny_patterns: ["*KEY*", "*TOKEN*", "*SECRET*", "*PASSWORD*", "*CREDENTIAL*", "*AUTH*"]
  env_allow: []              # 例外保留的变量名（如 ORCSY_DEBUG）
  command_prefix: []         # 可选沙箱前缀 argv，如 ["bwrap", "--unshare-net", "--dev-bind", "/", "/"]
                             # Windows 无内置隔离；不配前缀时仅做环境净化
  windows:                   # Windows 原生沙箱（SEC-06；Runner 优先，不可用时 fail closed）
    enabled: false
    profile: OrcsySandbox
    grant_project_acl: true  # 给项目目录授予 Modify；关闭则需自行预授权
    grant_paths: []          # 额外授予 Read+Execute 的工具链目录（如 C:\\Python312）
    job_memory_mb: 0         # 0 = 不限制单进程内存
    job_process_limit: 0     # 0 = 不限制活动进程数
    mode: appcontainer       # appcontainer（AppContainer SID）/ localuser（低权限本地用户，每 run 重置随机密码）
    localuser_name: OrcsySandboxUser
    network_mode: off        # off（无网络）/ full（完全放行）/ allowlist（按域名/端口 WFP 过滤）
    network_allow: []        # host[:port]，host 支持域名/IP/CIDR，如 ["pypi.org:443", "127.0.0.1:8000"]
                             # 域名在命令启动时由宿主解析一次；沙箱内 DNS 查询需另放行 DNS 服务器:53

transactional_sandbox:     # 任务级事务沙盒（SEC-01 MVP，默认关闭；仅每任务 worktree）
  enabled: false
  mode: worktree            # 首版只支持 worktree
  rollback_on: [cancelled, execution_error]
                            # 触发回滚：cancelled / execution_error；审查/CI/质量门失败默认保留成果供返工

code_graph:                  # 代码图谱索引（CTX-01，默认关闭）：Agent 先用 code_map 锁定候选文件
  enabled: false
  max_files: 5000            # 单次索引文件上限（100~20000）
  max_file_kb: 512           # 单文件大小上限（16~4096 KB）；超限跳过
  # 支持 Python / JS / TS / Vue / Go / Rust / C# / Java / Kotlin 符号与本地导入边；
  # 索引按文件 mtime/size 增量缓存到 <配置目录>/state/code_graph/。

lsp:                         # LSP 语义层（multilspy，默认关闭）
  enabled: false             # 开启后 code_map 支持 definition/references/document_symbols/workspace_symbols
  timeout_seconds: 20        # 语言服务器启动/查询超时
  max_results: 100           # 单次最多返回结果
  languages: [python]        # 允许启动的 LSP：python/typescript/javascript/go/rust/java/csharp/cpp/php/ruby/kotlin/dart/elixir

replan:                      # 动态重规划（ORC-01，默认关闭）
  enabled: false
  max_replans: 2             # 每个计划最多重规划次数（1~10），超出交人工
  time_multiplier: 2.0       # 实际耗时超过 estimate_minutes 的倍数触发（1.0~10.0）

update:
  repo: https://gitee.com/java-and-net/Orcsy   # 更新源仓库：Gitee / GitHub 均可（默认官方 Gitee 源，可改成自己的镜像；Release 附件放安装包）
  token: ""                    # 私有仓库的私人令牌；公开仓库可留空
  auto_check: true             # 启动后自动检查一次更新
  channel: latest              # 更新通道：latest（最高版本）/ stable（Release 说明标注「发布通道：stable」的最新版本）

task_approval:                 # 任务审批门：任务执行前挂起等人在看板同意/拒绝（默认关闭）
  enabled: false               # 未标注的任务是否也需要审批；任务文件里 requires_human_approval: true/false 优先于此开关
  timeout_minutes: 0           # 审批超时（分钟）；0 = 一直等待
  timeout_action: block        # 超时后：block 转受阻 / reject 视为拒绝 / remind 仅提醒一次继续等待

task_comments:                 # 任务评论区：评论里 @成员 触发只读 Agent 给意见（仅建议，不改任务状态）
  enabled: true
  max_concurrent: 2            # 全部任务合计同时在跑的 @Agent 运行数
  max_per_task: 1              # 单个任务同时在跑的 @Agent 运行数
  max_per_task_daily: 20       # 单个任务每天最多 @ 次数
  max_turns: 8                 # 单次 @Agent 只读探索的轮数上限

notify:
  sound: true                  # 任务结束提示音：完成/受阻时播程序内置提示音（cancelled 不提醒）
  system: true                 # 系统通知：完成/受阻时弹托盘气泡（看板没开也能收到；--no-tray 启动则无渠道）

alerts:                        # 外部告警（邮件 / Webhook）：任务完成/受阻/审查退回/待审批/
  enabled: false               #   熔断/预算暂停时推送给提前设定的人；默认关闭，配置后开启。
  scan_seconds: 30             # 状态事件扫描周期（10~300 秒）
  max_per_minute: 30           # 全局限流：所有通道合计每分钟最多发送条数
  email:
    enabled: false
    smtp_host: ""              # SMTP 服务器，如 smtp.example.com
    smtp_port: 465
    security: ssl              # ssl | starttls | none
    username: ""
    # password: ""             # 建议不写明文：看板保存时自动存 SecretStore，只留 password_ref
    password_ref: ""
    from: ""                   # 留空 = username
    to: []                     # 收件人列表，如 ["ops@example.com"]
    subject_prefix: "[Orcsy]"
    verify_tls: true
    timeout_seconds: 15
  webhook:
    enabled: false
    url: ""                    # 如 https://hooks.example.com/orcsy（本机回环允许）
    # secret: ""               # 可选 HMAC 签名密钥；建议看板保存走 SecretStore
    secret_ref: ""
    verify_tls: true
    timeout_seconds: 10
    headers: {}
  # 规则可按事件覆盖：enabled/channels/cooldown_seconds/
  # repeat_interval_seconds/max_repeats/projects/priorities
  rules:
    task_done: {enabled: true, channels: [email, webhook]}
    task_blocked: {enabled: true, channels: [email, webhook], cooldown_seconds: 300}
    review_rejected: {enabled: true, channels: [email, webhook], cooldown_seconds: 600}
    review_pending: {enabled: false, channels: [email]}
    approval_pending: {enabled: true, channels: [email, webhook], repeat_interval_seconds: 1800, max_repeats: 6}
    project_paused: {enabled: true, channels: [email, webhook], repeat_interval_seconds: 3600, max_repeats: 6}
    budget_paused: {enabled: false, channels: [email]}

masking:
  enabled: true                # 数据脱敏：密码/密钥等敏感信息发送模型厂商前在本地掩除
                               # （只运行在内存中不写磁盘，任务结束即清除映射）。
                               # 高置信规则默认生效：sk- 全系变体（sk-ant-/sk-or-/sk-tp-/sk-sp-/sk-kimi-/sk-cp-/sk-api-）/tp-/xai-/gsk_/hf_/co_/ark-/AKID/bce-v3/glpat-/AKIA/AIza/xox-/
                               # JWT/PEM 私钥块/Bearer/URL token 参数/连接串密码段
  enhanced_rules: false        # 键值对增强规则（api_key=xxx、"password": "xxx" 等，
                               # key 保留 value 掩除）：误伤面大（文档示例/测试夹具
                               # 里的假密钥也会被替换），默认关闭，按需开启
  custom_patterns: []          # 自定义脱敏正则列表（整段匹配替换；≤20 条、每条
                               # ≤500 字符、须可编译），例：["PROJECT_SECRET_[A-Za-z0-9]{16,}"]

# review:                    # 任务审查（Review Agent）：任务完成合并前由独立审查
#   enabled: true            #   agent 检查任务成果，通过才合并主分支并归档。
#   llm: ~                   #   审查模型绑定（provider/api_key/base_url/model 等，同 llm
#                            #   字段）；默认 ~（不配置）= 审查未启用，行为与旧版一致。
#                            #   配置后即对全部项目生效（项目级 review_enabled 可关）；
#                            #   审查模型必须与任务模型不同（同名配置拒绝启动/保存）
#   max_turns: 10            #   审查工具循环轮数上限（1~100，含跑测试的轮次）
#   max_review_rounds: 2     #   返工次数全局默认（1~10）：累计审查不通过达到上限即转
#                            #   blocked 等人工；项目级 review_max_rounds 可覆盖
#   allow_test_commands: true  # 审查 agent 可用 run_command 跑测试/构建验证（受项目
#                            #   命令白名单与访问权限审批门约束）；false = 纯只读审查
#   squash_merge: true       #   返工任务通过审查后 merge --squash 收敛 WIP 提交为
#                            #   单提交；false = 一律 --no-ff
#   security_enabled: true   #   独立安全审查轮：AI 审查前做确定性密钥扫描 + 可选
#                            #   依赖 CVE；默认开启，不额外调用模型
#   security_fail_on: major  #   安全门阻断阈值：major（默认，密钥 + CVE 都阻断）|
#                            #   blocker（仅高置信密钥阻断，CVE 只留证据不阻断）；
#                            #   独立于项目 quality_gate.fail_on
#   max_issues: 100          #   任务正文/返工输入保留的问题条数上限（1~500，按严重度
#                            #   优先）；完整问题清单仍在运行台账中
#   require_evidence: true   #   blocker/major 必须附验收标准与证据（或复现命令）；
#                            #   缺失自动降级为提示，防止无依据的挑刺阻断合入
#   require_rework_verification: true  # 返工轮 completed 前必须运行 test/build/lint/
#                            #   typecheck 并成功；review_no_tests 任务可豁免
#   verify_repro: true       #   审查问题提供 repro_command 时由系统复跑；退出码 0
#                            #   （未复现）降级为提示，只允许测试/构建/静态检查类命令

# subagent:                  # 子代理并发预算（delegate_explore 打给厂商的并发请求数）：
#   max_parallel: 4          #   同一配额池（base_url + api_key + model）的在途请求上限 1~16。
#                            #   与「单次最多派 4 个子代理」的熔断值无关；低配额套餐可调小
#   adaptive: true           #   按厂商 429 / Retry-After 自动对半降并发、成功后逐步爬回。
#                            #   false = 始终固定为 max_parallel（厂商不返回限流头时建议保持 true）

# local_debug:               # 本地调试配置（驱动 Chrome/Edge 浏览器与管理后台服务）：
#   browser: auto            #   浏览器引擎：auto（优先 Chrome，无则回退 Edge）/ chrome / edge
#   browser_executable: ""   #   自定义可执行文件路径；留空自动探测
#   headless: true           #   true=无头静默；false=桌面弹窗（可直观围观 Agent 操作页面）
#   allowed_hosts:           #   允许访问的主机白名单（防内网渗透；硬禁区如元数据地址恒拒）
#     - localhost
#     - 127.0.0.1
#     - "::1"
#   navigation_timeout_seconds: 30    # 页面导航及等待超时（秒，5~300）
#   service_ready_timeout_seconds: 60 # 后台开发服务就绪探针超时（秒，5~600）
#   max_services: 3                   # 单任务最大后台并发服务数（1~10）
#   artifacts_retention_days: 7       # 截图工件保留天数（0=不清理）

# git:                         # Git 自动化工作流配置：
#   commit_and_merge: false    # 任务完成后是否自动提交代码并合并回主分支（默认关闭：
#                              # 改动直接留在工作区，方便人工检查与自由提交；
#                              # 开启后在独立 worktree 分支完成开发并自动提交合并）

# 存储目标 + 备份/归档：配置备份（backup）与项目任务归档（archive）共用这些目标。
#   local 是内置隐含目标（写到配置目录 backups/），无需声明。
# storage_targets:
#   my-webdav:
#     type: webdav
#     url: https://dav.example.com/orcsy/   # WebDAV 目录 URL
#     username: ""                          # Basic Auth 用户名；留空 = 匿名
#     password: ""                    # Basic Auth 密码
#   my-s3:
#     type: s3
#     endpoint: https://s3.example.com      # 空 = AWS；MinIO/兼容空间填 endpoint
#     bucket: orcsy-backups
#     region: us-east-1
#     access_key: ""
#     secret_key: ""
#     # session_token: ""                   # 可选会话令牌
# backup:
#   enabled: false            # 升级前自动备份是否也推送到远端（本地始终留一份）
#   target: local             # storage_targets 中的目标名；local = 内置本地
#   keep_last: 10
# archive:
#   enabled: false
#   target: local             # 项目任务归档目标名；local = 内置本地
#   include_runs: false       # 是否附带 runs/<项目> 运行台账（审计留痕）
#   keep_last: 10
# approval_providers:          # 外部审批 Provider（Phase 2 quorum 用；默认无）
#   gitlab:
#     type: gitlab
#     base_url: https://gitlab.example.com
#     project_id: "123"
#     token: ""
#     callback_secret: ""
#   github:
#     type: github
#     repo: owner/name
#     token: ""
#     callback_secret: ""
#   feishu:
#     type: feishu
#     app_id: ""
#     app_secret: ""
#     approval_code: ""
#     originator_user_id: ""   # 发起审批的飞书 user_id
#     form_widget_id: ""       # 可选：审批表单文本控件 ID
#     callback_secret: ""
#   dingtalk:
#     type: dingtalk
#     app_key: ""
#     app_secret: ""
#     process_code: ""
#     originator_user_id: ""   # 发起审批的钉钉 userid
#     dept_id: -1              # 发起部门（-1 = 根部门）
#     callback_secret: ""
# approvers:                    # email ↔ Provider 身份（quorum 计数唯一口径）
#   alice@example.com:
#     gitlab: alice
#     github: alice-gh
#     feishu: ou_xxx
#     dingtalk: userid_xxx
# risk_approval:               # 合入前风险审批（默认关闭）
#   enabled: false
#   policy:                    # low / medium / high → off | single | quorum
#     low: off                 #   低风险：不加门
#     medium: off              #   中风险：默认只记录风险事件
#     high: single             #   高风险：看板单人批准；quorum 走外部 Provider
#   provider: gitlab           # policy=quorum 时必填（引用 approval_providers 名称）
#   quorum:
#     high: 2                  # quorum 等级至少 2 人
#   allowed_approvers:
#     high: [alice@example.com] # 必须与 quorum 人数匹配且在 approvers 注册
#   callback_url: "https://<domain>/api/risk-approval/callback/{provider}"
#   poll_interval_seconds: 20
#   timeout_minutes: 60        # 等待上限；超时即阻断
#   extra_high_risk_paths: []  # 追加高风险 glob（如 ["src/billing/**"]）

# agent_profiles:              # 全局 Agent 角色预设池（多模型项目小组使用，可选）：
#   pm_default:                #   预设 ID
#     name: "项目经理 PM"        #   显示名称
#     role: pm                 #   角色类型：pm | architect | backend | frontend | qa | devops | ui_critic | security | custom
#     llm:                     #   独立模型绑定（缺省字段继承全局 llm）
#       model: claude-3-7-sonnet-20250219
#     max_turns: 40            #   工具循环轮数上限
#     extra_prompt: "拆分子任务时写清接口契约与验收命令"
#   architect_default:
#     name: "系统架构师"
#     role: architect
#     llm:
#       model: claude-3-7-sonnet-20250219
#   backend_default:
#     name: "后端开发"
#     role: backend
#     llm:
#       model: deepseek-chat
#   frontend_default:
#     name: "前端开发"
#     role: frontend
#     llm:
#       model: claude-3-7-sonnet-20250219
#   qa_default:
#     name: "测试工程师"
#     role: qa
#     llm:
#       model: gpt-4o
#     allow_test_scripts: false # 是否允许编写自动化测试脚本（默认只读不改源码）

# 通用 Harness（P1，可选）：本机可信 CLI 注册表；默认全部 builtin。
# 项目设置 runner: external + harness: <名称> 后，代码任务交给该 CLI 执行；
# 仅支持已启用 Git worktree 的代码任务，PM/QA 仍走内置 Agent。
# harnesses:
#   local-coder:
#     executable: /opt/coder/bin/coder   # 必须绝对路径
#     args: ["run", "--non-interactive", "--output", "jsonl"]
#     input: stdin                       # stdin | prompt_file
#     output: jsonl                      # jsonl（text 仅诊断，不自动判成功）
#     timeout_seconds: 1800
#     model_identity: ""                 # 开启审查时必填，用于证明独立模型
#     reports_usage: false               # 硬预算开启时必须为 true，且终结事件带 usage
harnesses: {}

# 受管项目列表：每个项目由一个独立 Agent 负责。
# 推荐直接在看板「项目与设置」页可视化新建（会自动创建任务目录与 AGENT.md）；
# 也可手动添加，格式如下：
projects: []
#  - name: my-app                      # Agent 名称，日志与分支名使用
#    path: D:/Repos/my-app             # 项目根目录（绝对路径）
#    enabled: true
#    tasks_dir: tasks                  # 项目内任务清单目录（相对项目根）
#    guide_file: AGENT.md              # 项目内开发指引文件（相对项目根）
#    max_tasks_per_cycle: 1            # 每轮最多处理的任务数
#    max_agent_turns: 40               # 单个任务的 Agent 工具循环轮数上限（-1 = 不设上限）
#    # allowed_commands:               # Agent 可执行的命令白名单（缺省用内置默认：
#    #   - python                      #   python/pytest/node/npm/pnpm/yarn/cargo/go/
#    #   - pytest                      #   dotnet/mvn/gradle/cmake/ctest/git 等）
#    # allowed_branch: main            # 只在该分支上工作；缺省用项目当前分支
#    # llm:                            # 项目专属模型绑定（部分覆盖：只写要换的字段，
#    #   provider: openai              # 其余继承全局 llm 配置；删除本节即回到全局）
#    #   base_url: https://open.bigmodel.cn/api/paas/v4
#    #   api_key: sk-yyy
#    #   model: glm-4-plus
#    # review_enabled: true            # 项目级审查开关（true/false/缺省 = 跟随全局 review.enabled）
#    # review_llm:                     # 项目级审查模型绑定（部分覆盖全局 review.llm；
#    #   model: deepseek-chat          #   删除本节即回到全局审查模型）
#    # review_max_rounds: 3            # 项目级返工次数覆盖（1~10；缺省 = 跟随全局
#    #                                 # review.max_review_rounds）
#    # debug_allowed_hosts:            # 项目级追加的调试主机白名单（只增不减）：
#    #   - 192.168.1.50                #   局域网测试机 / 内部测试域名
#    #   - dev.local
#    # repo:                           # 绑定远程仓库（GitHub/Gitee/GitLab/Gitea），
#    #   url: https://github.com/owner/repo   # 看板「拉取 Issues」把 open Issue 导入任务
#    #   token: ghp_xxx               # token 可选：私有仓库必填，公开仓库可省
#    #                                 #   （明文 token 启动时自动迁入系统凭据库，配置只留 token_ref）
#    #   auto_pull_interval: 600      # 定时自动拉取间隔（秒），最小 60；缺省 = 仅手动拉取
#    # task_sources:                  # 第三方任务源（可绑定多个；单向导入，不回写外部面板）：
#    #   - id: ado-main               #   来源 ID：字母数字/_/-，创建后不可变（进任务文件名与去重键）
#    #     type: azure_devops         #   适配器类型（azure_devops / zentao）
#    #     label: 研发看板             #   展示名（改显示名不影响去重）
#    #     enabled: true              #   禁用后不自动拉取
#    #     base_url: https://dev.azure.com/org   # 面板地址；仅 http(s)，不得带用户名密码
#    #     scope: {project: Fabrikam}  # 要拉取的项目（Azure DevOps 项目 ID 或名；「测试连接」后选择）
#    #     filters: {statuses: [Active, New], types: [Bug, Task]}  # 可选：状态/类型白名单（缺省排除 Closed/Done/Removed）
#    #     mapping: {priority: {1: P1, 2: P2, 3: P3, 4: P4}, require_human_approval: false}
#    #     options: {api_version: '7.1'}  # 可选：Azure DevOps api-version，缺省 7.1，失败自动回退 6.0
#    #     pull: {interval_seconds: 600, limit: 100}  # 定时拉取间隔（0=仅手动）、单次上限 200
#    #                                 #   凭据（Azure DevOps 为 PAT）在看板保存时写入系统凭据库，配置只存 credential_ref
#    #   - id: zt-main                #   禅道来源示例（REST API v1，需禅道 18.x+；开源版/企业版均可）
#    #     type: zentao               #   适配器类型（zentao）
#    #     label: 部门禅道             #   展示名
#    #     enabled: true              #   禁用后不自动拉取
#    #     base_url: https://zentao.example.com   # 禅道根地址（可带子路径；末尾 /index.php、/api.php 自动剥离）
#    #     scope: {execution_id: '4', object: task}  # task 按执行拉取；story/bug 用 {product_id: '1', object: story}
#    #     filters: {statuses: [wait, doing], assigned_to: admin}  # 可选：task 缺省 wait/doing，story/bug 缺省排除 closed
#    #     mapping: {priority: {1: P1, 2: P2, 3: P3, 4: P4}}  # 可选：覆盖默认 pri 1~4 → P1~P4
#    #     pull: {interval_seconds: 0, limit: 100}  # 定时拉取间隔（0=仅手动）、单次上限 200
#    #                                 #   凭据：API Token（at_ 开头）或 账号:密码；看板保存时写入系统凭据库，配置只存 credential_ref
#    # tools:                          # 项目级工具开关覆盖：按工具名逐项覆盖全局 tools
#    #   browser: true                 # 一键开启本地浏览器相关工具（默认关闭）
#    #   dev_server: true              # 一键开启后台开发服务管理工具（默认关闭）
#    #   http_request: true            # 开启本地 API 请求调试工具（默认关闭）
#    # permission_mode: autonomous     # 项目级访问权限覆盖（ask_on_change / autonomous /
#    #                                 # full_access）；缺省 = 跟随全局 permissions.mode
#    # commit_and_merge: true          # 项目级覆盖：任务完成后自动提交并合并代码（默认 false）
#    # premerge_test_enabled: false    # 合入前重测（显式启用）；主工作区须仅含 stage 已验收增量
#    # premerge_test_command:          # argv 字符串数组，不经过 shell
#    #   - npm
#    #   - test
#    # ci:                             # 合入前 CI 门禁：lint / 类型 / 构建 / 测试（默认关闭）
#    #   enabled: true                 #   步骤按顺序在任务 worktree 的已提交成果上执行
#    #   steps:
#    #     - name: lint                #   1~40 字符，步骤内唯一
#    #       command: [ruff, check, .] #   argv 数组，不经过 shell，须在命令白名单内
#    #       timeout_seconds: 300      #   1~3600，默认 300
#    #     - name: unit
#    #       command: [uv, run, python, tests/run_all.py, --unit-only]
#    #       timeout_seconds: 600
#    #       required: false           #   可选步骤失败只告警，不阻断合入（默认 true）
#    # quality_gate:                   # 确定性质量门（VAL-01）：幻觉依赖/未处理异步/退化产物
#    #   enabled: true                 #   默认关闭；在 LLM 审查前执行，FAIL 时审查不得通过
#    #   fail_on: major                #   major（默认，blocker/major 阻断）| blocker
#    #   exclude:                      #   跳过的路径 glob（相对项目根）
#    #     - "**/migrations/**"
#    #   cve_mode: off                 #   off / auto / online / offline；offline 读 cve_snapshot
#    #   cve_snapshot: security/cve-snapshot.json  # 项目内相对路径（offline 必填）
#    # code_graph:                   # 项目级代码图谱覆盖（部分覆盖全局）
#    #   enabled: true
#    #   max_files: 2000
#    # replan:                       # 项目级重规划覆盖（部分覆盖全局）
#    #   max_replans: 3
#    # knowledge_refs:                # 外部知识引用（轻量引用注入）：索引进提示词，Agent 按需 read_knowledge 读取
#    #   - id: api-guide              #   ID：[a-z0-9][a-z0-9_-]{0,39}，项目内唯一
#    #     title: API Guide           #   标题（1~120 字符）
#    #     description: REST endpoints and auth notes  # 可选，<=300 字符（索引内截断到 200）
#    #     kind: file                 #   file（本地文件）/ dir（本地目录）/ url（公网 http(s)）
#    #     path: docs/api.md          #   file/dir：相对项目根的路径，禁止绝对路径与 ..
#    #     enabled: true              #   默认 true
#    #   - id: upstream
#    #     title: Upstream Docs
#    #     kind: url
#    #     url: https://docs.example.com/reference  # url：仅公网 http(s)，按需经出网白名单与 SSRF 校验抓取
#    # team:                           # 多模型 Agent 项目小组编排（自由组合角色）：
#    #   enabled: true                 #   开启小组模式（强制开启按任务 Worktree 沙盒隔离）
#    #   execution_mode: parallel_worktree # 并发策略：parallel_worktree（安全并发）/ sequential（串行）
#    #   chain_within_cycle: true      #   同周期内依赖解锁后是否链式推进下游任务（默认开）
#    #   max_qa_rounds: 3              #   QA 发现 Bug 后的最大回归测试轮数（-1 = 不设上限）
#    #   fallback_role: backend        #   无 PM 时的未指派任务兜底认领角色
#    #   members:                      #   小组成员列表（成员可用 runner: builtin|external
#    #                                 #   覆盖项目执行器；external 须同时配置 harness 并引用顶层 harnesses）
#    #     - id: pm
#    #       profile: pm_default       #   引用全局预设
#    #     - id: architect
#    #       profile: architect_default #   从零项目架构与可运行示例骨架（空项目时 PM 优先指派）
#    #     - id: backend
#    #       profile: backend_default
#    #       llm:                       #   项目内可单独覆盖特定成员的模型
#    #         model: deepseek-reasoner
#    #     - id: frontend
#    #       profile: frontend_default
#    #     - id: qa
#    #       profile: qa_default

"""


__all__ = [
    "CONFIG_NAME",
    "CONFIG_EXAMPLE",
]
