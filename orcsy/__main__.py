"""CLI 入口：orcsy init | validate | run | scan"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

from . import __version__
from .templates import TEMPLATES_DIR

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


def _write_templates(target_root: Path) -> None:
    """把内置模板复制到目标位置（不覆盖已有文件）。"""
    for src in TEMPLATES_DIR.rglob("*"):
        if src.is_dir():
            continue
        rel = src.relative_to(TEMPLATES_DIR)
        dst = target_root / rel
        if dst.exists():
            print(f"  跳过（已存在）：{dst}")
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, dst)
        print(f"  已生成：{dst}")


def cmd_init(args: argparse.Namespace) -> int:
    root = Path(args.dir).resolve() if args.dir else default_data_dir()
    root.mkdir(parents=True, exist_ok=True)
    print(f"初始化 orcsy 目录：{root}")

    config_path = root / CONFIG_NAME
    if getattr(args, "no_config", False):
        # 安装器「初始化示例任务」走这里：只落模板；config 由应用首次启动自动生成
        print("  跳过 config.yaml（应用首次启动时会在默认数据目录自动生成）")
    elif config_path.exists():
        print(f"  跳过（已存在）：{config_path}")
    else:
        config_path.write_text(CONFIG_EXAMPLE, encoding="utf-8")
        print(f"  已生成：{config_path}")

    # 任务/指引模板落到数据目录作参考样本（不覆盖已有），往项目 tasks/ 里复制即可用
    _write_templates(root)

    print("\n接着把 config.yaml 里 llm.api_key 改成你的真实密钥，")
    print("并把 projects 指向你的项目。每个受管项目内需要：")
    print(f"  - <项目>/AGENT.md      开发指引（示例：{root / 'AGENT.md'}）")
    print(f"  - <项目>/tasks/*.md    任务清单（示例：{root / 'tasks'}）")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    from .config import load_config
    from .task_model import scan_tasks

    config_path = find_config(args.config)
    try:
        config = load_config(config_path)
    except (FileNotFoundError, ValueError) as e:
        print(f"配置无效：{e}")
        return 1

    print(f"配置有效：{config_path}")
    print(f"  模型：{config.llm.provider} {config.llm.model} @ {config.llm.base_url}")
    print(f"  调度：间隔 {config.scheduler.interval_seconds}s，并行 {config.scheduler.max_parallel_agents}")

    problems = 0
    for p in config.projects:
        print(f"\n项目 [{p.name}] {p.path} {'(已禁用)' if not p.enabled else ''}")
        if not p.path.is_dir():
            print("  [错误] 项目目录不存在")
            problems += 1
            continue
        guide = p.path / p.guide_file
        if not guide.exists():
            print(f"  [警告] 缺少开发指引 {guide}（将使用默认指引）")
        tasks_dir = p.path / p.tasks_dir
        if not tasks_dir.is_dir():
            print(f"  [警告] 任务目录不存在：{tasks_dir}")
        else:
            open_tasks, errors = scan_tasks(tasks_dir)
            print(f"  open 任务 {len(open_tasks)} 个："
                  + (", ".join(f"{t.id}(P{t.rank})" for t in open_tasks[:10]) or "无"))
            for e in errors:
                print(f"  [警告] 任务文件问题 {e.id}：{e.error}")
    print()
    if problems:
        print(f"发现 {problems} 个错误")
        return 1
    print("校验通过")
    return 0


def cmd_runner(args: argparse.Namespace) -> int:
    """命令执行 Runner 服务（Docker 独立容器；不读取 /data 配置）。"""
    from .runner import serve

    tcp = None
    if getattr(args, "tcp", ""):
        host, sep, port = str(args.tcp).rpartition(":")
        if not sep or not host or not port.isdigit():
            print(f"--tcp 格式应为 HOST:PORT：{args.tcp}")
            return 1
        tcp = (host, int(port))
    socket_path = str(getattr(args, "socket", "") or "").strip()
    if not socket_path and tcp is None:
        print("必须提供 --socket 或 --tcp")
        return 1
    try:
        serve(socket_path=socket_path or None, tcp=tcp,
              root=getattr(args, "root", "/projects"))
    except KeyboardInterrupt:
        pass
    except Exception as e:  # noqa: BLE001 — CLI 顶层给出可读错误
        print(f"Runner 启动失败：{e}")
        return 1
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    from .config import load_config
    from .logging_setup import anchored_log_path, rotate_and_cleanup, setup_logging
    from .scheduler import Scheduler

    config_path = find_config(args.config)
    try:
        config = load_config(config_path)
    except (FileNotFoundError, ValueError) as e:
        _config_fatal(e)
        return 1
    if config.scheduler.run_once or args.once:
        config.scheduler.run_once = True

    log_file = anchored_log_path(config)
    rotate_msg = rotate_and_cleanup(log_file, config.logging.retention_days,
                                config.logging.max_total_mb)
    if rotate_msg:
        print(f"日志维护：{rotate_msg}", file=sys.stderr, flush=True)
    setup_logging(config.logging.level, str(log_file))
    from .runner import configure_from_env
    from .lsp import configure_lsp
    from .secret_store import migrate_config_secrets
    from .config import save_config
    configure_from_env()
    configure_lsp(config.lsp)
    if migrate_config_secrets(config):
        try:
            save_config(config)
        except Exception as e:  # noqa: BLE001 — 迁移写盘失败不阻断启动
            print(f"警告：凭据迁移已写入 SecretStore，但 config.yaml 保存失败：{e}")
    scheduler = Scheduler(config)

    import atexit
    atexit.register(scheduler.stop)

    if config.scheduler.run_once:
        scheduler.run_cycle()
        return 0
    scheduler.run_forever()
    return 0


def default_data_dir() -> Path:
    """默认数据目录：config.yaml / skills/ / logs/ 的家。

    刻意避开「文档」目录——它常被 OneDrive 重定向，云端占位文件在 OneDrive
    未就绪时读不了（EINVAL，开机自启的托盘尤其容易撞上）。%APPDATA%（Roaming）
    是 Windows 应用数据的标准位置：本地实体、始终可写、不受 OneDrive 干扰。
    环境变量 ORCSY_DATA_DIR 可整体改址（测试 / 便携 / 自定义用法）。
    """
    override = os.environ.get("ORCSY_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / "Orcsy"
        return Path.home() / "AppData" / "Roaming" / "Orcsy"
    return Path.home() / ".orcsy"


def _candidate_config_dirs() -> list[Path]:
    """配置可能出现的目录：默认数据目录 > 安装器旧约定（文档目录，兼容待迁移）等。"""
    dirs: list[Path] = [default_data_dir()]
    docs = Path(os.path.expandvars(r"%USERPROFILE%\Documents"))
    # OneDrive 可能重定向"文档"（如 Z:\OneDrive\文档），注册表读真身
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as k:
                raw, _ = winreg.QueryValueEx(k, "Personal")
                docs = Path(os.path.expandvars(raw))
        except OSError:
            pass
    dirs.append(docs / "Orcsy")
    # 改名前的旧数据目录：0.9.0 起启动时自动迁移到默认数据目录，这里兜底兜旧
    dirs.append(docs / "TaskArranger")
    if getattr(sys, "frozen", False):
        dirs.append(Path(sys.executable).parent)
    return dirs


def _readable_config(cand: Path) -> bool:
    """候选配置是否为「当场可读」的普通文件（探针读 1 字节暴露 EINVAL）。"""
    if not cand.is_file():
        return False
    try:
        with cand.open("rb") as f:
            f.read(1)
        return True
    except OSError:
        return False


def _migrate_legacy_config() -> None:
    """把旧「文档」目录的配置一次性迁移到默认数据目录（仅冻结版触发）。

    0.8.x 及更早版本把配置放在 文档\\Orcsy（更早为 文档\\TaskArranger），而
    「文档」常被 OneDrive 重定向，云端占位文件会让开机自启读配置失败。这里把
    旧配置**复制**（不删原件，留作备份）到 %APPDATA%\\Orcsy，此后候选顺序保证
    默认数据目录优先。已迁移过 / 无旧配置时为无操作。
    """
    target_cfg = default_data_dir() / "config.yaml"
    if _readable_config(target_cfg):
        return
    legacy = [d / "config.yaml" for d in _candidate_config_dirs()
              if d != default_data_dir()]
    src = next((c for c in legacy if _readable_config(c)), None)
    if src is None:
        return
    try:
        default_data_dir().mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target_cfg)
        # 技能库与配置同目录存放（0.8.0 起），一并迁移
        src_skills, dst_skills = src.parent / "skills", default_data_dir() / "skills"
        if src_skills.is_dir() and not dst_skills.exists():
            shutil.copytree(src_skills, dst_skills)
    except OSError as e:
        # 迁移失败不阻断启动：find_config 仍会按候选顺序用旧位置
        print(f"提示：旧配置迁移到 {target_cfg} 失败（{e}），暂继续使用 {src}")
        return
    print(f"已把配置迁移到 {target_cfg}\n（原文件保留未动：{src}）")


def _ensure_default_config() -> Path | None:
    """在默认数据目录生成一份模板 config.yaml（0.9.1 起配置不再依赖安装器初始化）。

    仅当**所有候选都不存在**时调用——已有候选只是暂时读不了（OneDrive 占位等）
    时不生成，否则新生成的空配置会遮蔽用户真实配置。生成失败返回 None。
    """
    target = default_data_dir() / "config.yaml"
    if target.exists():
        return None  # 存在但读不了：不覆盖，走失败提示
    try:
        default_data_dir().mkdir(parents=True, exist_ok=True)
        target.write_text(CONFIG_EXAMPLE, encoding="utf-8")
    except OSError as e:
        print(f"自动生成默认配置失败（{e}）。")
        return None
    print(f"已自动生成默认配置：{target}\n"
          f"首次使用请在看板「项目与设置」页填写 llm.api_key 等接入信息。")
    return target.resolve()


def find_config(explicit: str | None) -> Path:
    """配置查找顺序：显式路径 > [开发模式 ./config.yaml > ./run/config.yaml]
    > %APPDATA%\\Orcsy > 文档\\Orcsy > 文档\\TaskArranger（旧） > exe 目录（frozen）。

    只认普通文件且要求当场可读：配置若躺在 OneDrive「文档」目录，开机自启的
    托盘常抢在 OneDrive 就绪之前，云端占位文件 exists() 为真但读取报 EINVAL——
    此时记下原因换下一个候选，而不是带着裸 OSError 崩掉。
    安装版（frozen）不按 CWD 找配置：托盘/快捷方式启动时 CWD 不可控（System32、
    安装目录等），误绑到无关 config.yaml 反而是坑；开发模式保留 CWD 候选。
    所有候选都不存在时，在默认数据目录自动生成模板配置（零配置开箱即用）。
    """
    if getattr(sys, "frozen", False) and not explicit:
        _migrate_legacy_config()  # 一次性把旧「文档」配置迁到 %APPDATA%（已迁移则无操作）
    if explicit:
        p = Path(explicit).resolve()
        if not p.is_file():
            print(f"配置文件不存在或不可读：{p}")
            raise SystemExit(1)
        return p
    candidates: list[Path] = []
    if not getattr(sys, "frozen", False):
        candidates += [Path("config.yaml"), Path("run/config.yaml")]
    candidates += [d / "config.yaml" for d in _candidate_config_dirs()]
    failures: list[str] = []
    any_file = False
    for cand in candidates:
        if not cand.is_file():
            continue
        any_file = True
        try:
            with cand.open("rb") as f:
                f.read(1)  # 探针读一字节：暴露 EINVAL / 触发 OneDrive 水合
        except OSError as e:
            failures.append(f"{cand}：{e}")
            continue
        return cand.resolve()
    if not any_file:
        created = _ensure_default_config()
        if created is not None:
            return created
    searched = "、".join(str(c) for c in candidates)
    print(f"未找到可读取的 config.yaml（已尝试：{searched}）。")
    for f in failures:
        print(f"  读取失败 —— {f}")
    if failures:
        print("若配置位于 OneDrive「文档」目录：请确认 OneDrive 正在运行且文件已下载到本地。")
    print(f"可运行 orcsy init 在 {default_data_dir()} 生成，或用 --config 指定路径；")
    print("推荐直接在看板「项目与设置」页可视化管理。")
    raise SystemExit(1)


def _config_fatal(err: Exception) -> None:
    """配置加载失败的统一出口：控制台打印；冻结环境（托盘无控制台）弹消息框。"""
    msg = f"Orcsy 无法加载配置：\n\n{err}"
    print(msg, file=sys.stderr)
    if getattr(sys, "frozen", False) and sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, msg, "Orcsy 启动失败", 0x10)  # MB_ICONERROR
        except OSError:
            pass


def _display_url(host: str, port: int) -> str:
    """把绑定地址换算成「可打开」的访问 URL（浏览器自动打开/控制台展示用）。

    0.0.0.0 / :: 是「绑定所有网卡」的监听通配符，不是可访问地址——浏览器直接
    访问会报 ERR_ADDRESS_INVALID。绑全零时展示局域网 IP（缺省回环兜底）；
    绑回环时展示标准 127.0.0.1；绑具体地址原样展示。"""
    if host in ("0.0.0.0", "::"):
        from .web import lan_ipv4_addresses

        ips = lan_ipv4_addresses()
        return f"http://{ips[0] if ips else '127.0.0.1'}:{port}"
    if host.startswith("127.") or host in ("::1", "localhost"):
        return f"http://127.0.0.1:{port}"
    return f"http://{host}:{port}"


def _probe_orcsy_instance(host: str, port: int, timeout: float = 1.0) -> bool:
    """探测 host:port 上是否已有 Orcsy 看板在监听。

    用免登录的 /api/auth（而不是 /api/state）：开启登录密码后 /api/state
    会返回 401，曾被误判成「端口被其它程序占用」，随后自动换端口再起一个
    隐藏实例——两个实例同时扫描/执行同一批任务。这里只认 Orcsy 自己返回
    的 JSON 结构，旧版本没有 app 字段也能兼容。
    """
    import json
    import time
    import urllib.request

    probe_host = host
    if host in ("0.0.0.0", ""):
        probe_host = "127.0.0.1"
    elif host == "::":
        probe_host = "::1"
    elif host == "localhost":
        probe_host = "127.0.0.1"
    url_host = f"[{probe_host}]" if ":" in probe_host else probe_host
    url = f"http://{url_host}:{port}/api/auth"
    data = None
    # 回环探测偶发 RST/端口复用抖动：多试几次，避免误判后另起隐藏实例。
    # Connection: close 让探测连接用完即断，不占 keep-alive 线程。
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"Connection": "close"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                if r.status != 200:
                    return False
                data = json.loads(r.read(8192).decode("utf-8"))
            break
        except Exception:  # noqa: BLE001 — 不是 Orcsy / 连不上都按「没有」处理
            if attempt < 3:
                time.sleep(0.15)
                continue
            return False
    if not isinstance(data, dict):
        return False
    return (data.get("ok") is True
            and isinstance(data.get("enabled"), bool)
            and isinstance(data.get("authed"), bool))


def _print_mobile_access_hint(config, host: str, port: int) -> None:
    """移动端远程访问启动提示：局域网地址清单 + 手机扫码二维码（stderr）。

    绑定 0.0.0.0/:: 时枚举非回环局域网 IPv4 并打印二维码（segno 可用时）；
    绑定回环时给一条「如何开放手机访问」的指引。二维码/枚举失败静默跳过，
    不影响启动。
    """
    try:
        from .web import lan_ipv4_addresses

        if host not in ("0.0.0.0", "::"):
            if host.startswith(("127.", "::1")):
                print("提示：当前仅监听本机回环地址，手机无法访问；"
                      "如需手机远程访问，把 config.yaml 的 web.host 改为 0.0.0.0"
                      "（并确保已设置 web.auth_password）。",
                      file=sys.stderr, flush=True)
            return
        ips = lan_ipv4_addresses()
        if not ips:
            return
        print("手机远程访问（同一局域网 Wi-Fi）：", file=sys.stderr, flush=True)
        primary = f"http://{ips[0]}:{port}"
        for ip in ips:
            print(f"  http://{ip}:{port}", file=sys.stderr, flush=True)
        if config.web.public_url:
            primary = config.web.public_url
            print(f"  配置的公网地址：{primary}", file=sys.stderr, flush=True)
        # 终端二维码（segno 缺失/失败静默跳过；URL 清单已足够指导连接）
        import io

        import segno

        buf = io.StringIO()
        segno.make(primary, error="m").save(buf, kind="ans", border=1)
        print(buf.getvalue(), file=sys.stderr, flush=True)
        print("（手机相机/浏览器扫码直达看板）", file=sys.stderr, flush=True)
    except Exception:  # noqa: BLE001 — 提示失败不影响启动
        pass


def cmd_web(args: argparse.Namespace) -> int:
    import socket
    import threading
    import webbrowser

    from .config import load_config, validate_web_security
    from .logging_setup import anchored_log_path, rotate_and_cleanup, setup_logging
    from .scheduler import Scheduler
    from .web import AppState, _load_page, make_server

    # 安装器辅助：只写自启注册表后退出（不启服务）
    if getattr(args, "tray_autostart_on", False):
        from .autostart import enable

        enable()
        return 0

    config_path = find_config(args.config)
    # Web 模式允许暂无 api_key：先把看板跑起来，模型参数可后配
    try:
        config = load_config(config_path, require_api_key=False)
    except (FileNotFoundError, ValueError) as e:
        _config_fatal(e)
        return 1

    from .lsp import configure_lsp
    from .secret_store import migrate_config_secrets
    from .config import save_config
    configure_lsp(config.lsp)
    if migrate_config_secrets(config):
        try:
            save_config(config)
        except Exception as e:  # noqa: BLE001 — 迁移写盘失败不阻断启动
            print(f"警告：凭据迁移已写入 SecretStore，但 config.yaml 保存失败：{e}")

    # 端口/地址：命令行 > 配置文件；端口冲突时自动换一个空闲端口
    host = args.host or config.web.host
    port = args.port if args.port is not None else config.web.port
    if not (0 < port < 65536):
        print(f"端口号不合法：{port}（应为 1~65535）")
        return 1

    def port_free(h: str, p: int) -> bool:
        # 不设 SO_REUSEADDR：Windows 上它允许绑到正在监听的端口，探测会失真
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((h, p))
                return True
            except OSError:
                return False

    fallback_notice = ""
    if not port_free(host, port):
        # 端口被占：可能是已有的本系统实例，探测一下。必须用免登录端点，
        # 否则开了登录密码的实例会被误判成「别的程序」并另起隐藏端口。
        existing = _probe_orcsy_instance(host, port)
        if existing:
            base = _display_url(host, port)
            print(f"检测到已有 Orcsy 实例在运行：{base}")
            if args.port:
                print("该端口已被这个实例占用，请换一个端口再启动另一个实例。")
            else:
                print("本次启动已取消，避免两个实例同时扫描/执行同一批任务；"
                      "如需另起实例，请用 --port 指定其它端口。")
            # 托盘快捷方式被双击两次时，顺手打开已在运行的看板
            if getattr(args, "tray", False):
                try:
                    import webbrowser
                    webbrowser.open(base)
                except Exception:  # noqa: BLE001
                    pass
            return 0
        if args.port:
            print(f"端口 {port} 被其它程序占用，无法使用。")
            print(f"请换一个端口（如 orcsy web --port {port + 1}），"
                  f"或结束占用该端口的程序。")
            return 1
        # 配置文件里的端口被占且不是本系统：自动挑一个空闲端口
        import random
        for _ in range(20):
            candidate = random.randint(20000, 60000)
            if port_free(host, candidate):
                fallback_notice = (
                    f"提示：配置的端口 {port} 已被占用，本次改用空闲端口 {candidate}；"
                    f"想固定端口可改 config.yaml 的 web.port 或启动时加 --port。"
                )
                print(fallback_notice)
                port = candidate
                break
        else:
            print(f"端口 {port} 被占用，且自动寻找空闲端口失败，请手动指定 --port。")
            return 1

    # CLI --host 覆盖绕过了配置文件加载期的 bind 守卫，必须单独再验一次（M1）
    try:
        validate_web_security(host, config.web.auth_password, context="命令行")
    except ValueError as e:
        print(str(e))
        return 1
    config.web.host, config.web.port = host, port
    # 相对日志路径锚定到配置文件所在目录：工作目录可能在 Program Files（不可写）
    log_file = anchored_log_path(config)
    # 启动即做一次日志归档/清理（此刻文件尚未打开，改名无阻）
    rotate_msg = rotate_and_cleanup(log_file, config.logging.retention_days,
                                config.logging.max_total_mb)
    if rotate_msg:
        print(f"日志维护：{rotate_msg}", file=sys.stderr, flush=True)
    setup_logging(config.logging.level, str(log_file))

    # 启动清理：清理系统临时目录遗留的历史调试浏览器 profile 目录
    try:
        import glob
        import tempfile
        for legacy_profile in glob.glob(str(Path(tempfile.gettempdir()) / "orcsy-browser-profile-*")):
            shutil.rmtree(legacy_profile, ignore_errors=True)
    except Exception:
        pass

    from .runner import configure_from_env
    from .lsp import configure_lsp
    from .secret_store import migrate_config_secrets
    from .config import save_config
    configure_from_env()
    configure_lsp(config.lsp)
    if migrate_config_secrets(config):
        try:
            save_config(config)
        except Exception as e:  # noqa: BLE001 — 迁移写盘失败不阻断启动
            print(f"警告：凭据迁移已写入 SecretStore，但 config.yaml 保存失败：{e}")
    scheduler = Scheduler(config)
    state = AppState(config, scheduler, log_path=str(log_file))
    _load_page()  # 启动即缓存看板页面（冻结环境下 _MEI 文件可能稍后不可读）
    server = make_server(state, host, port)
    # 展示/自动打开用的 URL 必须是可访问地址：0.0.0.0 是监听通配符，
    # 浏览器直接访问会 ERR_ADDRESS_INVALID（绑定地址本身单独打印）
    url = _display_url(host, port)

    log = __import__("logging").getLogger("orcsy.web")
    log.info("看板服务启动：%s（绑定 %s:%s，配置：%s）", url, host, port, config_path)
    # 提示信息同时打到 stderr，避免被 logging 配置吞掉或缓冲
    bind_note = f"（绑定 {host}:{port}）" if host not in ("0.0.0.0", "::") else "（绑定全部网卡）"
    print(f"Orcsy 看板已启动：{url} {bind_note}（Ctrl+C 或右键托盘图标退出）",
          file=sys.stderr, flush=True)
    if fallback_notice:
        print(fallback_notice, file=sys.stderr, flush=True)
    print(f"配置文件：{config_path}", file=sys.stderr, flush=True)
    # 移动端远程访问：绑定全零地址（对外服务）时枚举局域网 IP 并打印手机连接
    # 二维码；绑定回环时提示如何开放局域网访问
    _print_mobile_access_hint(config, host, port)
    if not config.llm.api_key:
        print("提示：config.yaml 中 llm.api_key 尚未配置，Agent 执行任务前请先填写。",
              file=sys.stderr, flush=True)

    # 调度循环：run_once 配置优先，否则按间隔持续跑
    if config.scheduler.run_once or args.no_sched:
        pass  # 只由看板按钮手动触发
    else:
        scheduler.run_forever_background()
    # 定时拉取 Issues：独立线程，与调度周期解耦（间隔可短于调度周期）
    scheduler.run_issues_forever_background()
    # 定时备份：独立线程，30 秒轮询一次到期判断
    scheduler.run_backup_schedule_forever()
    # 外部告警扫描（待审批/熔断/预算）：独立线程，按 alerts.scan_seconds 周期
    scheduler.run_alerts_forever_background()
    # 任务看门狗：状态已被改走/文件已删但执行线程仍在挂起时，主动停止
    scheduler.run_watchdog_forever_background()
    # 汇率后台预取：自动模式下启动后取一次，避免首次模型调用的预算检查阻塞在网络
    from .exchange_rate import start_background_refresh
    start_background_refresh(config)

    if config.web.open_browser and not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    # 退出清理：无论 Ctrl+C、窗口关闭、托盘退出还是异常，都摘图标、停调度、关端口、收子进程
    def _cleanup() -> None:
        scheduler.stop()
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass
        try:
            from .tray import stop_tray

            stop_tray()
        except Exception:
            pass
        from .tools import kill_running_children
        killed = kill_running_children()
        if killed:
            print(f"已终止 {killed} 个执行中的 Agent 子进程", file=sys.stderr, flush=True)

    import atexit
    atexit.register(_cleanup)

    # Windows 控制台事件（Ctrl+C / 关窗口 / 注销）：Ctrl+C 已由 KeyboardInterrupt 覆盖，
    # 这里主要兜住"直接关窗口"——Python 默认对此只给 5 秒且不做清理，导致退出不彻底。
    if sys.platform == "win32":
        import ctypes

        _HANDLER_REF = None  # 防 GC

        def _console_handler(event_type):  # noqa: ANN001
            threading.Thread(target=_cleanup, daemon=True).start()
            return False  # 让默认终止流程继续

        _HANDLER_REF = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)(_console_handler)
        ctypes.windll.kernel32.SetConsoleCtrlHandler(_HANDLER_REF, True)

    # 托盘图标与控制台并存：图标放后台线程常驻，主线程留在 serve_forever 上，
    # 控制台 Ctrl+C 才能以 KeyboardInterrupt 打断。托盘「退出」菜单反向调
    # server.shutdown() 唤醒主线程，两种退出统一走 _cleanup。
    if not args.no_tray:
        def _run_tray() -> None:
            from .tray import run_tray

            try:
                run_tray(state, scheduler, url, server)
            except Exception:  # noqa: BLE001 托盘起不来不应拖垮看板服务
                __import__("logging").getLogger("orcsy.web").exception(
                    "托盘图标启动失败（看板服务不受影响）")

        threading.Thread(target=_run_tray, name="tray", daemon=True).start()

    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        # 退出硬兜底：清理通常 <1s；但运行中的 Agent 任务用的是
        # ThreadPoolExecutor（非守护线程），解释器会一直等它结束，表现为
        # 「托盘图标已退出，-web 进程/页面还在」。5 秒内没退干净就强制结束，
        # 已建立的 keep-alive 连接也已在 server_close 时主动断开。
        def _force_exit() -> None:
            __import__("logging").getLogger("orcsy.web").warning(
                "退出收尾超时（运行中的任务/连接未释放），强制结束进程")
            try:
                __import__("logging").shutdown()
            except Exception:  # noqa: BLE001
                pass
            try:
                sys.stdout.flush()
                sys.stderr.flush()
            except Exception:  # noqa: BLE001
                pass
            os._exit(0)

        exit_timer = threading.Timer(5.0, _force_exit)
        exit_timer.daemon = True
        exit_timer.start()
        _cleanup()
        atexit.unregister(_cleanup)
        print("看板服务已停止", file=sys.stderr, flush=True)
    return 0


def cmd_backup_config(args: argparse.Namespace) -> int:
    """创建配置备份归档（config.yaml + sessions.json；chmod 600），可推送到目标。"""
    from .backup import create_backup, push_backup_archive
    from .config import load_config, resolve_storage_target
    from .storage import LocalProvider, build_provider

    try:
        cfg_path = find_config(args.config)
    except FileNotFoundError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 1
    base = cfg_path.parent
    try:
        cfg = load_config(cfg_path, require_api_key=False)
        target = resolve_storage_target(
            cfg.storage_targets, args.target or cfg.backup.target or "local")
        provider = build_provider(target, base_dir=base)
        local = isinstance(provider, LocalProvider)
        if args.dir:
            dest_dir = Path(args.dir)
            local = True
        elif local:
            dest_dir = provider.root  # type: ignore[attr-defined]
        else:
            dest_dir = base / "backups"
        archive = create_backup(cfg_path, Path(dest_dir), keep_last=cfg.backup.keep_last)
        print(f"备份完成: {archive}")
        if local:
            print(f"本地目标: {args.dir or provider.root}")
        else:
            handle = push_backup_archive(archive, provider, keep_last=cfg.backup.keep_last)
            print(f"已推送到 {provider.kind}: {handle}")
        return 0
    except Exception as e:  # noqa: BLE001 — CLI 报错给人看
        print(f"错误: {e}", file=sys.stderr)
        return 1


def cmd_restore_config(args: argparse.Namespace) -> int:
    """从备份归档恢复 config.yaml（+sessions.json）；现配置留 .pre-restore 兜底。

    --target 指定后，archive 是远端对象键（文件名），先下载再恢复。
    """
    from .backup import download_backup, restore_backup
    from .config import load_config, resolve_storage_target
    from .storage import build_provider

    try:
        cfg_path = find_config(args.config)
    except FileNotFoundError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 1
    try:
        archive_path = Path(args.archive)
        if args.target:
            cfg = load_config(cfg_path, require_api_key=False)
            target = resolve_storage_target(cfg.storage_targets, args.target)
            provider = build_provider(target, base_dir=cfg_path.parent)
            tmp = cfg_path.parent / f".restore-{archive_path.name}"
            download_backup(provider, args.archive, tmp)
            archive_path = tmp
        restored = restore_backup(archive_path, cfg_path)
        print(f"已恢复: {restored}")
        print("当前配置已留兜底副本 config.yaml.pre-restore；看板/服务需重启生效。")
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"错误: {e}", file=sys.stderr)
        return 1


def cmd_archive_project(args: argparse.Namespace) -> int:
    """归档一个项目的任务快照（tasks + done + AGENT.md，可选 runs），可推送到目标。"""
    from .archive import archive_prefix, archive_project, push_archive
    from .config import load_config, resolve_storage_target
    from .storage import build_provider

    try:
        cfg_path = find_config(args.config)
    except FileNotFoundError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 1
    try:
        cfg = load_config(cfg_path, require_api_key=False)
        project = next((p for p in cfg.projects if p.name == args.project), None)
        if project is None:
            print(f"错误: 项目 {args.project!r} 未在 config.yaml projects 中", file=sys.stderr)
            return 1
        target = resolve_storage_target(
            cfg.storage_targets, args.target or cfg.archive.target or "local")
        provider = build_provider(target, base_dir=cfg_path.parent)
        archive = archive_project(
            project, data_dir=cfg_path.parent,
            include_runs=args.include_runs or cfg.archive.include_runs,
            keep_last=cfg.archive.keep_last)
        print(f"归档完成: {archive}")
        if provider.kind != "local":
            handle = push_archive(archive, provider, keep_last=cfg.archive.keep_last,
                                  prefix=archive_prefix(project.name))
            print(f"已推送到 {provider.kind}: {handle}")
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"错误: {e}", file=sys.stderr)
        return 1


def cmd_eval(args: argparse.Namespace) -> int:
    """生成盲测评测报告；可选导出可复现工件包。"""
    import json
    from pathlib import Path as _Path

    from .evaluation import build_report, export_bundle, load_manifest

    try:
        manifest_path = _Path(args.manifest).expanduser().resolve()
        manifest = load_manifest(manifest_path)
        project = _Path(args.project or manifest.project or ".").expanduser().resolve()
        report = build_report(manifest, project=project, manifest_path=manifest_path)
        text = json.dumps(report, ensure_ascii=False, indent=2)
        if args.out:
            out = _Path(args.out).expanduser()
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text + "\n", encoding="utf-8")
            print(f"评测报告已生成：{out}")
        else:
            print(text)
        if args.export:
            config = None
            project_name = args.project_name
            try:
                cfg_path = find_config(args.config or None)
                from .config import load_config
                config = load_config(cfg_path, require_api_key=False)
                if not project_name:
                    for p in config.projects:
                        if p.path.resolve() == project:
                            project_name = p.name
                            break
            except Exception:  # noqa: BLE001 — 无配置时仍导出基础工件
                config = None
            bundle = export_bundle(report, manifest, _Path(args.export),
                                   config=config, project_name=project_name)
            print(f"评测工件包已导出：{bundle}")
        summary = report.get("summary") or {}
        print(f"成功率：{summary.get('success_rate', 0):.1%} "
              f"（{summary.get('success', 0)}/{summary.get('tasks', 0)}）")
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"错误: {e}", file=sys.stderr)
        return 1


def cmd_reset_password(args: argparse.Namespace) -> int:
    """重置看板访问密码为管理员输入的密码（PBKDF2-SHA256 密文写入 config.yaml）。"""
    import getpass

    from .auth import update_config_auth_password
    from .config import load_config, validate_web_security

    try:
        cfg_path = find_config(args.config)
    except FileNotFoundError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 1

    # 1. 判定新密码
    if args.clear:
        new_pwd = ""
    elif args.password is not None:
        new_pwd = str(args.password)
    elif args.flag_password is not None:
        new_pwd = str(args.flag_password)
    else:
        # 未传参数时：交互式隐藏输入
        if sys.stdin.isatty():
            print(f"目标配置文件: {cfg_path.resolve()}")
            try:
                p1 = getpass.getpass("请输入新的看板访问密码: ")
                if not p1:
                    print("提示: 输入为空。如需关闭密码鉴权，请执行 orcsy reset-password --clear；本次未做任何修改。")
                    return 0
                p2 = getpass.getpass("请再次输入以确认新密码: ")
            except (KeyboardInterrupt, EOFError):
                print("\n操作已取消。")
                return 1
            if p1 != p2:
                print("错误: 两次输入的密码不一致，未做修改。", file=sys.stderr)
                return 1
            new_pwd = p1
        else:
            line = sys.stdin.readline().rstrip("\r\n")
            new_pwd = line

    # 2. 安全合规检查：若清空密码，检查当前 host 是否为非回环地址（非回环地址严禁免密）
    try:
        cur_cfg = load_config(cfg_path, require_api_key=False)
        validate_web_security(cur_cfg.web.host, new_pwd, context="重置密码安全检查")
    except ValueError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 1

    # 3. 密文写入 config.yaml
    try:
        update_config_auth_password(cfg_path, new_pwd)
        load_config(cfg_path, require_api_key=False)
    except Exception as e:
        print(f"错误: 写入配置文件失败: {e}", file=sys.stderr)
        return 1

    if new_pwd:
        print(f"[OK] 看板访问密码已成功重置为安全密文并保存至：\n     {cfg_path.resolve()}")
        print("     存储方式: PBKDF2-HMAC-SHA256 (100,000 次加盐哈希，明文不入库)")
        print("     请使用新设置的密码登录看板。")
    else:
        print(f"[OK] 已成功清除看板访问密码（配置文件：{cfg_path.resolve()}）。")
        print("     看板已切换回本机免密访问模式。")
    return 0


def cmd_harness_adapter(args: argparse.Namespace) -> int:
    """内部子命令：把 orcsy 自身当作外部 Harness 的协议桥（安装版预设调用）。"""
    adapter = str(getattr(args, "adapter", "") or "")
    if adapter == "codex":
        from .harness_adapters.codex import main as adapter_main
    else:
        from .harness_adapters.claude_code import main as adapter_main
    return adapter_main(list(getattr(args, "adapter_args", []) or []))


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    # 托盘 exe 允许省略子命令：`orcsy-tray.exe --tray --config ...`
    # 等价于 `web --tray ...`（自启动注册表与快捷方式都这样写；--tray 现为兼容参数）
    if argv and "--tray" in argv and argv[0] not in (
            "init", "validate", "run", "web", "harness-adapter"):
        argv = ["web", *argv]
    parser = argparse.ArgumentParser(
        prog="orcsy",
        description="Orcsy — Agent 任务编排系统：定时扫描各项目任务列表（手写 Markdown 或远程 Issues 导入），由大模型 Agent 按优先级完成功能开发与 bug 修复。",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")

    p_init = sub.add_parser("init", help="初始化运行目录：生成 config.yaml 与项目模板")
    p_init.add_argument("--dir", default=None,
                        help="目标目录（默认 %APPDATA%\\Orcsy 数据目录）")
    p_init.add_argument("--no-config", action="store_true",
                        help="只生成任务/指引模板，不生成 config.yaml"
                             "（配置由应用首次启动自动创建；安装器「初始化示例任务」用）")
    p_init.set_defaults(func=cmd_init)

    p_val = sub.add_parser("validate", help="校验配置与各项目任务清单")
    p_val.add_argument("--config", default=None, help="配置文件路径（默认自动发现）")
    p_val.set_defaults(func=cmd_validate)

    p_run = sub.add_parser("run", help="启动调度：默认持续运行，--once 只执行一轮")
    p_run.add_argument("--config", default=None, help="配置文件路径（默认自动发现）")
    p_run.add_argument("--once", action="store_true", help="只执行一轮扫描后退出")
    p_run.set_defaults(func=cmd_run)

    p_web = sub.add_parser("web", help="启动 Web 可视化看板（含调度，默认自动打开浏览器）")
    p_web.add_argument("--config", default=None,
                       help="配置文件路径（默认自动发现：开发模式含 CWD，安装版为 %APPDATA%\\Orcsy）")
    p_web.add_argument("--port", type=int, default=None,
                       help="看板端口（覆盖 config.yaml 的 web.port；被占时自动换空闲端口）")
    p_web.add_argument("--host", default=None,
                       help="监听地址（覆盖 config.yaml 的 web.host，默认 127.0.0.1）")
    p_web.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    p_web.add_argument("--no-sched", action="store_true", help="不启动定时调度（仅手动触发）")
    p_web.add_argument("--tray", action="store_true",
                       help="兼容参数：托盘图标已默认随看板启动（开机自启动仍带此参数）")
    p_web.add_argument("--no-tray", action="store_true",
                       help="不启动托盘图标（纯控制台运行）")
    p_web.add_argument("--tray-autostart-on", action="store_true",
                       help=argparse.SUPPRESS)  # 安装器专用：写自启注册表后退出
    p_web.set_defaults(func=cmd_web)

    p_bk = sub.add_parser("backup-config",
                          help="创建配置备份归档并（可选）推送到存储目标")
    p_bk.add_argument("--config", help="配置文件路径（默认自动发现）")
    p_bk.add_argument("--dir", help="本地输出目录（强制本地，覆盖 backup.target）")
    p_bk.add_argument("--target", help="存储目标名（默认 config.yaml backup.target；local 为内置本地）")
    p_bk.set_defaults(func=cmd_backup_config)
    p_rs = sub.add_parser("restore-config",
                          help="从备份归档恢复配置（--target 时从远端下载，否则为本地路径）")
    p_rs.add_argument("archive", help="本地归档路径，或 --target 下的远端归档文件名")
    p_rs.add_argument("--config", help="配置文件路径（默认自动发现）")
    p_rs.add_argument("--target", help="存储目标名（指定后 archive 视为远端对象键）")
    p_rs.set_defaults(func=cmd_restore_config)
    p_ar = sub.add_parser("archive-project",
                          help="归档一个项目的任务快照（tasks + done + AGENT.md，可选 runs）")
    p_ar.add_argument("project", help="项目名（config.yaml projects 中）")
    p_ar.add_argument("--config", help="配置文件路径（默认自动发现）")
    p_ar.add_argument("--target", help="存储目标名（默认 config.yaml archive.target）")
    p_ar.add_argument("--include-runs", action="store_true",
                      help="附带 runs/<项目> 运行台账")
    p_ar.set_defaults(func=cmd_archive_project)
    p_runner = sub.add_parser(
        "runner", help="命令执行 Runner 服务（Docker 独立容器，不读取 /data）")
    p_runner.add_argument(
        "--socket", default=os.environ.get("ORCSY_RUNNER_SOCKET",
                                           "/run/orcsy/runner.sock"),
        help="Unix socket 路径（默认 /run/orcsy/runner.sock）")
    p_runner.add_argument(
        "--tcp", default="",
        help="测试/源码模式：监听 HOST:PORT（仅建议绑定 127.0.0.1）")
    p_runner.add_argument(
        "--root", default=os.environ.get("ORCSY_RUNNER_ROOT", "/projects"),
        help="允许执行命令的根目录（cwd 必须位于其中，默认 /projects）")
    p_runner.set_defaults(func=cmd_runner)

    p_eval = sub.add_parser("eval", help="盲测评测报告（ECO-01）与工件导出（ECO-02）")
    p_eval.add_argument("--manifest", required=True, help="评测清单 eval.yaml")
    p_eval.add_argument("--project", default="", help="被测项目路径（缺省用清单 project）")
    p_eval.add_argument("--out", default="", help="报告输出路径（缺省打印到 stdout）")
    p_eval.add_argument("--export", default="", help="工件包输出目录（可选）")
    p_eval.add_argument("--project-name", default="",
                        help="config.yaml 中的项目名（导出运行轨迹时用）")
    p_eval.add_argument("--config", default="", help="配置文件路径（导出策略快照用）")
    p_eval.set_defaults(func=cmd_eval)
    p_pwd = sub.add_parser("reset-password", aliases=["passwd"],
                           help="重置看板访问密码为管理员输入的密码（密文存储至 config.yaml）")
    p_pwd.add_argument("password", nargs="?", default=None,
                       help="新密码（未提供时进入交互式隐藏输入）")
    p_pwd.add_argument("--password", dest="flag_password", default=None,
                       help="新密码（命令行参数形式，与直接传参等价）")
    p_pwd.add_argument("--clear", action="store_true",
                       help="清除访问密码（关闭登录鉴权，切回本地免密模式）")
    p_pwd.add_argument("--config", default=None, help="配置文件路径（默认自动发现）")
    p_pwd.set_defaults(func=cmd_reset_password)

    p_hadapter = sub.add_parser(
        "harness-adapter",
        help="内部：外部 Harness 协议桥（安装版预设用，勿手动调用）")
    p_hadapter.add_argument("adapter", choices=["claude-code", "codex"])
    p_hadapter.add_argument("adapter_args", nargs=argparse.REMAINDER,
                            help="透传给协议桥的参数")
    p_hadapter.set_defaults(func=cmd_harness_adapter)

    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
