# Orcsy

English | [简体中文](README.zh-CN.md)

![Orcsy demo — agents work the task list, you review the diff and approve the commit](promo/orcsy-demo.gif)

**Your AI dev team clears the backlog. You approve every commit.**

Orcsy is a self-hosted multi-agent task orchestrator. It turns Markdown tasks — or open Issues from GitHub / Gitee / GitLab / Gitea — into isolated git-worktree changes, then runs independent review, real tests and deterministic quality gates before the final human-approved commit.

![version](https://img.shields.io/badge/version-0.46.1-blue) ![python](https://img.shields.io/badge/python-3.11%2B-green) ![platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20Docker-lightgrey) ![license](https://img.shields.io/badge/license-Apache--2.0-orange)

[Live Demo](https://orcsy-demo.oscode.top) (password: `demo`) · [Download](https://github.com/easy-open-meta/Orcsy/releases/latest) · [User Guide](docs/user-guide.md) · [Docker Compose](docker-compose.yml) · [Architecture](docs/architecture.md)

> **Public demo:** <https://orcsy-demo.oscode.top> — password `demo`. Restricted public demo backed by a mock LLM (no real API key); visitors can add a task and run the mock workflow.

## Why Orcsy?

- **Human-gated by default.** Independent review, deterministic quality checks and risk approval gate every merge; the final commit/push waits for you. Cost hard stops, circuit breakers and an append-only audit log keep unattended runs accountable.
- **A crew, not a chat.** Built-in PM, System Architect, Backend, Frontend and QA roles split the requirement into a DAG, implement it in per-task worktrees, test it in a real browser and auto-regress defects.
- **Runs where you work.** Windows installer, Linux packages/systemd or Docker Compose (App + Runner containers); OpenAI-compatible or Anthropic models; Markdown or remote Issues; a dashboard that works on desktop and phone.

## How it works

1. **Write or import tasks.** One Markdown file per task in the project's `tasks/` directory, or bind a repository to pull open Issues.
2. **Agents execute.** The scheduler prioritizes `P0 → P4`, runs tasks in isolated worktrees with tools confined to the project, and applies CI/quality/review gates.
3. **You approve.** Review the grouped diff and AI-written commit message, then confirm the commit (and optionally the push).

## How Orcsy compares

| | **Orcsy** | Coding agent (Aider / Cline / OpenHands) | Agent framework (CrewAI / AutoGen / LangGraph) |
|---|---|---|---|
| Form factor | Self-hosted scheduler + web dashboard | Editor / terminal session | Library you build on |
| Task source | Markdown + GitHub / Gitee / GitLab / Gitea Issues | Current chat / editor context | Defined in code |
| Isolation | One git worktree per task | Shared workspace | Not built in |
| Pre-merge review | Independent review model + deterministic gates | You review each change | You implement it |
| Final commit | **Human-approved commit page** | You commit | You commit |
| Multi-role crew | Built-in PM / Architect / Backend / Frontend / QA | Single agent | You compose it |
| Best for | Clearing a backlog unattended | Pair-programming in the editor | Building agent products |

<sub>Comparison reflects default out-of-the-box behavior; every tool can be extended.</sub>

## Quick Start

### Try the demo in 5 minutes (source checkout)

```bash
uv run python tools/seed_demo.py
# edit demo-run/config.yaml: set llm.api_key, base_url and model
uv run orcsy validate --config demo-run/config.yaml
uv run orcsy web --config demo-run/config.yaml
```

This creates `demo-run/project` — a tiny calculator repo with two open tasks — plus a config that already registers it. Open the dashboard, click "Scan now", review the diff and approve the commit.

### Windows installer (recommended on desktop)

1. Run `orcsy-setup-<version>-windows-amd64.exe` (or `-windows-arm64.exe` on ARM64) and follow the wizard.
2. Config is generated automatically at `%APPDATA%\Orcsy\config.yaml`; no manual setup is needed.
3. Open the dashboard, fill `llm.api_key` / `base_url` / `model` in **Projects & Settings**, and create a project (its path must be absolute).
4. Create tasks in the dashboard, drop task files into `tasks/`, or pull Issues from the project card, then click **Scan now** or wait for the scheduler.

The installer includes an uninstaller; you can keep or remove `%APPDATA%\Orcsy` during uninstall.

### Run from source

```bash
git clone <repo-url> orcsy && cd orcsy
uv sync

uv run orcsy init --dir run
# edit run/config.yaml: set llm.api_key/base_url/model, point projects at your repos
uv run orcsy validate --config run/config.yaml
uv run orcsy web --config run/config.yaml    # dashboard + scheduler
# or: uv run orcsy run --config run/config.yaml [--once]
```

### Docker (server / Linux / NAS)

```bash
docker compose up -d --build
# open http://localhost:5116, set llm.api_key and create projects under /projects/<name>
```

- Data lives in `./orcsy-data` (`/data`), repositories in `./projects` (`/projects`).
- Compose starts two containers from the same image: **`orcsy`** (dashboard, scheduler, LLM calls, `/data`) and **`orcsy-runner`** (executes `run_command`; sees `/projects` only, never `/data`). If Runner is unavailable, `run_command` fails closed.
- CI gate steps, pre-merge re-tests and eval acceptance commands run inside the Runner (within `/projects`) via its socket, and **fail closed** if the Runner is unavailable. Paths not migrated to the Runner yet (`dev_server_start`, external harnesses) also **fail closed** when Runner is configured; trusted deployments can opt out with `ORCSY_RUNNER_ALLOW_APP_SIDE_EXEC=1`.
- A non-loopback bind requires `web.auth_password`: first start generates `/data/config.yaml`, then refuses to run until you set a strong password and restart. Passwords can be changed in Settings afterwards.
- One-shot external scheduling: `docker run --rm -v "$PWD/orcsy-data:/data" -v "$PWD/projects:/projects" orcsy:latest run --once`.
- Extend the toolchain (e.g. Node) with a small `FROM orcsy:latest` `Dockerfile.custom`; see the [User Guide](docs/user-guide.md) for mounts, SSH/HTTPS push credentials, upgrades and troubleshooting.

### Native Linux (systemd)

```bash
sudo bash deploy/linux/install.sh
# open http://<server-ip>:5116, fill llm.api_key and create projects
```

- Service layout: `/opt/orcsy` (app), `/var/lib/orcsy` (data), `/srv/orcsy-projects` (managed repos).
- The installer prints the generated login password on first install (`ORCSY_AUTH_PASSWORD` overrides it).
- Manage with `systemctl status|restart orcsy` and `journalctl -u orcsy -f`; uninstall with `sudo bash deploy/linux/uninstall.sh`.

## Key Capabilities

- **Multi-model agent team** — PM decomposes requirements into DAG tasks; for empty projects a System Architect scaffolds `ARCHITECTURE.md`, runnable code and tests first; backend/frontend implement in isolated worktrees with upstream contracts injected; QA runs real browser E2E, files defects and re-tests.
- **Trusted merge pipeline** — independent review model (must differ from the coding model) returns failures for rework; deterministic quality gates catch hallucinated deps, unhandled async and plaintext secrets; project CI steps run before review; high-risk merges support single or quorum approval (GitLab / GitHub / Feishu / DingTalk); leases, stale-lease checks, crash resume and task transactions roll back files and spawned processes safely.
- **Execution isolation** — per-task git worktrees, project-confined file tools, 90+ whitelisted commands, three permission modes with dashboard approval queue, operation-level allow/ask/deny risk policy, optional env scrubbing and bwrap/firejail prefix, and a Docker Runner that cannot read `/data` credentials.
- **Any model, flexible task sources** — OpenAI-compatible and Anthropic protocols (DeepSeek, GLM, Kimi, Qwen, Ollama, vLLM…), per-project model overrides, Markdown task files and one-way Issue imports (GitHub / Gitee / GitLab / Gitea plus ZenTao / Azure DevOps).
- **Context & memory** — `ARCHITECTURE.md` blackboard, `PROJECT_NOTES.md` lessons, requirement-batch clipboard, summary-based context trimming, read-only `delegate_explore` sub-agents, code graph (`code_map`), external knowledge references and prompt-cache-aware accounting.
- **Adaptive orchestration** — dynamic replanning pauses downstream tasks when assumptions break or failures repeat; external coding CLIs plug in through a harness registry (Claude Code / Codex adapters included); blind evaluation (`eval.yaml`) and closed-loop metrics measure quality and cost.
- **Browser debugging & dashboard** — built-in CDP browser automation, opt-in `dev_server_*` / `http_request`; dashboard includes task CRUD and drag-sort, human-approved commit page with diffs, live activity trace, run logs with collapsible thinking, usage heatmap, mobile layout/PWA, tray/autostart/self-update and alerts.
- **Security by default** — local secret masking before model calls and restoration on write-back; unified egress allowlist; mandatory login on external binds; untrusted external content stripping/injection detection; per-data-directory credential isolation; append-only write audit log.

## Core Concepts

### Task files

One Markdown file per task in the project's `tasks/` directory; the filename is the task ID. YAML frontmatter holds metadata, the body holds the requirement/acceptance criteria:

```markdown
---
title: Fix login page crash
priority: P1        # P0 highest, P4 lowest
status: open        # open / in_progress / done / blocked / cancelled / awaiting_approval
labels: [bug, login]
assignee:           # empty = any agent may claim it
requires_human_approval: true   # optional pre-run human gate
---

## Symptom
…

## Acceptance criteria
- [ ] …
```

- Tasks are claimed in priority order (`P0 → P4`), executed in isolation, then written back as `done` / `blocked` with an Agent result section; done tasks move to `tasks/done/`.
- Invalid files are annotated with HTML comments and left for manual fixes.
- Every task has a comment thread where `@member` requests a read-only second opinion; each project also has a group chat (`@member` assigns, `@several` asks for opinions, `/进度 @member` reports status).
- Project guidance lives in `AGENT.md` (auto-generated with detected Stack / Run / Test commands); task generation/import and team rosters are configured per project from the dashboard.

### Configuration at a glance

The full annotated reference is in [`config.example.yaml`](config.example.yaml); the data directory defaults to `%APPDATA%\Orcsy` on Windows and can be relocated with `ORCSY_DATA_DIR`.

| Area | Key options |
|---|---|
| Core | `llm.*`, `scheduler.interval_seconds` / `max_parallel_agents`, `web.host` / `port` / `auth_password`, `logging.*` |
| Projects | `projects[].path` / `tasks_dir` / `guide_file`, per-project `llm`, `tools`, `allowed_commands`, `permission_mode`, `team`, `repo`, `ci`, `quality_gate`, `runner` / `harness` |
| Quality gates | `review.*` (independent review model, turns, rework rounds), project `ci` (argv steps) and `quality_gate` (deterministic rules) |
| Execution safety | `permissions.mode` (`ask_on_change` / `autonomous` / `full_access`), `operation_policy`, `exec_sandbox`, `transactional_sandbox`, `harnesses` |
| Security | `masking.*` (local secret masking), `egress.*` (allowlist), `approval_providers` / `approvers` / `risk_approval` (pre-merge approvals) |
| Operations | `runlog.*`, `budget.*` (token/cost hard limits), `resilience.*` (circuit breaker), `notify.*`, `alerts.*`, `update.*` (self-update channel) |

## Operations & Observability

- **RunLog** — every task run records an event stream, diff, test output, review verdict and token usage under `runs/` (configurable), replayable from the task drawer; CI/quality evidence, risk decisions, security events and transaction rollbacks are included.
- **Metrics** — `/api/metrics` aggregates 7/14/30/90-day throughput, cancellation/rework rates, P95 duration, unit cost, cache hit rate and daily trends, with warnings when throughput grows at the expense of quality.
- **Alerts & notifications** — desktop tray notifications and sound; email/webhook alerts for task done/blocked, review failures, approvals and budget events.
- **Validate before running** — `orcsy validate --config <path>` checks configuration, task formats and `AGENT.md` presence.

## Development

```bash
uv sync --dev
uv run python tests/run_all.py --unit-only --jobs 4   # parallel isolated regression
uv run python tests/run_all.py --e2e-only             # browser/workflow e2e (manual/optional)
npx --yes pyright@1.1.390                             # strict syntax gate
uvx ruff@0.17.8 check . --output-format json --output-file ruff-report.json || true
uv run python tools/lint_budget.py ruff-report.json   # ratchet against lint baseline
```

- **Dashboard build**: `cd dashboard && npm ci && npm run build`, then `uv run python tools/gen_page.py` to refresh `orcsy/web/dashboard_html.py`; verify with `uv run python tools/check_page_sync.py`.
- **Packaging**: `build.bat` on Windows runs version → frontend build → PyInstaller → Inno Setup installer + update zip; release notes and Gitee publishing use `uv run python build/release.py`.
- **Tests**: `tests/README.md` documents tiers, isolation rules, parallel scheduling and reports. `tests/run_all.py` supports `--jobs`, `--shard`, `--fail-fast`, JUnit/JSON reports and per-test logs.
- **CI**: `.github/workflows/ci.yml` runs static gates plus parallel unit suites on Windows and Linux; both platforms are blocking and upload reports.
- See [CONTRIBUTING.md](CONTRIBUTING.md) for setup and PR guidelines, and [docs/architecture.md](docs/architecture.md) for module boundaries.

### Project structure

```text
orcsy/
  config/        schema, validation, loading/saving and migrations
  runtime/       scheduler, prompts, context, skills, budgets, metrics, runner, LSP, audit
  agent/         ProjectAgent lifecycle, team dispatch, review write-back
  executor/      task execution mixins (setup, lifecycle loop, gates, review, risk, records)
  llm/           LLM client, transports, protocol parsing and endpoints
  tools/         project-confined tools (fs, cmd, net, task, memory, browser/debug, knowledge)
  tasks/         task model, CRUD, dependencies, approval, comments, transactions
  security/      auth, approvals, risk policy, masking, egress, credential store, sandboxing
  web/           HTTP server/handlers, AppState mixins, settings service, embedded dashboard page
  integrations/  issues, mirrors, exchange rates, notifications, harness presets
  runlog/ activity/ alerts/ updater/ code_graph/ quality_gate/ storage/ git/ cli/ app/
dashboard/       Vue 3 + Vite dashboard (compiled into dashboard_html.py)
tests/           unit/subsystem and e2e test scripts plus parallel runner
build/           packaging, installer and release helpers
deploy/linux/    systemd service install/uninstall scripts
docs/            user guides, architecture and design documents
tools/           page/i18n/CI helper scripts
```

## Security & Boundaries

- **Credentials stay local**: API keys are stored in the OS credential store (0600 `secrets.json` fallback for headless/Docker) and scoped per data directory; `config.yaml` holds only references. Never commit or share config or secret files.
- **External exposure requires auth**: the dashboard defaults to `127.0.0.1`; non-loopback binds refuse to start without `web.auth_password` (PBKDF2), and secrets are always masked in API responses. Use HTTPS via a reverse proxy for public deployments.
- **Secrets never reach the model**: values found in workspace files or command output are masked before leaving the machine and restored on write-back; finish summaries stay masked.
- **Tools are confined**: file tools stay inside the project root; commands are whitelisted with argv-only semantics; `web_fetch` rejects private/loopback targets; app-initiated HTTP follows the egress allowlist.
- **Merge safety**: Agent changes stay in worktrees and conflicts become `blocked` instead of force-pushing; the final commit/push is always human-gated; high-risk changes can require single/quorum approval.

## Contributing & License

Issues and pull requests are welcome in Chinese or English — see [CONTRIBUTING.md](CONTRIBUTING.md). Report vulnerabilities privately via [SECURITY.md](SECURITY.md).

Licensed under [Apache-2.0](LICENSE).
