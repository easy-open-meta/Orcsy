# Orcsy

English | [简体中文](README.zh-CN.md)

![Orcsy demo — agents work the task list, you review the diff and approve the commit](promo/orcsy-demo.gif)

**Your AI dev team clears the backlog. You approve every commit.**

Orcsy is a self-hosted agent orchestration system. It turns Markdown tasks — or open Issues from GitHub / Gitee / GitLab / Gitea — into code in isolated git worktrees, runs an independent review and real tests, then waits for you to approve the final commit.

![version](https://img.shields.io/badge/version-0.44.1-blue) ![python](https://img.shields.io/badge/python-3.11%2B-green) ![platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20Docker-lightgrey) ![license](https://img.shields.io/badge/license-Apache--2.0-orange)

[Download](https://github.com/easy-open-meta/Orcsy/releases/latest) · [User Guide](docs/user-guide.md) · [Docker Compose](docker-compose.yml)

## Why Orcsy?

- **Human-gated by design.** An independent review model and deterministic checks gate every change, and the final commit/push waits for you. Risk approval, cost hard-stops, circuit breakers and an append-only audit log keep unattended runs accountable.
- **A crew, not a chat.** A PM decomposes the requirement; backend and frontend agents implement in per-task worktrees with upstream API contracts injected; QA drives a real browser, files defects and auto-regresses. One requirement closes in a single cycle.
- **Runs unattended, where you work.** Windows installer, Linux packages or Docker; any OpenAI-compatible or Anthropic API; tasks from Markdown or remote Issues; a dashboard that also works on your phone.

## How it works

1. **Write or import tasks.** One Markdown file per task in the managed project's `tasks/`, or bind a repository and pull open Issues.
2. **Agents execute.** The scheduler prioritizes P0 → P4 and runs each task in its own git worktree — with tests, an independent review gate and deterministic quality checks.
3. **You approve.** Inspect the grouped diff and the AI-written commit message, then confirm the commit (and optionally the push).

## How Orcsy compares

| | **Orcsy** | Coding agent (Aider / Cline / OpenHands) | Agent framework (CrewAI / AutoGen / LangGraph) |
|---|---|---|---|
| Form factor | Self-hosted scheduler + web dashboard | Editor / terminal session | Library you build on |
| Task source | Markdown + GitHub / Gitee / GitLab / Gitea Issues | Current chat / editor context | Defined in code |
| Isolation | One git worktree per task | Shared workspace | Not built in |
| Pre-merge review | Independent review model + deterministic gates | You review each change | You implement it |
| Final commit | **Human-approved commit page** | You commit | You commit |
| Multi-role crew | Built-in PM / System Architect / Backend / Frontend / QA | Single agent | You compose it |
| Best for | Clearing a backlog unattended | Pair-programming in the editor | Building agent products |

<sub>Comparison reflects default out-of-the-box behavior; every tool can be extended.</sub>

## 🚀 Quick Start

### Try the demo in 5 minutes (source checkout)

```bash
uv run python tools/seed_demo.py
# edit demo-run/config.yaml: set llm.api_key, base_url and model
uv run orcsy validate --config demo-run/config.yaml
uv run orcsy web --config demo-run/config.yaml
```

This creates `demo-run/project` — a tiny calculator repo with two open tasks — plus a config that already registers it. Open the dashboard, click "Scan now", and when the tasks finish, review the diff and approve the commit.

### Option 1: Windows installer (recommended)

1. Run `orcsy-setup-<version>-windows-amd64.exe` (or the native `-windows-arm64.exe` on ARM64) and follow the wizard;
2. Optionally check "Initialize sample tasks" to place sample templates in the data directory; **no manual config.yaml setup needed** — it is auto-generated on first launch at `%APPDATA%\Orcsy` (Roaming; local files, unaffected by OneDrive);
3. Open the dashboard, fill in `llm.api_key`, `base_url` and `model` on the "Projects & Settings" page and create a project (or edit `%APPDATA%\Orcsy\config.yaml` directly; `projects[].path` must be **absolute**);
4. Launch "Task Orchestration System" from the Start menu / desktop → the dashboard opens in your browser;
5. Create tasks on the dashboard, drop task files into the project's `tasks/` directory, or pull remote Issues from the project card, then click "Scan now" or wait for the scheduler.

The installer ships with an uninstaller; during uninstall you may choose whether to delete user data (`%APPDATA%\Orcsy`).

### Option 2: Run from source

```bash
# 1. Install (uv required; Python 3.11+ is prepared automatically on first run)
git clone <repo-url> orcsy && cd orcsy
uv sync

# 2. Initialize the run directory (generates config.yaml and templates)
uv run orcsy init --dir run

# 3. Edit run/config.yaml: fill api_key, base_url, model, point projects at your repos,
#    and place AGENT.md plus tasks/*.md in each managed project (copy from templates)

# 4. Validate config and task lists
uv run orcsy validate --config run/config.yaml

# 5. Start the web dashboard (scheduler included, browser opens automatically)
uv run orcsy web --config run/config.yaml

# Or run pure-CLI scheduling continuously (no dashboard)
uv run orcsy run --config run/config.yaml

# Single trial round (no continuous scheduling)
uv run orcsy run --config run/config.yaml --once
```

You can also trigger single rounds from an external scheduler (Windows Task Scheduler / cron): set `scheduler.run_once: true` or pass `--once`.

### Option 3: Docker (server / Linux / NAS)

```bash
# 1. Build and start (data lands in ./orcsy-data, managed repos go in ./projects)
docker compose up -d --build

# 2. Open http://localhost:5116, fill llm.api_key on the "Projects & Settings" page,
#    and point project paths at the in-container mount /projects/<project name>
```

See the "Docker Deployment" section below.

### Option 4: Native Linux deployment (systemd service)

```bash
# 1. Upload/clone the source to the server, then from the repo root run:
sudo bash deploy/linux/install.sh

# 2. Open http://<server IP>:5116, fill llm.api_key and create projects
```

See the "Native Linux Deployment" section below.

## ✨ Features

- **Multi-model Agent team** — PM / System Architect / Backend / Frontend / QA crews: for a brand-new project with no source code, the PM first assigns an architecture + runnable scaffold subtask to the System Architect (ARCHITECTURE.md, AGENT.md run/test commands, backend/frontend skeleton, one end-to-end example with tests), then downstream tasks depend on it; the PM also decomposes DAG subtasks read-only or dispatches directly, developers code in task-isolated worktrees with upstream API contracts injected, and QA drives local servers and browsers for E2E testing, files defects and auto-regresses — one requirement closes in a single cycle.
- **Trusted unattended pipeline** — independent review model as a pre-merge gate (failures return for rework), idempotent dispatch with TTL leases and stale-lease checks, crash resume without duplicate commits, a human-gated commit/push page, high-risk pre-merge approval (single operator or a quorum via GitLab / GitHub / Feishu / DingTalk, with visual provider setup and per-vendor permission hints), token/cost hard gates, circuit breaker, and an append-only write audit log; pre-merge CI steps and deterministic quality gates (hallucinated dependencies, unhandled async, plaintext secret leaks) block bad changes before the AI review, review findings are verified against real files/lines, every run leaves completion evidence, and a task-level transaction rolls back worktree files plus cleans up task-spawned processes/ports on cancel/error, with one-click manual rollback from the dashboard.
- **🧭 Adaptive execution** — plan snapshots and dynamic replanning pause downstream tasks instead of cascading failures when assumptions break, the same task type fails twice, or runtime blows past the estimate; external coding CLIs plug in through a harness registry with a JSONL completion contract, with named Claude Code / Codex adapters validated on Windows and Linux.
- **🧠 Project memory & context** — `ARCHITECTURE.md` architecture blackboard plus `PROJECT_NOTES.md` lessons (injected into every task; archives to `LONG_TERM_MEMORY.md` when full), a requirement-batch clipboard for temporary ports/credentials, summary-based context trimming that keeps early facts alive, read-only `delegate_explore` sub-agents, code graph indexing (`code_map`) and prompt-cache-aware accounting for large repositories and repeated runs.
- **Any LLM, tasks from Markdown or Issues** — OpenAI-compatible and Anthropic protocols with native function calling (DeepSeek / GLM / Kimi / Qwen / Ollama / vLLM…); one `.md` per task, one `AGENT.md` per project, optional per-project model binding; or bind a remote repository to import open Issues one-way (label-based priority, scheduled pulls, archive dedupe).
- **🛠️ Sandboxed tools & approvals** — file tools confined to the project, 90+ whitelisted commands across 9 ecosystems, three permission modes with a dashboard approval queue, silent toolchain installation (China mirrors included), operation-level risk classes (read/test/local_write/commit/merge/deploy → allow/ask/deny, deny wins), and an env-scrubbed `run_command` layer with an optional bwrap/firejail prefix; cross-platform command guidance injects the actual OS / shell / path separator, enforces argv-only semantics, rejects shell operators, and points failures to `where`/`which` instead of blind shell switching.
- **🌐 Local debugging & browser automation** — built-in CDP client for Chrome / Edge (element snapshots, ref-based click/type, screenshots, console/network), plus `dev_server_*` and `http_request`; opt-in.
- **🛡️ Security by default** — secrets are masked locally before model calls and restored when written back; unified egress allowlist for all app-initiated HTTP; dashboard login (PBKDF2) mandatory on any non-loopback bind; external tool output (web_fetch / http_request / browser / dev-server logs / session clipboard) is labeled untrusted, hidden HTML is stripped, high-confidence injection patterns are audited, and high-impact follow-up actions are blocked.
- **📱 Dashboard & mobile** — overview, task CRUD and drag-sort, human-gated commit page with diffs, run logs with collapsible model thinking, usage heatmap, tray / autostart / self-update / alerts; scan-to-connect mobile layout with PWA install.
- **🧪 Blind evaluation & closed-loop metrics** — `eval.yaml` defines blind/heldout tasks and acceptance argv; preview and run in the background, then download a JSON report or an artifact bundle (manifest/policy/prompts/traces/checksums). The Usage page tracks throughput, cancel/rework rates, P95, unit cost, cache hit rate and 7–90 day daily trends, and warns when more throughput is not effective scaling.
- **🧩 Repo compatibility** — gitlink / nested repositories automatically fall back to serial main-workspace mode; the commit page groups changes by repo and commits nested repos before parent pointers.
- **Skill library & Issues** — import user-level skills from ZCode / Claude Code / Codex (index-only injection, full text on demand); bind GitHub / Gitee / GitLab / Gitea and import open Issues one-way.
- **Zero-friction onboarding** — adding a project only creates `tasks/` and `AGENT.md`; tech stack is detected to pre-fill run and test commands.

## 🐳 Docker Deployment

The image is based on Python 3.12 slim, built in multi-stage uv steps and reproducible from `uv.lock`; it ships `git` and tini (PID 1 signal forwarding), and the app process runs as a non-root user (`orcsy`) with bind-mount permissions fixed automatically by the entrypoint. Tray and browser-opening are disabled in containers (`--no-tray --no-browser`); core capabilities (dashboard + scheduler + Agent execution) are identical to the desktop edition.

**Command Runner (default Docker Compose).** `docker compose up -d` starts two containers from the same image: `orcsy` (dashboard, scheduler, LLM calls, `/data`) and `orcsy-runner` (executes `run_command`). The Runner mounts only `./projects`, **not `/data`**, so Agent commands cannot read `config.yaml` or API keys. Users still deploy once; there is no second manual deployment. If the Runner is unavailable, `run_command` fails closed instead of silently falling back to local execution. `run_command` and the optional LSP semantic layer (`multilspy`, default off) both run in the Runner; `dev_server_start` (default off) and external harnesses still run in the App, so keep them disabled for untrusted projects until they are migrated. Credential storage and execution isolation are separate boundaries; see [design-credential-security.md](docs/design-credential-security.md). A single `docker run` container keeps the legacy local mode; to use the Runner outside Compose, set `ORCSY_RUNNER_SOCKET` and start `orcsy runner` separately.

> ⚠️ **The container listens on `--host 0.0.0.0`, so a login password is required.** The first start generates a `/data/config.yaml` template, then refuses to run because of "non-loopback bind with an empty `web.auth_password`" (an actionable message appears in the logs). Edit `./orcsy-data/config.yaml`, set `web.auth_password` to a strong password, and run `docker compose restart`; you can change it from the Settings page afterwards.

### Data & mounts

| Host directory | In container | Contents |
|---|---|---|
| `./orcsy-data` | `/data` | `config.yaml`, `skills/`, `logs/` (via the `ORCSY_DATA_DIR` env var) |
| `./projects` | `/projects` | Managed git repositories |

**Upgrading an existing single-container deployment:** keep the same `./orcsy-data` and `./projects` mounts; `runner-sock` is a new transient volume and holds no user data. Stop/remove the old `docker run` container, then `docker compose up -d` (the old container must release port 5116). Reuse the same named volume or bind path; never run `docker compose down -v`.

**Managed project paths must be in-container paths**: edit `./orcsy-data/config.yaml` (or do it on the dashboard's "Projects & Settings" page) and set `projects[].path` to `/projects/<project name>`:

```yaml
projects:
  - name: my-app
    path: /projects/my-app   # maps to host ./projects/my-app (must be a git repo)
```

### Git push credentials

- **HTTPS**: embed a token in the remote URL, e.g. `https://<user>:<token>@github.com/user/repo.git` (via `git remote set-url` or the dashboard);
- **SSH**: mount `~/.ssh` (read-only) per the comments in `docker-compose.yml` and set `GIT_SSH_COMMAND`;
- Commit identity defaults to `Orcsy Agent <orcsy@localhost>`; override with the `ORCSY_GIT_NAME` / `ORCSY_GIT_EMAIL` env vars.

### One-shot runs (external scheduling)

Instead of a long-running container, trigger single rounds from external cron:

```bash
docker run --rm -v "$PWD/orcsy-data:/data" -v "$PWD/projects:/projects" \
  orcsy:latest run --once
```

### Extending the toolchain

The slim image contains only Python + git. If your managed projects need node/npm etc., stack them in a `Dockerfile.custom`:

```dockerfile
FROM orcsy:latest
USER root
RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm \
    && rm -rf /var/lib/apt/lists/*
USER orcsy
```

```bash
docker build -f Dockerfile.custom -t orcsy:custom .
# change image to orcsy:custom in docker-compose.yml
```

## 🐧 Native Linux Deployment (systemd, no Docker)

Runs as a system-level systemd service: dedicated user, autostart on boot, automatic restart on crash. Layout:

| Path | Contents |
|---|---|
| `/opt/orcsy` | Program and virtualenv (`.venv`) |
| `/var/lib/orcsy` | Data directory: `config.yaml`, `skills/`, `logs/` (via `ORCSY_DATA_DIR`) |
| `/srv/orcsy-projects` | Managed git repos (`projects[].path` = `/srv/orcsy-projects/<project name>`) |

### Install

```bash
# After uploading/cloning the source, run from the repo root (needs root;
# installs uv, creates the user, installs and starts the service)
sudo bash deploy/linux/install.sh
```

Open `http://<server IP>:5116`, fill in `llm.api_key` on the "Projects & Settings" page, and create/import projects (path `/srv/orcsy-projects/<project name>`, must be a git repo).

The service listens on `--host 0.0.0.0`, so the installer generates `/var/lib/orcsy/config.yaml` with a random login password on first install (printed in the install output; override with the `ORCSY_AUTH_PASSWORD` env var). Existing config files are left untouched — if their `web.host` is non-loopback with an empty `web.auth_password`, the service refuses to start; add a password and `systemctl restart orcsy`.

### Service management & logs

```bash
systemctl status orcsy            # run status
sudo systemctl restart orcsy      # apply changes after editing /var/lib/orcsy/config.yaml
journalctl -u orcsy -f            # follow service logs (file logs at /var/lib/orcsy/logs/)
```

To run manually in the foreground instead (data directory defaults to `~/.orcsy`):

```bash
uv sync --no-dev && uv run orcsy web --host 0.0.0.0 --no-tray --no-browser
# or pure CLI for external cron: uv run orcsy run --host 0.0.0.0 --once
```

### Git push credentials

Same as Docker deployment (HTTPS token or SSH key); commit identity defaults to `Orcsy Agent <orcsy@localhost>`, overridable via `ORCSY_GIT_NAME` / `ORCSY_GIT_EMAIL` (export at install time, or edit `/var/lib/orcsy/.gitconfig` directly).

### Uninstall

```bash
sudo bash deploy/linux/uninstall.sh
# /var/lib/orcsy and /srv/orcsy-projects are kept by default; follow the script's
# output to remove them manually if desired
```

## 🔐 Dashboard Login Auth (required for external deployments)

The dashboard binds to `127.0.0.1` with no auth by default (zero friction for local use). Exposing it via Docker / systemd / `--host 0.0.0.0` **requires** a login password — with a non-loopback host and an empty password the program refuses to start and the dashboard refuses to save that config (the dashboard can browse server directories, write tasks and start/stop agents). Secrets (LLM API key, update token, project repo tokens) are only ever returned masked by `/api/state`; enter a new value to replace one, leave the field empty to keep the stored value:

```yaml
web:
  host: 0.0.0.0
  port: 5116
  auth_password: "your-strong-password"   # non-empty enables auth; empty = off
```

You can also set/change/clear the password while logged in, under "Settings → Application" (takes effect on save).

Behavior:

- When enabled, every page and API except the login screen requires a session; wrong passwords incur a delay penalty (brute-force mitigation); the session cookie (HttpOnly, 7 days) lives in memory, so a program restart requires logging in again; changing the password invalidates all existing sessions immediately.
- The password is stored securely as a **PBKDF2-HMAC-SHA256 (100,000 iterations)** ciphertext; if forgotten, run `orcsy reset-password` on the server (or `--clear` to remove).
- Auth is not a substitute for TLS: over plain HTTP the password and session can be sniffed. For public deployments, put a reverse proxy (nginx/caddy) with HTTPS in front.

### Data masking (secrets never leave the machine)

Agents read workspace files and run commands — API keys and database passwords found there are masked locally **before being sent to the model provider**: processing happens only in memory (no disk writes, never logged, mapping cleared when the task ends); high-confidence rules are on by default (all sk- variants (sk-ant-/sk-or-/sk-tp-/sk-sp-/sk-kimi-/sk-cp-/sk-api- etc.)/tp-/xai-/gsk_/hf_/co_/ark-/AKID/bce-v3/JWT/PEM private keys/Bearer/URL tokens/connection-string passwords, etc.), the model sees `[REDACTED:api_key:xxxx]` placeholders, written-back files are restored to the original values before hitting disk, and finish summaries stay masked (keys never land in task files). Key-value enhanced rules (`api_key=xxx`) and custom regex are configurable in Settings → 🛡 Data masking or the `masking` section of config.yaml.

## 🏗️ Architecture

```
┌────────────────────────────────── Orcsy ────────────────────────────────┐
│                         Scheduler (periodic)                            │
│   Drives one scan round every interval_seconds (serial or multi-Agent)  │
└──────┬────────────────────────┬────────────────────────┬───────────────┘
       ▼                        ▼                        ▼
┌─────────────┐          ┌─────────────┐          ┌─────────────┐
│ Agent: app1 │          │ Agent: app2 │          │ Agent: appN │  One Agent per project
│read AGENT.md│          │read AGENT.md│          │read AGENT.md│
│ scan tasks/ │          │ scan tasks/ │          │ scan tasks/ │
│ prioritize  │          │ prioritize  │          │ prioritize  │
│run worktree │          │run worktree │          │run worktree │
└──────┬──────┘          └──────┬──────┘          └──────┬──────┘
       ▼                        ▼                        ▼
   LLM API (OpenAI-compatible / Anthropic protocol, any vendor)
       │
       └── Web dashboard http://127.0.0.1:5116 (overview / tasks / trigger / logs)
```

## 🧩 Core Concepts

### Task files

One Markdown file per task, placed in the project's `tasks/` directory; the filename is the task ID. Tasks can be written by hand, or imported from a bound remote repository (GitHub / Gitee / GitLab / Gitea) on demand or on a schedule; imported Issues also become regular Markdown files under `tasks/` and stay editable. YAML frontmatter holds metadata, the body holds the requirement/symptoms/acceptance criteria:

```markdown
---
title: Fix login page crash
priority: P1        # P0 highest, P4 lowest; lower number runs first
status: open        # open / in_progress / done / blocked / cancelled / awaiting_approval
labels: [bug, login]
assignee:           # empty = any Agent may claim it; a name restricts to that Agent
requires_human_approval: true   # optional: a human must approve before this task runs
---

## Symptom
…

## Acceptance criteria
- [ ] …
```

- Each round the system scans tasks with `status: open`, sorts them **by priority P0 → P4** and executes in order;
- A task marked `requires_human_approval: true` (or any task, when the global *task approval gate* is on) is first parked as `awaiting_approval` — no worktree, no tokens — until you approve or reject it in the dashboard. Approval lets **one** execution through; requeueing asks again. Every task also has a comment thread where `@member` asks a team member for a read-only second opinion;
- Every project is also a **group chat**: send a message to dispatch a task — `@one member` assigns it exclusively to that member, no `@` lets the PM break it down, `@several` asks each member for a read-only opinion, and `/进度 @member` reports that member's progress. The Projects page offers a chat-app layout (group list on the left, chat on the right) alongside the card grid;
- Status is set to `in_progress` before execution; afterwards it is written back as `done` / `blocked` with an "Agent result" section (summary, commit, changed files, blocking reason); `done` tasks are archived to `tasks/done/`;
- Format errors (missing title, invalid priority, etc.) are annotated as HTML comments at the top of the file, waiting for manual fixes.

### AGENT.md development guidelines

One `AGENT.md` per project root (rename via the `guide_file` option). It is injected into the system prompt when the Agent executes tasks, acting as the project's highest rule of conduct. Creating/importing a project from the dashboard auto-generates an English template with auto-detected Stack / Run / Test filled in; template at `orcsy/templates/AGENT.md`.

### Multiple Agents

- **One Agent per project**: every entry in the `projects` list in `config.yaml` is an independent Agent with its own guidelines, task list, worktree and conversation history;
- With `scheduler.max_parallel_agents > 1`, Agents of multiple projects run **in parallel** (thread pool);
- Within one project, `assignee` can route different tasks to different Agent names (paired with multiple configs in separate processes).

### LLM integration

The OpenAI-compatible protocol covers most vendors — just change `base_url` + `model`:

| Vendor | base_url | model example |
|---|---|---|
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` |
| GLM (Zhipu) | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-plus` |
| Kimi (Moonshot) | `https://api.moonshot.cn/v1` | `moonshot-v1-32k` |
| OpenAI | `https://api.openai.com/v1` | `gpt-4o` |
| Ollama (local) | `http://127.0.0.1:11434/v1` | `qwen2.5-coder:14b` |

The Anthropic protocol is supported too (`provider: anthropic`). "Enable model thinking on request" in settings makes Anthropic return thinking blocks (same for compatible services like Qwen/GLM); thinking content is written to run logs and expandable in the dashboard.

### Agent tool loop

While executing a task the Agent works through a set of tools **confined to the project**:

| Tool | Purpose |
|---|---|
| `list_dir` / `find_files` / `grep` | List structure / find by glob / regex search (auto-ignores .git/node_modules etc.) |
| `read_file` / `write_file` / `edit_file` / `multi_edit` | Read (truncated when over-long) / write / exact replacement (unique `old_string`) / multi-replacement in one file (all-or-nothing) |
| `delete_file` / `move_file` | Delete (directories require `recursive: true`) / move-rename (existing target requires `overwrite: true`) |
| `run_command` | Run whitelisted commands (python/node/git/package managers etc.) for tests and builds; missing toolchains are installed per the `env-setup` skill; freshly installed tools are usable immediately |
| `web_fetch` | Fetch the text content of a public URL (intranet/loopback/cloud-metadata targets always rejected) |
| `browser_*` / `dev_server_*` / `http_request` | Local debugging trio (see Features), off by default, opt-in |
| `read_skill` | Read the full body of one skill |
| `finish` | Structured conclusion (completed / blocked / cannot_do + summary + commit message) |

Safety boundaries:

- File tools are confined to the project root (worktree); absolute paths and `../` traversal are always rejected;
- The command tool is whitelisted (`projects[].allowed_commands` fully replaces the default); non-whitelisted commands are rejected outright;
- `web_fetch` is the only networked tool: http/https only, intranet targets always rejected;
- The tool loop has a turn limit (`projects[].max_agent_turns`, default 40; `-1` = unlimited with loop guards still active);
- git commit/merge/push is executed by the system, the Agent cannot operate version control.

Every tool except `finish` can be toggled by name or group — global defaults plus per-project overrides, visually editable in the dashboard, effective on save (two-layer enforcement: schema filtering + dispatch backstop). The local-debug group (browser / dev_server / http_request) is off by default.

### Permission modes (human approval)

| Mode | Semantics |
|---|---|
| `ask_on_change` | Ask before changes: all write/edit/delete/move/run operations pause for approval |
| `autonomous` | Autonomous: only high-risk operations (delete/move/run commands) ask |
| `full_access` | Full access (default, never asks) |

Read-only tools and finish never ask; paused operations have zero side effects, and the dashboard's "🔔 Pending approval" queue approves/rejects each request (with an "always allow within this task" checkbox); timeouts auto-reject and feed back to the model as error text. Global default plus `projects[].permission_mode` per-project override; `permissions.timeout_minutes` controls the approval timeout.

### Git integration

Managed projects must be git repositories. All Agent changes happen inside a dedicated worktree (`.worktree-arranger/`, branch `arranger/<project name>`); after the Agent reports `completed`, the system commits with its message and merges back with `--no-ff` (auto-push if `origin` is configured); on `blocked` / `cannot_do` or merge conflicts, the task is marked `blocked` for human handling. A completed task with an empty `files_changed` list is accepted as a read-only/verification task even when the worktree has no changes; if the Agent claims changed files but the worktree is unchanged, the task stays `blocked` as a contradictory fake completion.

## 🖥 Web Dashboard

Start with `orcsy web`, then open [http://127.0.0.1:5116](http://127.0.0.1:5116): status overview, project cards, task CRUD and drag-and-drop sorting, manual "scan now" trigger, force-stopping running tasks, the usage ledger and heatmap, and run logs (model thinking collapsible); the page auto-refreshes every 5 seconds.

Custom port/address: CLI `--port / --host` > `web.port / web.host` in `config.yaml`. When the configured port is taken by another program and not explicitly set, a free port is picked automatically with a console notice; an explicitly set port that is occupied exits with an error. If the port is held by another Orcsy instance, this launch is cancelled with a notice (so two instances never scan/execute the same task queue); use `--port` to start a separate instance deliberately.

```bash
orcsy web --port 8080          # switch to this port on conflict
orcsy web --host 0.0.0.0       # allow LAN access (set a login password)
```

## ⚙️ Configuration Reference

See `config.example.yaml` at the repo root for the full annotated config (kept identical to the `CONFIG_EXAMPLE` constant in `orcsy/__main__.py`). The installed edition's data directory defaults to `%APPDATA%\Orcsy`; the `ORCSY_DATA_DIR` env var relocates it entirely. Key options:

| Option | Description |
|---|---|
| `llm.*` | provider (`openai` compatible / `anthropic`), base_url / model / `api_key_ref` (plaintext only for first-run migration), enable_thinking (request-side model thinking), reasoning_effort (model tier; shown only when the vendor model list reports tiers, empty = not sent) |
| `scheduler.interval_seconds` / `max_parallel_agents` | Scan interval (default 300 s) / number of parallel Agents |
| `web.host / port / open_browser` | Dashboard listen address / port (default 5116) / auto-open browser |
| `logging.retention_days` / `max_total_mb` | Log retention days (default 7) / total size cap MB (default 200); whichever hits first cleans from the oldest |
| `tools` / `commands` | Global tool toggles and command-whitelist toggles (`{name: bool}`; unlisted stay enabled/allowed; `finish` cannot be disabled) |
| `env.vars` | Env vars injected into Agent subprocesses: configure `GOPROXY` / `HTTP_PROXY` / `PIP_INDEX_URL` etc. when dependency downloads fail in mainland China (overriding PATH and other system vars is rejected) |
| `permissions.mode` / `timeout_minutes` | Permission mode (ask_on_change / autonomous / full_access) / approval timeout in minutes (default 30) |
| `approval_providers` / `approvers` / `risk_approval` | High-risk pre-merge approval: provider credentials (GitLab/GitHub/Feishu/DingTalk/fake), email↔identity mapping, policy/quorum/timeout; editable under Settings → Runtime & Cost → Approval providers (secrets masked, blank = keep) |
| `review.*` | Task review (Review Agent): `llm` binds the review model (**must differ from the task model**, default `~` = review off), `max_turns` review rounds, `max_review_rounds` rework limit (default 2), `allow_test_commands` real test runs, `squash_merge` collapse rework commits; per-project `review_enabled` / `review_llm` / `review_max_rounds` override; structured findings are checked against real files/lines and unverified ones are shown but not force-failed |
| `git.*` | Git automation: `commit_and_merge` (auto commit + merge), `author_name` / `author_email`; per-project `commit_and_merge` override; the only dashboard entry is Settings → Runtime & Cost → Git automation |
| `operation_policy` | Operation-level risk policy: six classes (read/test/local_write/commit/merge/deploy) → `allow` / `ask` / `deny`; deny wins even under `full_access`; extra deny globs; default off |
| `exec_sandbox` | `run_command` environment scrubbing (sensitive KEY/TOKEN/SECRET/PASSWORD vars) with an allowlist and an optional command prefix (bwrap/firejail); default off |
| `code_graph` | Code graph index for `code_map` (files/symbols/imports; Python + JS/TS), max files and per-file size; default off |
| `replan` | Dynamic replanning: plan snapshots, plan-invalid / repeat-failure / overtime triggers, `max_replans` and `time_multiplier`; default off |
| `transactional_sandbox` | Task-level transaction: rollback worktree files and clean up task-spawned processes/ports on cancel / execution error / security violation (POSIX process groups / Windows process tree); default off; manual rollback from the dashboard |
| `harnesses` | External coding runner registry: absolute executable, args, stdin/prompt_file input, JSONL result contract, `model_identity` / `reports_usage` for review and budget preflight; built-in Claude Code / Codex named adapter presets |
| `projects[].ci` / `quality_gate` | Pre-merge CI steps (argv, timeout, required) and deterministic quality gate (hallucinated deps, unhandled async, secret leaks; `fail_on`, `exclude`) |
| `projects[].runner` / `harness` | Coding runner `builtin` or `external` plus the registered harness name; external applies only to Git-worktree code tasks |
| `masking.*` | Data masking: `enabled` (default on) / `enhanced_rules` key-value rules (default off) / `custom_patterns` custom regex — see the data-masking section under Dashboard Login Auth |
| `notify.sound` / `system` | Task-end alerts: bundled sound / tray-balloon notification (both on by default; manual stops stay silent) |
| `projects[].path` / `tasks_dir` / `guide_file` | Project root (absolute recommended) / task dir (default `tasks`) / guide file (default `AGENT.md`) |
| `projects[].max_tasks_per_cycle` / `max_agent_turns` | Tasks per round (default 1) / per-task turn cap (default 40; **-1 = unlimited**) |
| `projects[].llm` | Per-project dedicated model: partial override of the global `llm` (unset fields inherit) — only the bound model handles that project's tasks |
| `projects[].repo` | Remote repo binding `{url, token?, provider?, api_base?}`; enables one-click Issue import |
| `projects[].tools` / `allowed_commands` / `permission_mode` | Per-project tool toggles / command whitelist (explicit list fully replaces the default) / permission mode; unset = follow global |
| `projects[].allowed_branch` / `team` | Work only on this branch / multi-model team composition (referencing the global `agent_profiles` pool) |
| `update.*` | Self-update source repo (official Gitee source by default) / private token / auto-check on startup / `channel` (`latest` = highest version, `stable` = newest Release marked “发布通道：stable”) |
| frontmatter `order` | Drag-and-drop sequence (breaks ties within a priority for display and claiming; delete the line to return to automatic ordering) |
| frontmatter `requeue_seq` / `review_pending` / `review_round` | Auto-maintained, never hand-edited: requeue priority / pending-review state / cumulative rework rounds |
| frontmatter `review_no_tests` | Task declares tests are not required: the reviewer gets no `run_command` and must not fail solely for not running tests |

## 📊 Logging & Observability

- Console + `logs/orcsy.log` (rotating, 5MB × 5 files); every scheduling round, every task start/end, commit hashes and blocking reasons are logged;
- **Run ledger (RunLog)**: each task run leaves an event stream, diff, test output, review verdict and token usage under `runs/` (next to `config.yaml` by default; relocate it with `runlog.dir`), replayable from the task drawer; the directory can be changed under Settings → Run ledger, and history is migrated in the background with a progress indicator;
  - **Downgrade note**: older versions do not know the `runlog` section. After downgrading, do not change ledger settings in the older build — saving any settings may drop that section. Run files are never deleted. Back up `config.yaml` and the ledger directory before downgrading;
- **Closed-loop metrics**: `/api/metrics` aggregates the RunLog, usage ledger and task snapshots over 7/14/30/90 days — throughput, cancellations, review rework, P95 duration, unit cost, cache hit rate and a daily series; comparison warnings flag "more throughput but worse quality" as non-effective scaling;
- **Evidence and security events**: the RunLog also records CI/quality verdicts, `completion_evidence`, `operation_risk` decisions, `security_event` environment scrubs, `code_search`, `prompt_cache`, `replan_trigger` and `transaction_*` rollbacks;
- Task files double as reports: every executed task carries an "Agent result" section;
- The `validate` command confirms config, task format and guide file presence before anything runs.

## 🛠 Rebuild from Source

```bash
# One-click packaging (version -> frontend build -> PyInstaller dual exe -> Inno Setup installer + zip update package)
build.bat

# Dashboard frontend: `npm run build` first runs `vue-tsc --noEmit` (strict type check);
# any single error aborts the build. Use `npm run typecheck` to check only. After frontend
# changes, run `uv run python tools/gen_page.py` to sync dist/index.html into orcsy/dashboard_html.py.
cd dashboard && npm install && npm run build

# Publish a Gitee Release with ALL THREE assets at once (setup exe + zip update
# package + its .sha256 checksum; online update refuses to install without it):
uv run python build/release.py

# Version rule: feature-level changes bump the minor digit (0.13.0);
# functional patches bump the patch digit (0.12.3). Single source: orcsy/__init__.py

# Or step by step:
# 1. Build exes (needs dev dependencies: uv sync --dev; output dist/*.exe)
uv run pyinstaller orcsy.spec --noconfirm

# 2. Compile the installer (needs Inno Setup 6; output build/Setup/*.exe)
cd build && ISCC.exe installer.iss
```

## 📁 Project Structure

```
orcsy/
  __main__.py      CLI (init / validate / run / web)
  config.py        Config model & loading
  scheduler.py     Periodic scheduling (serial / parallel multi-Agent, thread-safe, web-triggerable)
  agent.py         Project Agent: scan → sort → claim → execute → write back
  executor.py      Single-task execution: worktree, Agent loop, commit & merge
  task_model.py    Task file parsing & priority sorting
  llm.py           LLM client (OpenAI-compatible / Anthropic) & Agent tool loop
  tools.py         Agent toolset (path confinement, command whitelist, finish protocol)
  prompts.py       System prompt construction (injects AGENT.md guide)
  probe.py         Static project tech-stack detection (auto-fills AGENT.md)
  templates.py     Built-in template reading & AGENT.md generation (single copy source)
  web.py           Web dashboard (HTTP server + JSON API + embedded single-page UI)
  git_ops.py       git operation wrappers
  tray.py          Tray residency & autostart
  logging_setup.py Logging
  templates/       AGENT.md and task templates
dashboard/         Dashboard frontend (Vue 3 + Naive UI, build output compiled into the exe)
build/
  build.py         One-click build pipeline (version single-source → PyInstaller → Inno Setup + zip update package)
  release.py       Publish a Gitee Release (uploads the setup exe and the zip update package together)
  installer.iss    Inno Setup installer script
  icon.ico/.png    App icons
  Setup/           Build output orcsy-setup-*.exe and orcsy-update-*.zip
tests/             End-to-end self-checks (mocked LLM / real HTTP)
orcsy.spec PyInstaller packaging config (output dist/*.exe)
Dockerfile         Container image (multi-stage uv build, slim git + Python base)
docker/            Container entrypoint script entrypoint.sh (git env initialization)
docker-compose.yml Batteries-included compose example (/data and /projects mounts)
deploy/linux/      Native Linux deployment (systemd unit + install/uninstall scripts)
```

## 🔒 Security & Boundaries

On first launch the API key is migrated into the OS credential store (Windows Credential Manager / macOS Keychain / Linux Secret Service); `config.yaml` keeps only `api_key_ref`. Headless/Docker falls back to a 0600 `secrets.json`. **Never commit or share either file.** The installed edition keeps its data directory at `%APPDATA%\Orcsy`, not in the program directory.

- The dashboard listens on `127.0.0.1` only by default; exposing it externally **requires** a login password (see Dashboard Login Auth), and secrets are only ever returned masked by the API;
- Sensitive data is masked locally before leaving the machine (see Data masking); file tools are confined to the project, commands are whitelisted, and `web_fetch` rejects intranet targets;
- Application-initiated HTTP goes through the egress allowlist (`egress` section / Settings → Egress allowlist): non-listed hosts are denied and audited; subprocess egress is not intercepted and is constrained by mirrors/proxies plus the run ledger;
- Agent changes are confined to managed projects; merge conflicts turn into blocked instead of force-pushing; the final `git commit` / `push` is always human-gated;
- Tasks marked `blocked` / `cannot_do` state their reason; after human confirmation, click "Requeue" on the dashboard to re-enter the queue;
- The default guidelines require: any change involving dependencies, CI or secrets must be blocked for human confirmation (adjustable in AGENT.md).

## 🤝 Contributing

Issues and pull requests are welcome in Chinese or English. See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, tests, the demo script and PR guidelines. For security reports, see [SECURITY.md](SECURITY.md).

## 📄 License

[Apache-2.0](LICENSE)
