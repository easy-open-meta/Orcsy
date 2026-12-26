"""核心运行配置数据类（模型/调度/日志/更新/审查/存储/子代理等）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from orcsy.config.schema.common import _LLM_FIELDS


@dataclass
class AgentProfileConfig:
    """全局可复用的 Agent 角色预设模板（进驻任意项目小组引用）。"""

    id: str
    name: str
    role: str = "custom"
    description: str = ""
    llm: dict[str, Any] | None = None
    tools: dict[str, bool] | None = None
    max_turns: int | None = None
    produces_code: bool | None = None
    allow_test_scripts: bool = False
    extra_prompt: str = ""


@dataclass
class TeamMemberConfig:
    """项目小组内的一个角色成员配置（可引用全局预设并做项目级局部覆盖）。"""

    id: str                            # 路由标识 / 任务 assignee 值（如 pm / backend / frontend / qa）
    profile: str = ""                  # 绑定的全局 agent_profiles key
    enabled: bool = True
    name: str = ""
    role: str = ""                     # 为空时从 profile 继承，或 id 本身属内置角色则推断
    description: str = ""
    llm: dict[str, Any] | None = None
    tools: dict[str, bool] | None = None
    max_turns: int | None = None
    produces_code: bool | None = None
    allow_test_scripts: bool | None = None
    extra_prompt: str = ""
    # 成员级执行器覆盖：空 = 继承项目；external 时必须引用顶层 harnesses 条目
    runner: str = ""
    harness: str = ""


@dataclass
class ProjectTeamConfig:
    """项目的多模型 Agent 小组编排配置。"""

    enabled: bool = False
    execution_mode: str = "parallel_worktree"  # parallel_worktree | sequential
    max_qa_rounds: int = 3                     # QA 发现 Bug 后的最大回归轮次（-1 = 不设上限）
    max_split_depth: int = 1                   # PM 最大拆分深度
    chain_within_cycle: bool = True            # 同调度周期内依赖解锁后立即链式推进
    max_chain_steps_per_cycle: int = 10        # 单周期链式推进步数上限
    fallback_role: str = ""                    # 无 PM 时未指派任务的兜底认领角色
    members: list[TeamMemberConfig] = field(default_factory=list)


@dataclass
class LLMConfig:
    """大模型接入配置，OpenAI 兼容协议（provider=anthropic 时走 Anthropic 协议）。"""

    provider: Literal["openai", "anthropic"] = "openai"
    api_key: str = ""
    # OS SecretStore 引用；存在时 config.yaml 只写 ref，不写 api_key
    api_key_ref: str = ""
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    temperature: float = 0.2
    max_tokens: int = 8192
    # 模型上下文窗口（tokens）：看板选择模型时可自动填充；接近上限时
    # Agent 循环会裁剪早期工具结果，避免长任务撞 400
    max_context_tokens: int = 131072
    # 请求侧开启模型思考（Anthropic extended thinking / OpenAI 兼容服务的
    # enable_thinking 参数）；默认关闭——多数服务默认返回思考内容，无需开启
    enable_thinking: bool = False
    # 模型推理档位：留空 = 不传（厂商默认）；low/medium/high。openai 推理
    # 模型映射为 reasoning_effort；anthropic 映射为 thinking 预算比例（需开启思考）
    reasoning_effort: str = ""
    # 单次模型请求超时（秒）。-1（或任何 ≤0，解析时归一为 -1）= 不超时：
    # 无限等待响应，挂起时靠看板「强制停止」打断（HTTP 请求在子线程执行、
    # 主线程轮询停止信号，见 llm.py）。思考型模型/长任务建议 600~900 或 -1
    timeout_seconds: int = 300
    # 厂商故障（429/5xx/超时/网络）原地重试次数（不含首次尝试；0 = 不重试）。
    # 任务保持在执行中等待重试，不会因厂商瞬时故障被标 blocked 等人工重新入队。
    retry_count: int = 5
    # 每次重试前至少等待的冷却秒数（0 = 使用内置指数退避 2/4/8/15/30 秒）。
    # 厂商给了 Retry-After / 配额重置窗口时取两者较大值。
    retry_cooldown_seconds: int = 0
    # 扩展请求体（OpenAI 兼容协议）：逐键合并进 chat/completions 请求，
    # 同名键覆盖本模块生成的字段。用于中转/自建服务的兼容开关，例如
    # {"tool_choice": "required", "enable_thinking": false}——部分 vLLM 系
    # 中转在 auto 工具选择下不返回结构化 tool_calls，必须显式 required
    extra_body: dict[str, Any] = field(default_factory=dict)
    # 工具调用协议：native = 原生 function calling（默认）；text = 文本协议
    # 兜底——请求不带 tools，工具清单注入 system 指令，模型在正文输出
    # <<TOOL_CALLS>> 标记块由客户端解析。用于服务端工具解析器与推理输出
    # 互斥的中转（think 混入正文触发解析 400，任何参数组合都跑不完任务）
    tool_protocol: Literal["native", "text"] = "native"


@dataclass
class SchedulerConfig:
    interval_seconds: int = 300
    max_parallel_agents: int = 1
    run_once: bool = False


@dataclass
class LoggingConfig:
    level: str = "INFO"
    file: str = "logs/orcsy.log"
    # 日志归档与清理的保留天数：活动日志写满 N 天归档进 logs/archive/，
    # 归档及大小滚动的旧日志超过 N 天删除；0 表示关闭自动归档与清理
    retention_days: int = 7
    # 日志体系总占用上限（MB）：活动日志 + 滚动备份 + 归档合计超过即从最旧
    # 的备份/归档删起（活动日志不可删，另有 5MB 滚动兜底）；0 表示不限制。
    # 与 retention_days 相互独立，任一命中即清
    max_total_mb: int = 200


@dataclass
class RunLogConfig:
    """运行台账（V1-R1）：每轮任务的结构化留痕与回放。

    默认开启：留痕是「敢关页面睡觉」的前提，且写入失败全程旁路，不影响任务。
    """

    enabled: bool = True
    # 自定义目录；空 = 与 config.yaml / logs 同级（<配置目录>/runs）。
    # 默认不写受管仓库，避免污染用户生产仓库与 .gitignore
    dir: str = ""
    # 配置文件里是否显式出现过 dir 键（仅内存标记，不落盘）：
    # 用于区分「用户主动留空回默认」与「旧版本把整个 runlog 节写丢」
    dir_explicit: bool = False
    # 保留天数与总占用：任一命中即从最旧的 run 删起；0 表示不清理
    retention_days: int = 30
    max_total_mb: int = 500


@dataclass
class BudgetConfig:
    """预算硬闸：token 与成本上限；0/空 = 不限制。

    默认关闭，避免升级后突然拦任务。成本只在 prices 里配置了对应模型时计算。
    """

    enabled: bool = False
    # 单任务上限：prompt + completion 总 tokens
    max_tokens_per_task: int = 0
    # 单项目当日上限（本地日期自然日）
    max_tokens_per_project_per_day: int = 0
    # 单任务成本上限（人民币）；需在 prices 中配置该模型单价
    max_cost_per_task_cny: float = 0.0
    # 单价表：模型名 → 每百万 tokens 的单价 + 可选币种 currency（cny | usd，缺省 cny）
    #   {"deepseek-chat": {"prompt": 1.0, "completion": 2.0, "cache": 0.2}}
    #   {"gpt-5": {"prompt": 1.25, "completion": 10.0, "currency": "usd"}}
    # cache 缺省 = 按 prompt 单价计（旧配置兼容）；标 usd 的单价按 usd_to_cny
    # 折算成人民币后计入成本上限，同时另记原生美元小计（cost_usd）供对账
    prices: dict[str, dict[str, Any]] = field(default_factory=dict)
    # 美元 → 人民币汇率（usd 单价折算用）；成本上限与用量台账统一以人民币计
    usd_to_cny: float = 7.2
    # 汇率来源：auto（缺省，自动获取：中国货币网中间价，备用 jsDelivr）/ manual
    # （只用手动填的 usd_to_cny）。auto 获取失败时回退到手动值
    usd_to_cny_source: str = "auto"


@dataclass
class ResilienceConfig:
    """熔断停机（V1-R4）：连续失败/窗口失败率触发项目级暂停。

    auto_resume=false（默认）时必须人工在看板恢复，避免自动重启掩盖系统性故障。
    """

    enabled: bool = True
    max_consecutive_failures: int = 3   # 0 = 不按连续失败触发
    window_minutes: int = 120           # 失败率统计窗口
    max_failure_rate: float = 0.6       # 0 = 不按失败率触发
    min_samples: int = 5                # 窗口内最少样本数
    auto_resume: bool = False


@dataclass
class EgressConfig:
    """统一出口白名单（V1-R6）：应用自身 HTTP 只允许落到白名单主机。

    模型/Issue/镜像/更新源主机从各自配置自动推导，无需重复填写；
    extra_hosts 用于追加（网页抓取、企业内网代理等）。子进程出网不在本闸范围。
    """

    mode: str = "allowlist"             # allowlist | off（off 仅用于排障）
    extra_hosts: list[str] = field(default_factory=list)
    audit: bool = True                  # 拒绝时写 logs/audit.jsonl（egress.deny）


@dataclass
class WebConfig:
    """Web 可视化看板配置。"""

    host: str = "127.0.0.1"
    port: int = 5116
    open_browser: bool = True     # 启动时自动打开浏览器
    # 看板登录密码：非空时所有页面/API 需先登录（外网部署务必设置）；
    # 留空 = 关闭鉴权，本机使用零打扰
    auth_password: str = ""
    # 静态 API 密钥列表（供第三方系统、CI/CD 流水线与自动化脚本直接通过 HTTP 调用）
    api_keys: list[str] = field(default_factory=list)
    # 跨域资源共享允许来源（CORS Allowed Origins），默认放行所有来源 ["*"]
    cors_origins: list[str] = field(default_factory=lambda: ["*"])
    # 受信任的反向代理 IP 列表（单 IP 或 CIDR 网段，如 127.0.0.1 / 172.17.0.0/16）。
    # 仅当直连对端属于此名单时才采信 X-Forwarded-For / X-Real-IP 解析真实客户端
    # IP（登录限速按真实 IP 计数）。默认信任本机回环——Nginx/Caddy/FRP 同机反代
    # 是移动端远程访问的最常见部署；不信任任何代理时改回空列表即可。
    trusted_proxies: list[str] = field(default_factory=lambda: ["127.0.0.1", "::1"])
    # 可选：对外暴露的公网访问地址（如 https://orcsy.example.com），用于
    # 「手机连接」二维码与连接向导展示；留空 = 只展示局域网/本机地址
    public_url: str = ""


# 官方更新源：配置未写 update.repo 时作为默认值（零配置即可检查更新）
DEFAULT_UPDATE_REPO = "https://gitee.com/java-and-net/Orcsy"


@dataclass
class UpdateConfig:
    """程序自更新配置：从 Gitee / GitHub Release 检查并下载新版本安装包。"""

    # 默认官方 Gitee 源：装好即可用「检查更新」，免用户手动填写
    repo: str = DEFAULT_UPDATE_REPO
    token: str = ""               # 私有仓库的私人令牌；公开仓库可留空
    auto_check: bool = True       # 启动后自动检查一次更新
    # 更新通道（latest/stable）：latest 取版本号最高的 Release；stable 取说明中
    # 标注「发布通道：stable」的最新 Release。默认 latest，兼容旧配置。
    channel: str = "latest"


@dataclass
class NotifyConfig:
    """任务结束提醒配置：完成/受阻时提示音 + 系统通知（cancelled 不提醒）。"""

    sound: bool = True            # 提示音（程序内置：完成「叮咚」/ 受阻警示音；音频缺失回退系统音）
    system: bool = True           # 系统通知（托盘气泡；--no-tray 启动时无渠道自动跳过）


@dataclass
class MirrorsConfig:
    """镜像源管理：用户在内置源之外追加的自定义源 + 禁用源清单。

    custom：{类别: [URL]}，类别见 orcsy/mirrors.py 的 CATEGORY_KEYS（go_dist /
    goproxy / npm / pip / node_dist / jdk / python_dist）；disabled：被关掉的源
    URL（内置或自定义皆可）。测速结果不落这里——存边车 mirror_speeds.json
    （高频变动、看板与 Agent 共享，不污染用户手编的 config.yaml）。
    """

    custom: dict[str, list[str]] = field(default_factory=dict)
    disabled: list[str] = field(default_factory=list)


# ReviewConfig.llm 与项目 review_llm 的可覆盖字段（同任务模型 _LLM_FIELDS 白名单）
_REVIEW_LLM_FIELDS = _LLM_FIELDS


@dataclass
class ReviewConfig:
    """任务审查（Review Agent）全局配置：合并前审查门，详见 docs/design-review-agent.md。

    llm 默认 None = 未配置审查模型 = 审查未启用（默认态）：所有项目照常执行与
    归档，与旧版行为一致。用户显式配置审查模型后，审查门即对全部项目默认生效
    （项目级 review_enabled 可关）；审查模型必须与各项目的生效任务模型不同
    （同名模型即冲突，加载期报错 + 运行时守卫双重拦截，不让模型自审自批）。
    """

    enabled: bool = True           # 全局总开关（false = 全局暂停，保留模型配置）
    llm: LLMConfig | None = None   # 审查模型；None = 审查未启用（默认态）
    max_turns: int = 10            # 审查工具循环轮数上限（含跑测试的轮次）
    # 返工次数全局默认：累计审查不通过达到上限即转 blocked 等人工
    # （项目级 review_max_rounds 可覆盖，resolve_review_rounds 解析）
    max_review_rounds: int = 2
    # 审查 agent 可用 run_command 跑测试/构建验证（受项目命令白名单与访问
    # 权限审批门约束）；false = 纯只读审查
    allow_test_commands: bool = True
    # 返工任务（review_round>0）通过审查后 merge --squash 收敛 WIP 提交为
    # 单提交；false = 一律 --no-ff
    squash_merge: bool = True
    # 独立安全审查轮（确定性）：AI 审查前先跑密钥扫描 + 可选依赖 CVE。
    # 默认开启；不额外调用模型，不通过时阻断并保留成果供返工。
    security_enabled: bool = True
    # 安全审查阻断阈值：major（默认）= 密钥泄露 + 依赖 CVE 都阻断；
    # blocker = 仅高置信密钥泄露阻断，CVE 只记证据不阻断（项目级 quality_gate
    # 的 fail_on 不再影响安全门，避免关质量门时静默放宽安全策略）。
    security_fail_on: str = "major"
    # 任务正文/返工输入保留的结构化问题条数上限（按严重度优先：blocker →
    # major → minor，同级保持原顺序）；完整清单仍在运行台账工件中，避免多轮
    # 返工把任务正文和上下文撑爆。
    max_issues: int = 100
    # 审查证据契约：blocker/major 必须附验收标准与证据（或复现命令），缺失
    # 自动降级为提示，防止无依据的“挑刺”阻断合入。
    require_evidence: bool = True
    # 返工轮完成前必须运行相关测试/构建并留下成功证据；review_no_tests 可豁免。
    require_rework_verification: bool = True
    # 审查问题提供 repro_command 时，由系统复跑核验“测试确实失败”；退出码 0
    # 视为未复现并降级。只允许白名单内 test/build/lint/typecheck 类命令。
    verify_repro: bool = True


LOCAL_DEBUG_BROWSERS = ("auto", "chrome", "edge")


@dataclass
class LocalDebugConfig:
    """本地调试工具配置（驱动 Chrome/Edge 与开发服务）。"""

    browser: str = "auto"                   # auto | chrome | edge
    browser_executable: str = ""           # 手动指定可执行文件绝对路径
    headless: bool = True                  # 是否以无头模式运行
    allowed_hosts: list[str] = field(default_factory=lambda: ["localhost", "127.0.0.1", "::1"])
    navigation_timeout_seconds: int = 30   # 页面导航及等待超时（秒，5~300）
    service_ready_timeout_seconds: int = 60  # 开发服务就绪探针超时（秒，5~600）
    max_services: int = 3                  # 单任务最大后台服务数（1~10）
    artifacts_retention_days: int = 7      # 截图工件保留天数（0=不清理）


@dataclass
class GitConfig:
    """Git 自动化工作流配置：任务完成后的提交与合并策略。"""

    # 任务完成后是否自动提交代码并合并回主分支（默认 False 关闭：改动直接保留在工作区供人工检查）
    commit_and_merge: bool = False
    # Agent 自动提交的作者身份（空 = 跟随环境/仓库现有 git config）；
    # 企业审计场景用它区分「Agent 提交」与「人工提交」
    author_name: str = ""
    author_email: str = ""


@dataclass
class StorageTargetConfig:
    """一个存储目标（备份/归档共用）：local / webdav / s3 三选一，按 type 取用字段。"""

    type: str = "local"            # local | webdav | s3
    dir: str = ""                  # local：备份目录（相对配置目录或绝对路径；空 = backups）
    url: str = ""                  # webdav：目录 URL
    username: str = ""             # webdav：Basic Auth 用户名
    password: str = ""      # webdav：Basic Auth 密码
    endpoint: str = ""             # s3：endpoint（MinIO 等 path-style；空 = AWS）
    bucket: str = ""               # s3：桶名
    region: str = ""               # s3：region（空默认 us-east-1）
    access_key: str = ""           # s3：Access Key
    secret_key: str = ""           # s3：Secret Key
    session_token: str = ""        # s3：可选会话令牌


@dataclass
class BackupConfig:
    """配置自动备份（1.0 稳定化 S2）：升级前自动备份 + 推送到指定存储目标。"""

    enabled: bool = False
    target: str = "local"          # storage_targets 中的目标名；local 为内置默认
    keep_last: int = 10
    # 定时自动备份
    schedule_enabled: bool = False
    schedule_interval: int = 1     # 间隔数值
    schedule_unit: str = "days"    # hours | days | weeks | months


@dataclass
class ArchiveConfig:
    """项目任务归档（评估⑤）：点时间快照推送到指定存储目标。"""

    enabled: bool = False
    target: str = "local"
    include_runs: bool = False     # 是否附带 runs/<项目> 运行台账（审计留痕）
    keep_last: int = 10


@dataclass
class SubagentConfig:
    """子代理并发预算：按厂商配额自适应地限制「在途大模型请求数」。

    与 delegate_explore 的单次 4 个熔断值是两回事——那个管「一次能派几个」，
    这个管「真正打给厂商的并发请求有几个」。厂商从不公开自己的并发上限，
    所以 adaptive 打开时用 AIMD 逼近：撞 429 就对半砍，成功了慢慢爬回来。
    """

    max_parallel: int = 4   # 同一配额池（base_url+api_key+model）的在途请求上限
    adaptive: bool = True   # 按 429 / Retry-After 自动降并发，成功后逐步爬回
