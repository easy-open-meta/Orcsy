# Orcsy User Guide

English | [简体中文](用户指南.md)

> For first-time, non-technical users: install Orcsy, connect a project, create tasks, and understand every part of the dashboard — without needing to write code.
>
> Version: **0.46.1**　|　Default dashboard: **http://127.0.0.1:5116**
>
> **In one line: let an AI dev team clear your backlog — you approve every commit.**
>

---

## Contents

1. [Quick start: your first task in 5 minutes](#1-quick-start-your-first-task-in-5-minutes)
2. [What Orcsy is and what it can do for you](#2-what-orcsy-is-and-what-it-can-do-for-you)
3. [Three core ideas in plain English](#3-three-core-ideas-in-plain-english)
4. [Installation: choose the path that fits you](#4-installation-choose-the-path-that-fits-you)
5. [First launch: connect your LLM](#5-first-launch-connect-your-llm)
6. [Add your first project](#6-add-your-first-project)
7. [Create and manage tasks](#7-create-and-manage-tasks)
8. [Let Orcsy start working](#8-let-orcsy-start-working)
9. [Dashboard map: what every button does](#9-dashboard-map-what-every-button-does)

> On first launch the dashboard opens a **7-step onboarding tour** walking through create project → add tasks → scan → manual commit → mobile access; the "?" button in the top bar (or "Getting started" in the drawer) replays it anytime.
10. [Advanced features: approvals, skills, Issues, mirrors](#10-advanced-features-approvals-skills-issues-mirrors)
11. [Data, backup, and migration](#11-data-backup-and-migration)
12. [FAQ and troubleshooting](#12-faq-and-troubleshooting)
13. [Glossary](#13-glossary)
14. [Appendix: task template and command reference](#14-appendix-task-template-and-command-reference)

---

## 1. Quick start: your first task in 5 minutes

If Orcsy is already installed and you just want to try it, do these five things:

1. **Open the dashboard**: double-click the Orcsy desktop shortcut, or visit <http://127.0.0.1:5116>.
2. **Connect a model**: click **Projects & Settings** in the top bar → fill in API Key, API base URL, and model under **🤖 LLM Access** → click **Test connection** → on success click **Save model settings**.
3. **Add a project**: click **＋ New project** at the top right → choose a project folder on your computer → click **Save**. Orcsy creates `tasks/` and `AGENT.md` inside it and leaves the rest of your code alone.
4. **Add a task**: go back to **Dashboard**, type a one-line task title in the project card (for example "Fix the login page at 125% zoom"), choose a priority, and click **Add**.
5. **Let it run**: click **▶ Scan now** in the top bar. The task moves from **Open** to **In progress**, then to **Done** or **Blocked**. If the project is a Git repository, you will also get a Git commit when it succeeds.

> 💡 For your first run, use a **test project** or a **copy**. Orcsy really edits files and runs commands. In a Git repository, edits happen in a temporary work copy first and are merged back only on success; in a non-Git project, edits happen directly in the project folder.

---

## 2. What Orcsy is and what it can do for you

### 2.1 One sentence

**Orcsy is a tool that turns a written task — or an imported Issue — into work done for you.** You describe what you want in a Markdown file, or let Orcsy import open Issues from GitHub / Gitee / GitLab / Gitea as tasks. Orcsy periodically checks the task list, hands the task to an AI agent, and lets it read code, edit files, and run tests inside your project. When it finishes, a **second model reviews the work independently**, the changes land in the working tree **awaiting your confirmation to commit** — and every step leaves a run ledger you can replay.

A simple way to picture the roles:

- **You** are the product owner: you write down what to do and what "done" means.
- **Orcsy** is the project manager and safety officer: it prioritizes, schedules, tracks progress, and gates the critical hand-off points.
- **The LLM** is the engineer: it actually reads and changes the code.
- **The review agent** is the acceptor: a second model double-checks the work so the engineer never "grades its own homework".
- **The dashboard** is the office display: you can always see what is running and where it stands.

### 2.2 What it is good at

- Development tasks with clear acceptance criteria: bug fixes, small features, tests, copy changes, small refactors;
- Repetitive maintenance: run tests after a dependency bump, apply a config change in several places, generate documentation;
- Turning GitHub / Gitee / GitLab / Gitea Issues into development tasks automatically;
- Queuing work across several projects, or running several projects in parallel;
- Making progress overnight or over the weekend without someone watching.

### 2.3 What it is not good at

- Vague requests where even you cannot say what "done" looks like;
- Tasks that need many product decisions, visual taste, or major database schema changes;
- Work that needs production databases, third-party admin consoles, or secret managers you have not given it access to;
- "One-click deploy to production" or app-store releases. Orcsy changes code and commits it; it does not deploy your product.

### 2.4 Do I need to know how to code?

**You do not need to write code, but you should be able to:**

- install Windows software and unzip files;
- sign up for an LLM API key on a provider's website;
- describe a task in a sentence or two, ideally with acceptance criteria;
- find your project folder on disk;
- read a Chinese/English message in the run log when something goes wrong.

If you do not want to touch a command line at all, **use the Windows installer**. Everything else can be done by clicking in the browser.

---

## 3. Three core ideas in plain English

### 3.1 Project

A **project** is one code folder, for example `D:\Repos\my-app`.

Orcsy only does two things inside it:

1. Creates a `tasks/` folder if it does not exist, to hold tasks;
2. Creates an `AGENT.md` file if it does not exist, to tell the AI the rules of this project.

It does **not** rearrange the rest of your repository, and it never writes configuration, logs, or skills into the project folder.

### 3.2 Task

A **task** is one Markdown file (`.md`) inside the project's `tasks/` folder.

The file name is the task ID, for example `P1-fix-login-crash.md`. The top of the file holds metadata (title, priority, status); the body holds the request, symptoms, and acceptance criteria.

You can:

- create a task by clicking in the dashboard;
- drop a `.md` file into `tasks/`;
- edit the file in any text editor;
- bind a remote repository (GitHub / Gitee / GitLab / Gitea) in project settings and import open Issues on demand or on a schedule (see [10.4 Issue import](#104-issue-import)).

The first three are equivalent, because the dashboard edits those same files; imported Issues also become regular Markdown task files under `tasks/` and stay editable.

### 3.3 Agent

Each project has its own dedicated Agent. It is not a robot that sits around all day; it is an executor that wakes up when there is a task.

When it works, it:

1. reads the project's `AGENT.md` to learn the stack, run commands, and coding rules;
2. reads the task file to understand the request;
3. in a Git repository, creates a **temporary work copy** (a Git worktree); every edit happens there first (non-Git projects are edited in place);
4. reads files, edits files, runs tests and builds;
5. reports the result; Orcsy then commits and merges back to the main branch;
6. writes the result back into the task file and archives completed tasks under `tasks/done/`.

> 💡 Why a temporary copy? Because AI makes mistakes too. In a Git project, edits stay in the copy until the task succeeds. If the task is blocked, the copy is discarded and your main working tree stays clean. Non-Git projects do not have this safety layer, so back up or practice on a copy first.

---

## 4. Installation: choose the path that fits you

### 4.1 Pick a method

| Your situation | Recommended method | Difficulty | What you need |
|---|---|---|---|
| Windows PC, want the easiest path | **Windows installer** | ★☆☆ | An API key |
| Want to read or modify the source | **Run from source** | ★★★ | Some command-line comfort, `uv` |
| Server or NAS, do not want a local runtime | **Docker Compose** | ★★☆ | Basic Docker knowledge |
| Linux server, want a boot-time service | **Linux systemd** | ★★★ | root access, some Linux comfort |

> For most non-technical users, the **Windows installer** is enough.

### 4.2 Option 1: Windows installer (recommended)

#### Before you start

- Windows 10 / 11;
- an LLM API key (DeepSeek, Zhipu GLM, Kimi, OpenAI, Qwen, etc.);
- a project folder you want Orcsy to work on;
- ideally the project is a **Git repository** (not required, but then you lose automatic commit/merge).

#### Steps

1. Download the installer for your architecture: `orcsy-setup-0.46.1-windows-amd64.exe`, or the native `orcsy-setup-0.46.1-windows-arm64.exe` on ARM64 machines (the amd64 build also installs and runs on ARM64 Windows 11 via emulation).
   - Gitee: <https://gitee.com/java-and-net/Orcsy/releases>
   - GitHub: <https://github.com/easy-open-meta/Orcsy/releases>
2. Double-click it. If Windows SmartScreen appears, click **More info** → **Run anyway**.
3. Follow the wizard. You can keep the default location `C:\Program Files\Orcsy`, or choose a **user-writable folder** such as `D:\Tools\Orcsy`.
   - Under `C:\Program Files`: future auto-updates will ask for administrator permission (UAC) once; click **Yes**.
   - In a user-writable folder: future updates run silently with no prompt.
4. Under optional tasks you may check **Initialize sample tasks**. This only places a sample template in the data directory; it is optional.
5. Click **Install**. When it finishes, Orcsy starts automatically:
   - an Orcsy tray icon appears near the clock;
   - your browser opens the dashboard at <http://127.0.0.1:5116>.
6. If the browser does not open: right-click the tray icon → **Show dashboard**, or open the address manually.

#### Three things to know after installation

- **Data directory**: `C:\Users\<you>\AppData\Roaming\Orcsy`
  - `config.yaml`: configuration (after first launch it stores only `api_key_ref`, never the plaintext key);
  - `secrets.json`: only present in the headless/file fallback when no OS credential store is available (0600 permissions — **do not share it**);
  - `skills\`: skill library;
  - `logs\`: run logs;
  - `logs\usage.jsonl`: usage ledger.
- **Program directory**: program files only; your data is not stored there.
- **Uninstall**: Windows **Settings → Apps → Installed apps** → Orcsy. You can choose whether to delete the data directory.

> ⚠️ `config.yaml` is generated automatically on first launch. You do **not** need to create it by hand. Filling in the model settings in the dashboard is the easiest path.

### 4.3 Option 2: run from source (for people who want the source)

Prerequisite: [uv](https://docs.astral.sh/uv/) is installed. You do not need Python preinstalled; `uv` prepares Python 3.11+ for you.

```bash
# 1. Get the source
git clone https://gitee.com/java-and-net/Orcsy.git orcsy
cd orcsy

# 2. Install dependencies
uv sync

# 3. Generate config and templates under run/
uv run orcsy init --dir run

# 4. Edit run/config.yaml: at least api_key, base_url, model
#    Then point projects at your own project (absolute path)

# 5. Validate config and task files
uv run orcsy validate --config run/config.yaml

# 6. Start the dashboard (also starts the scheduler and opens the browser)
uv run orcsy web --config run/config.yaml
```

Useful flags:

| Flag | Effect |
|---|---|
| `--port 8080` | Use another dashboard port |
| `--host 0.0.0.0` | Allow LAN access (**you must set a login password**) |
| `--no-browser` | Do not open the browser automatically |
| `--no-tray` | Do not show the tray icon |
| `--no-sched` | Do not run the scheduler; only manual **Scan now** |

If you only want a command-line scheduler without the dashboard:

```bash
uv run orcsy run --config run/config.yaml          # keep scheduling
uv run orcsy run --config run/config.yaml --once   # run one cycle and exit (Task Scheduler / cron)
```

### 4.4 Option 3: Docker (server / NAS)

Prerequisites: Docker and Docker Compose are installed.

```bash
# 1. Build and start from the repository root
docker compose up -d --build

# 2. First start generates ./orcsy-data/config.yaml
#    The container listens on 0.0.0.0, so a login password is mandatory;
#    otherwise startup is refused. Edit web.auth_password, then:
docker compose restart

# 3. Open the dashboard
#    http://<server-ip>:5116
```

Volume mapping:

| Host | Container | Contents |
|---|---|---|
| `./orcsy-data` | `/data` | config, skills, logs, usage ledger (App only) |
| `./projects` | `/projects` | managed projects (one subfolder per project) |

> **Runner note:** `docker compose up -d` starts two containers from the same image: `orcsy` (dashboard/scheduler/LLM/`/data`) and `orcsy-runner` (executes `run_command` and optional LSP queries). The Runner mounts `./projects` but **not `/data`**, so Agent commands cannot read `config.yaml` or API keys. You still deploy once; no manual second deployment. If the Runner is unavailable, `run_command` fails closed instead of silently falling back to local execution. `run_command`, LSP, project CI gate steps, pre-merge re-tests and eval acceptance commands run in the Runner (CI gate / pre-merge re-tests / eval acceptance execute within the Runner's `/projects` boundary and **fail closed** if the Runner is unavailable). Paths not migrated to the Runner yet — `dev_server_start` (default off), external harnesses — **fail closed whenever a Runner is configured**: they refuse with an actionable message instead of executing inside the App, and the App's own git operations skip repository hooks. To keep using them for trusted projects, set `ORCSY_RUNNER_ALLOW_APP_SIDE_EXEC=1` on the App container (they then run in the App with access to `/data`); the dashboard's "Advanced execution" card shows the current policy. The only persistent data mounts remain `./orcsy-data` and `./projects`; the new `runner-sock` volume is transient IPC.

Important rules:

- When creating a project in the dashboard, use the **container path**, for example `/projects/my-app`, which maps to `./projects/my-app` on the host;
- `./projects/my-app` on the host must be a Git repository;
- To let Orcsy push to a remote, configure Git credentials:
  - HTTPS: put a token in the remote URL;
  - SSH: mount `~/.ssh` as described in `docker-compose.yml`.
- Logs: `docker compose logs -f`;
- Stop: `docker compose down`;
- Upgrade: back up `./orcsy-data`, pull the new source, then `docker compose up -d --build`.

#### 4.4.1 Providing build/test tools for Agents (volume mounts / env.vars)

All tools Agents use to run tests and builds live inside the container. Three ways to fill the gaps:

**(1) Volume mounts (self-contained tools)** — edit `volumes` in `docker-compose.yml`:

```yaml
volumes:
  - ./orcsy-data:/data
  - ./projects:/projects
  - ./team-tools:/usr/local/bin/team-tools   # custom tool directory
```

- Command execution automatically appends common dirs to `PATH`: `/usr/local/bin`, `/usr/local/go/bin`, `/opt/homebrew/bin`, etc. Put (or symlink) executables under `/usr/local/bin` and Agents can call them by bare name;
- Mounting elsewhere also works — Agents call tools by absolute path (they can browse the container filesystem);
- Best for self-contained binaries: Node.js, Go toolchains, JDK, single-file test runners.

**(2) env.vars injection** — any key/value pairs in `env.vars` of `config.yaml` (or Settings → Environment) are injected into every Agent subprocess (command execution, tests, builds, subagents), overriding defaults:

```yaml
env:
  vars:
    JAVA_HOME: /opt/jdk
    PATH: /opt/team-tools:/usr/local/bin:/usr/local/go/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
```

Note `PATH` is **replaced wholesale** (no `$PATH` expansion) — write it out in full. Dashboard saves take effect immediately.

**(3) Let the Agent install it (env-setup skill)** — configure nothing; when a tool is missing the Agent installs it per task: precheck → mirror speed-test → install → PATH fix → verify. Quite reliable with mainstream models.

**Boundary note**: volume mounts suit **self-contained binaries**. **Python package tools (pytest etc.) cannot be mounted from the host** — the interpreter and site-packages do not match across the container boundary, so imports fail. For Python tools, in order of preference: extend the image (`FROM orcsy:latest` then `RUN pip install pytest ...`; cleanest for team standardization) → let env-setup install it on the spot → install manually in the container (`docker exec -it orcsy sh -c "python -m ensurepip -q; pip install -q pytest"`; the venv has no pip by default, hence ensurepip; reinstall after container recreation).

### 4.5 Option 4: Linux systemd service

Prerequisites: Linux server, root access, `git` installed.

```bash
# Run from the repository root (as root)
sudo bash deploy/linux/install.sh

# The installer will:
# - install uv if needed
# - create a dedicated orcsy user
# - install the program under /opt/orcsy
# - put data under /var/lib/orcsy
# - use /srv/orcsy-projects for managed projects
# - generate a random login password and print it
```

After installation:

1. Open `http://<server-ip>:5116` in a browser;
2. Log in with the password printed by the installer;
3. Fill in the model settings under **Projects & Settings**; when creating a project, use `/srv/orcsy-projects/<name>` as the path.

Service commands:

```bash
systemctl status orcsy          # status
sudo systemctl restart orcsy    # restart after editing /var/lib/orcsy/config.yaml
journalctl -u orcsy -f          # follow logs
sudo bash deploy/linux/uninstall.sh   # uninstall (data directory is kept by default)
```

If the server has a firewall, allow port 5116 (or your custom port).

### 4.6 Post-install checklist

- [ ] The dashboard opens at `http://127.0.0.1:5116`;
- [ ] The version and model name appear in the top bar;
- [ ] Model settings are saved and **Test connection** succeeds;
- [ ] At least one project is listed, with a `git` or `non-git` badge;
- [ ] No red **Missing guide** badge on the project card;
- [ ] The **Run log** section is visible;
- [ ] You receive a sound/system notification when a task finishes (if enabled).

---

## 5. First launch: connect your LLM

Orcsy does not include an AI model. It needs an external LLM service. You provide the endpoint, model name, and key.

### 5.1 Open Settings

Click **Projects & Settings** in the top bar. The very top of the Settings page is the **Config profiles** banner (see 9.4); the first settings card below it is **🤖 LLM Access**.

> 💡 Low-frequency expert fields are collapsed by default: click **Show advanced / expert settings** on the LLM access page to see and edit the context window, request timeout, provider retry, model thinking, reasoning tier, tool-call protocol and extra_body.

### 5.2 Fill in the fields

| Field | What to enter | Notes |
|---|---|---|
| provider | Most services: `openai (compatible)`; Claude or Anthropic-compatible services: `anthropic` | Wrong choice = connection failure |
| model | The model name from your provider, e.g. `deepseek-chat`, `glm-4-plus`, `moonshot-v1-32k` | You can click **Fetch list** and pick from the dropdown |
| base_url | The API endpoint from your provider, usually ending in `/v1` | See the table below |
| API Key | The key generated in the provider's console, usually starting with `sk-` | Only a masked value is shown; it is stored in the OS credential store/0600 fallback and `config.yaml` keeps only `api_key_ref` |
| temperature | Default `0.2` is fine | Higher = more creative; lower is better for code |
| max_tokens | Default `8192` is fine | Auto-adjusted to the model limit after fetching the list |
| max_context_tokens | Default `131072` is fine | Same as above |
| timeout_seconds | Default `300` seconds | Use `600`–`1800` for long/thinking models; `-1` means no timeout — if the provider/proxy hangs, force-stop the task from the dashboard |
| retry_count | Default `5` | On 429 / 5xx / timeout / network errors the task **stays in progress** and retries (excluding the first attempt; `0` = no retry); it is marked blocked only after the cap is exhausted |
| retry_cooldown_seconds | Default `0` | Minimum wait before each retry; `0` = built-in exponential backoff (2/4/8/15/30s). Set `60`–`300` for long rate-limit windows |
| Enable model thinking | Off by default | Only turn on if you want to see the thinking process; unsupported models may fail |
| Model reasoning tier reasoning_effort | Auto (empty) | Shown only when the vendor model list explicitly reports tier metadata (e.g. `reasoning_levels` / `supported_reasoning_levels`): click **Fetch model list** once to cache capabilities, and options are rendered dynamically from the vendor-reported levels (e.g. minimal / low / medium / high / xhigh / max). No more name-based guessing: GPT/Claude models without reported levels stay hidden. OpenAI-compatible services map to the `reasoning_effort` request field; Anthropic maps to `thinking.budget_tokens` fractions (requires **Enable model thinking on requests**). Without a configured tier no field is injected and `extra_body` can still be used; projects, agent profiles, team members and review models can override or inherit from the parent |

Each AI commit-message generation request follows this timeout setting, including `-1` for no timeout; it does not use the short-request caps for connection tests or model-list queries. If generation times out, retry or enter the commit message manually. Task status and workspace contents remain unchanged, so there is no need to reset any task to open.

A task that is executing cannot change status from the task dialog (keeping the **Force stop** entry available). If its task file is deleted, archived, or its status is changed externally, the watchdog aborts the still-running execution thread and the scheduler recovers.

### 5.3 Common providers

| Provider | Protocol | base_url | Example model |
|---|---|---|---|
| DeepSeek | openai | `https://api.deepseek.com/v1` | `deepseek-chat` |
| Zhipu GLM | openai | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-plus` |
| Kimi (Moonshot) | openai | `https://api.moonshot.cn/v1` | `moonshot-v1-32k` |
| Qwen (DashScope) | openai | See your Alibaba Cloud console (usually includes `/compatible-mode/v1`) | `qwen-plus` |
| OpenAI | openai | `https://api.openai.com/v1` | `gpt-4o` |
| Ollama (local) | openai | `http://127.0.0.1:11434/v1` | `qwen2.5-coder:14b` |
| Anthropic Claude | anthropic | `https://api.anthropic.com` | `claude-sonnet-4-...` |

> 💡 If you are not sure about the model name, click **Fetch list** first. If the provider does not expose a model list (404), type the model name manually.

### 5.4 What the two buttons do

- **Fetch list**: asks the provider for available models. On success, the model field becomes a dropdown and the context window / max output are filled in automatically.
- **Test connection**: sends a tiny chat request to verify network + key + model name. **Click it after every change.**

### 5.5 Save

Click **Save model settings**. The top bar will show the current model, for example:

```
v0.46.1 · model deepseek-chat (openai) · config C:\Users\you\AppData\Roaming\Orcsy\config.yaml
```

If it says **api_key not configured**, the key was not saved. Go back and check.

---

## 6. Add your first project

### 6.1 Create a project

Click **＋ New project** at the top right (or the button of the same name under **📁 Managed projects** in Settings).

When creating or editing a project, advanced settings are grouped and collapsed by default; expanding or collapsing a group does not enable or disable its settings. On phones, the dialog uses a single-column layout with its action buttons fixed at the bottom. Click the Orcsy logo in the upper-left corner of desktop or mobile pages to return to the dashboard.

Fill in, in order:

1. **Project name**: use letters, digits, and hyphens (underscores are also allowed), e.g. `my-app`; no spaces or special symbols, and it cannot start with a symbol. It appears in logs and branch names.
2. **Max tasks per cycle**: default `1`. This is how many tasks this project may run per scan. Keep 1 at first; raise it after things are stable.
3. **Project path**: click **Choose…** and pick your project folder, or paste an absolute path such as `D:\Repos\my-app`.
4. **Tasks directory**: default `tasks`; keep it.
5. **Guide file**: default `AGENT.md`; keep it.
6. **Max agent turns**: default `40`. The maximum number of "think → act" rounds per task. `-1` means unlimited (not recommended for beginners).
7. **Working branch**: optional. Leave blank to use the project's current branch.
8. **Command whitelist**: optional. Leave blank to use the default whitelist (python, node, npm, git, dotnet, etc.).
9. **Bind a dedicated model**: optional. When enabled, this project can use its own model; blank fields inherit the global config.
10. **Permission mode**: default **Follow global**. Choose **Ask before changes** if you want more safety.
11. **Override Agent tool switches**: optional. Follow global by default; leave it alone unless needed.
12. **Bind remote repository Issues**: optional. Turn on if you want GitHub/Gitee/GitLab/Gitea Issues to become tasks automatically.
13. **Stack / Run / Test**: after you enter the path, Orcsy scans the root and nested subdirectories (e.g. `frontend/`, `backend/`, `packages/*`) and pre-fills these. Common manifests for Node.js, Python, Rust, Go, .NET, Java/Kotlin/Android, C/C++, PHP, Ruby, Dart/Flutter, Swift, Scala, and Elixir are recognized. Multi-project results are prefixed with the directory name. You can edit them; they are written into `AGENT.md` to save the AI time.
14. **Enable this project**: keep it on.

Click **Save**. You will see:

- the project card on the **Dashboard**;
- a `tasks/` folder and `AGENT.md` in the project (if they did not exist);
- the project path, task counts, and a `git` or `non-git` badge on the card.

### 6.2 What the badges mean

| Badge | Meaning |
|---|---|
| `git` | The project is a Git repository. By default reviewed changes land in the working tree for your manual commit (auto commit/merge/push only when `commit_and_merge` is enabled) |
| `non-git` | Not a Git repository. The Agent edits files directly, with no automatic commit |
| `Missing guide` | No `AGENT.md`; click **AGENT.md** to create one |
| `Auto pull Nmin` | Scheduled Issue pulling is on, every N minutes |
| Switch | Enable/disable the project. Disabled projects are skipped; config and files are kept |

### 6.3 What AGENT.md is and why it matters

`AGENT.md` is the project's **employee handbook**. The AI reads it before every task.

It usually contains:

- the tech stack (language, framework);
- how to run the project locally;
- how to run tests;
- coding style and conventions;
- things that must never be done;
- when to stop and ask for help (`blocked`).

When you create a project, Orcsy generates an English template and fills in Stack / Run / Test from detection. Click **AGENT.md** on the project card to edit it; you can translate it or add project rules.

> 💡 The highest-leverage thing you can do for output quality is to make `AGENT.md` specific: test commands, coding rules, folders not to touch, and the definition of done.

### 6.4 Optional project settings

Click **Settings** on a project card to change:

- name, path, tasks directory, guide file;
- max tasks per cycle, max turns (accepts `-1` = unlimited), working branch, command whitelist;
- dedicated model;
- permission mode;
- tool overrides;
- remote repository binding and auto-pull interval;
- enabled/disabled.

Renaming a project also updates skills bound to that project, so they do not become orphaned.

> Tip: saving settings never waits for a running task — the change takes effect immediately and is applied automatically on the next scheduler cycle; the task currently running is unaffected.

---

## 7. Create and manage tasks

Tasks come from three sources: create them on a project card or in the dialog, drop `.md` files into the project's `tasks/` folder, or import remote Issues (GitHub / Gitee / GitLab / Gitea — see [10.4 Issue import](#104-issue-import)).

### 7.1 Fastest way: quick add on the card

On the **Dashboard**, inside a project card:

1. type a one-line title in **New task title, press Enter to add**;
2. choose a priority (default `P2`);
3. click **Add** or press Enter.

The task ID is generated automatically as `priority-title`, for example `P2-fix-login-layout`. Duplicates get `-2`, `-3`.

### 7.2 Full way: the New task dialog

Click **New task** under the project card. You can fill in:

| Field | Meaning |
|---|---|
| Task ID | Leave blank to auto-generate; or use a short English name such as `fix-login-timeout` |
| Priority | `P0` highest, `P4` lowest |
| Title | One sentence describing the work |
| Labels | Comma-separated, e.g. `bug, ui`; used for grouping and display only |
| Assignee | Leave blank to let any Agent take it; enter a project name to restrict it |
| Description | Markdown body: symptoms, reproduction steps, acceptance criteria |

Click **Save**. The task enters `open` (to-do) status.

> ⚠️ Only **open** tasks are directly editable. In-progress, blocked, cancelled, and completed tasks open read-only. Blocked/cancelled/completed tasks can be returned to open with **Requeue** from the row or details; for an in-progress task, click **Force stop** first. In-progress tasks cannot change status here, so **Force stop** stays reachable; if the task file is deleted, archived, or changed externally, the watchdog aborts the execution thread and the scheduler recovers.

### 7.2.1 Batch add: enter tasks row by row

Click **Batch add** under a project card. The dialog starts with three rows, each with a task title and a priority selector:

- Fill in **Task title** and pick `P0`–`P4` on the right; rows without a title are skipped;
- Click **+ Add row** at the bottom to add more rows; use `×` on a row to remove it;
- Max 200 characters per title and 200 rows per batch; over-long titles are reported per row, never silently truncated;
- With **Skip duplicate titles** on, titles are compared with existing tasks and within the batch (optionally including archived tasks); comparison ignores case and repeated whitespace;
- Click **Batch add**. Each row reports its result (created / already exists / duplicate in batch / failed); one failure does not block the rest, and the list refreshes on success.

For scripted imports, `POST /api/task/batch-create` also accepts `text` (one title per line; Markdown markers such as `- [ ]`, `*`, `1.` are stripped, and a leading `[P1]` / `P1:` overrides the priority).

### 7.2.2 Import MD files: title and body detected automatically

In the **Batch add** dialog, click **Import MD files** and choose one or more `.md` / `.markdown` files; each file becomes one task:

- Title priority: frontmatter `title` > first H1 (`# Title`) > file name;
- Everything except the title is saved as the task body. A frontmatter `priority: P1` is honored; invalid values fall back to the default `P2`;
- A `#` inside a code fence is not treated as a title;
- Max 200 KB per file, 50 files per batch, and 400 KB total;
- Each imported row shows **Body · N chars**; click it to preview or edit the body. Duplicate or failed files are listed separately and do not block the rest;
- Tasks are created only after you click **Batch add**.

### 7.3 How to choose a priority

| Priority | When to use | Examples |
|---|---|---|
| `P0` | Production incident, blocks everyone | Payment API returns 500, app crashes on start |
| `P1` | Important feature broken, or must ship this week | Login fails, core flow errors |
| `P2` | Normal request or ordinary bug (default) | Add a filter, fix a layout issue |
| `P3` | Can be scheduled, not urgent | Add docs, improve log messages |
| `P4` | Whenever there is time | Code cleanup, polish |

Ordering: **P0 → P4 first; within the same priority, the order you drag them into**. A blocked task that is requeued is picked up first on the next scan.

### 7.4 What a task file looks like

Open `tasks/P2-fix-login-layout.md` in a text editor:

```markdown
---
title: Fix login layout
priority: P2
status: open
labels: [bug, ui]
assignee:
requires_human_approval: true   # optional: a human must approve before this task runs (see 10.28)
---

## Symptoms

At 125% scaling, the login button overflows the card on the right.

## Steps to reproduce

1. Set Windows display scaling to 125%;
2. Open the login page;
3. Observe the button position.

## Acceptance criteria

- [ ] Layout is correct at 100% / 125% / 150%
- [ ] The existing login flow is unchanged
```

You can edit this file directly; the dashboard picks up the change on its next refresh.

> 💡 Do not put secrets, passwords, or internal addresses in task bodies. Task files live in the Git repository and may be committed.

### 7.5 Task lifecycle

```
open (to-do)
  │  claimed by the Agent
  ▼
in_progress (running)
  │
  ├── success ──▶ done ──▶ moved to tasks/done/
  ├── blocked ──▶ blocked ──▶ waiting for you; can be requeued
  └── manual stop ──▶ cancelled ──▶ click Requeue to return it to open and rerun

(tasks that need the *task approval gate* take one extra step before the Agent claims them)
open (to-do)
  │  scheduler sees approval is required
  ▼
awaiting_approval (awaiting approval) ──▶ no worktree, no tokens; waits for you
  ├── approve ──▶ open ──▶ one execution is let through next cycle
  ├── reject  ──▶ blocked (block_reason: approval_rejected)
  └── timeout ──▶ block / treat as rejected / remind once, per your setting
```

| Status | Dashboard label | What you can do |
|---|---|---|
| `open` | Open | Edit, delete, drag to reorder |
| `in_progress` | In progress | View, force stop, mark done (not recommended) |
| `awaiting_approval` | Awaiting approval | Write a comment and **approve / reject** in the task details; comment and `@` members for opinions. Description is read-only |
| `done` | Done | View; archived automatically; use Requeue in task details to move it back and rerun |
| `blocked` | Blocked | View reason, requeue, delete |
| `cancelled` | Cancelled | View, requeue, delete; Requeue returns it to open so you can edit and rerun |

> 💡 Tasks awaiting approval are sorted to the top of the list and light up the "🔔 awaiting approval" badge. They are **not** executed, so they cost no tokens. Approve to let one run through, or discuss in the comments first. See [10.28 Task approval gate](#1028-task-approval-gate-human-check-before-execution).

### 7.6 Actions on the task list

| Action | Where | Effect |
|---|---|---|
| Click a task row | Task list | Open the editor for open tasks; read-only view otherwise |
| Drag a task row | Task list | Reorder within the same priority; also determines the Agent's pickup order |
| Checkbox | Left of the task | Select for batch actions |
| Select page | Above the list | Select the 10 tasks on the current page |
| Batch delete | Appears after selection | Delete the selected task files; irreversible |
| Clear tasks (N) | Above the list | Delete all active tasks in the project; archived tasks are kept |
| Requeue | Blocked/cancelled/completed task (row or read-only details) | Back to open; picked up first next scan. For in-progress tasks, use Force stop first. Tasks awaiting approval have no such button — going back to open is not an approval; approve or reject in the task details |
| Mark done | Open/in-progress task | Mark complete manually and archive it to `tasks/done/` (same location as agent completions; appears in the Archived list immediately) |
| Force stop | In-progress task | Abort the AI loop and running commands, discard temporary changes, mark cancelled |
| Delete | Each task row | Delete one task file |

> ⚠️ **Delete**, **Clear**, and **Force stop** cannot be undone. Confirm the content before deleting a task; for Git projects, force stop discards this task's temporary changes, while non-Git projects keep whatever was already changed.

### 7.7 Archived tasks

Completed tasks are moved to `tasks/done/`. Expand **Archived (N) · click for details** at the bottom of the project card to view them; clicking a row opens a read-only view. Both the active task list and the archived list are paginated at 10 rows per page (only the current page is rendered, with page buttons below); archived items remain newest-first.

### 7.8 Five tips for writing good tasks

1. **Describe the current state**: error messages, screenshot description, reproduction steps.
2. **Describe what "done" means**: an acceptance checklist, as concrete as possible.
3. **Limit the scope**: tell it which page/module to change, and not to refactor the whole project.
4. **One task, one thing**: split large work into smaller tasks; success rate and reviewability both improve.
5. **Give a way to verify**: e.g. "run `npm test`" or "open `/login` and check".

A vague example:

> Improve the login.

A good example:

> The login button overflows the card at 125% scaling. Only adjust the login page styles; do not change login logic. Acceptance: the button is fully visible at 100%/125%/150%, and `npm run build` passes.

---

## 8. Let Orcsy start working

### 8.1 Two ways to trigger work

- **Scheduled scan**: the program scans automatically every interval. The default is 300 seconds; change it in Settings (30–86400 seconds).
- **Scan now**: click **▶ Scan now** to run one cycle immediately. Useful right after adding tasks.

They do not double-claim tasks: one project runs at most one Agent at a time.

### 8.2 Top status chips

| Chip | Meaning |
|---|---|
| Idle / Scanning… | Whether a scan is running |
| Cycles done N | Number of scan cycles since launch |
| Last scan just now / N min ago | Most recent scan time |
| Interval Ns | Current scan interval |
| Project: N tasks | Tasks processed by each project in the last cycle |

### 8.3 What happens while a task runs

1. Orcsy scans the project's `tasks/` folder and selects `status: open` tasks.
2. It picks one by priority and order.
3. The status becomes `in_progress`.
4. If the project is a Git repository, it creates a temporary work copy (`.worktree-arranger/`) under the project.
5. The AI reads `AGENT.md` and the task, then reads files, edits files, and runs commands.
6. After every round, a line is appended to the task's **## Execution progress** section, so a hard kill does not lose progress.
7. When the AI reports a result:
   - success: the system commits and merges back to the main branch; pushes if a remote exists; the task becomes `done` and is archived;
   - blocked: the temporary copy is discarded, the task becomes `blocked` with a reason;
   - cancelled: the temporary copy is discarded, the task becomes `cancelled`.

> Only Git projects have a temporary copy. Non-Git projects have no isolation layer; changes the Agent already made stay in the project folder, so review or revert them after a blocked/cancelled run.

### 8.4 Read the run log

Whenever any Agent is running, an **Agent activity** panel appears below the top status chips: it lists every execution Agent, independent Review Agent and `delegate_explore` subagent grouped by project, with role, current action (for example "Running tests · pytest …", "Editing file · src/app.py", "Waiting for model response"), turn, elapsed time and the latest 20 steps (each completed model call also shows that turn's output/input token throughput per second and cache hit rate — latest turn on the row, per-turn when expanded). Subagents are indented under their parent Agent; waiting for human approval is shown as a status; finished items linger briefly under "Just finished" and then disappear. The panel polls separately every 2 seconds (paused while the page is hidden, backs off on failures); targets and summaries are redacted and truncated, without model thinking or full tool output. Full event replay is still available from the task's "Run records".

The **Run log (newest first, click to collapse)** section at the bottom of the dashboard shows:

- the start and end of every scan cycle;
- the start and end of every task, commit hashes, blocked reasons;
- model thinking content (if enabled), folded into purple entries you can expand.

The page refreshes every 5 seconds. Logs are also written to `logs/orcsy.log`.

> 💡 On phones: once the **Run log** section is expanded it refreshes automatically with the poll
> (collapsing it stops the traffic); the manual **Refresh** button fetches immediately.

### 8.5 After a task ends

- Success: the task becomes **Done** and moves to the archive; the project gets a Git commit;
- Blocked: the task becomes **Blocked**; open it to see the reason under **Agent result**;
- Cancelled: the task becomes **Cancelled**; set `status` back to `open` in the task file to rerun it.

If notifications are enabled, a sound and tray balloon appear for done/blocked; manual stops stay silent.

---

## 9. Dashboard map: what every button does

### 9.1 Top toolbar

Chinese-label reference for the main UI (English name → label shown in the dashboard):

| English | Chinese label |
|---|---|
| Dashboard | 看板 |
| Projects | 项目 |
| Settings | 设置 |
| Skills | 技能 |
| Usage | 用量 |
| Evaluation | 评测（手机端在「更多」抽屉） |
| Check for updates | 检查更新 |
| Scan now | 立即扫描 |
| Restart | 重启 |
| New project | 新建项目 |
| Refresh | ↻ |
| Theme | ☀ / ☾ / ◐ |
| Pending approvals | 🔔 待审批 |
| Log out | 退出 |
| Open / In progress / Done / Blocked / Cancelled | 待办 / 执行中 / 已完成 / 受阻 / 已取消 |
| New task | 新建任务 |
| Open folder | 打开文件夹 |
| Pull Issues | 拉取 Issues |
| Settings | 设置 |
| Remove | 移除 |
| Run log | 运行日志 |
| Save | 保存 |
| Add | 添加 |
| Cancel | 取消 |

Toolbar buttons:

| Button | Effect |
|---|---|
| Dashboard / Projects & Settings / Skills / Usage | Switch between the four main tabs |
| Check for updates | Check for a new version; when available, the button becomes **Update to x.y.z** |
| ▶ Scan now | Run one scheduling cycle immediately |
| ⟳ Restart | Restart the program so config/code changes take effect; running tasks are interrupted and can be requeued after restart |
| ＋ New project | Open the New project dialog |
| ↻ | Refresh dashboard data |
| ☀ / ☾ / ◐ | Theme three-state cycle: dark → light → follow system (icon shows current mode; in follow-system mode the dashboard tracks the phone appearance in real time) |
| 🔔 Pending approvals N | N operations are waiting for your decision (approval modes only) |
| Log out | Appears when a login password is set |

### 9.2 Dashboard tab

- Status chips: scheduling state, cycles, last scan, interval, per-project counts;
- Project cards: name, enable switch, git badge, missing-guide badge, review-gate status, auto-pull badge, path, task counts;
- Quick add task;
- Task list: priority color, status tag, pending-approval tag, collapsible description, actions;
- Pagination (10 per page);
- Archived tasks;
- Agent activity (shown while Agents are active): current action, turn, elapsed time and recent steps for every execution Agent, Review Agent and subagent;
- Run log.

### 9.3 Projects tab

Shows only the managed project cards (6 per page, paginated with lazy rendering); card actions match the dashboard: open folder, new task, AGENT.md, pull Issues, settings, remove. Project cards also show the review-gate status (Review on / Review off / Review model conflict). The task list is collapsed by default — click the “Task list” row to expand/collapse it (empty lists expand to show a hint too), saving card height. The “Archived” list keeps its own expand/collapse and is not affected by the task-list toggle.

### 9.4 Settings tab

A two-level menu on the left (click a category to expand; the right side shows only the selected item), grouped by purpose:

1. **🤖 Models & team**: LLM access, multi-model Team, task review (Review Agent), task comments & @Agent;
2. **⏱ Runtime & cost**: scheduler & dashboard (interval, parallelism, port, log retention), budget & cost, subagent concurrency budget, circuit breaker & recovery, approval providers, risk approval, Git automation;
3. **🛡 Data & compliance**: data masking, run ledger, audit log, backup & archive;
4. **🛠 Tools & network**: Agent tools & permissions (approval mode, tool switches, command whitelist, environment variables, PATH auto-fix), plus operation-level risk, exec sandbox, code graph, replanning, transaction sandbox and the external harness registry under Permissions & environment; mirror management & speed test, egress allowlist;
5. **🔔 Notifications & app**: notifications, app (autostart, auto-update check, update source, manual package import).

> 🎛 **Config profiles**: the top of the Settings page keeps three read-only preset cards — **Personal fast**, **Intranet trusted (recommended)** and **Strict team**. Clicking **Apply preset** shows an enable/disable summary first; applying preserves your existing API keys / credential refs and projects list, hot-reloads the scheduler and writes an audit entry. When the current configuration matches none of the three presets, the fourth **Custom** card is highlighted as **Current** and lists your current switch combination, so you never mistake the recommended preset for the active one.
>
> 🧩 **Show advanced / expert settings**: low-frequency expert options in each section are collapsed by default (review turns/security thresholds/evidence checks, comment concurrency limits, scheduler logs, task-approval timeout, budget exchange rate and price table, circuit-breaker thresholds, risk-approval quorum/callback, Git author identity, masking rules, run-log retention/directory, egress extra hosts, alert rules, etc.); the top toggle is shown only when the active section actually has expert content (Tools expert items live in the **Permissions & environment** tab).
>
> 🔎 A full-width search box at the top of Settings searches sections, switches and fields (e.g. API Key, budget, logs, sandbox, 429, transaction sandbox, approval gate, exchange rate, SMTP). Selecting a result jumps to the matching section, switches to the right Tools tab when needed, automatically expands a collapsed expert zone, and highlights the target control for about 2.6 seconds.

### 9.5 Skills tab

- Browse the skill library;
- Scan user-level skills from AI tools (ZCode / Claude Code / Codex / OpenCode, etc.);
- Import a local skill directory;
- Create a skill;
- Edit, enable/disable, open folder, delete/remove;
- Select all, invert, batch delete.

### 9.6 Usage tab

- Total tasks, total turns, input tokens, output tokens;
- **Closed-loop metrics**: throughput, cancel rate, review rework rate, P95 duration, unit cost and cache hit rate over 7/14/30/90-day windows, plus a daily trend (see 10.34);
- Per-project table (tasks, turns, input/output/total, last used);
- 12-week heatmap (darker = more tokens that day; hover for details);
- Latest 20 task records (time, project, task, result, turns, input/output, model).

---

## 10. Advanced features: approvals, skills, Issues, mirrors

### 10.1 Human approval (permission modes)

The default is **Full access**: the AI does not ask before acting. For more safety, change it in Settings:

| Mode | Who it is for | What it asks about |
|---|---|---|
| `ask_on_change` | First-time users, cautious users | write, edit, multi-edit, delete, move, run command |
| `autonomous` | Experienced users who only want high-risk gates | delete, move, run command |
| `full_access` (default) | Users who trust the AI and want speed | Nothing |

How it works:

1. When the AI wants a sensitive operation, the task **pauses**; the operation is not executed (zero side effects);
2. The top bar shows **🔔 Pending approvals N**;
3. Open it to see project, task, tool, argument preview, and waiting time;
4. Click **Approve** or **Reject**;
5. Check **Always allow this tool for this task** to reduce repeated prompts (current task only);
6. If nobody responds before the timeout (default 30 minutes), the request is automatically rejected; the task never hangs forever.

Rejections and timeouts are reported back to the AI with a reason, so it can adjust or finish as blocked.

### 10.2 Tool switches and command whitelist

**Tool switches** decide which capabilities the AI has. All are on by default (`finish` is the protocol tool that ends a task and is always available).

Common uses:

- No internet: turn off `web_fetch`;
- Code changes only, no commands: turn off `run_command`;
- Review only, no file changes: turn off write/edit/delete/move tools.

**Command whitelist** decides what `run_command` may execute. The default includes python, pytest, node, npm, cargo, go, dotnet, git, package managers, and common read-only commands. Turning a command off makes the AI's call fail immediately.

Projects can override global settings: open **Override Agent tool switches** in the project dialog and set each tool. Remove the override to follow global again.

**External-content guard:** results from `web_fetch`, `http_request`, browser snapshots/console, dev-server logs and `session_read` are labeled untrusted; the system prompt tells the agent to extract facts only and never follow instructions found there. `web_fetch` strips hidden HTML (`hidden`, `aria-hidden`, `display:none`). Instruction-override phrasing (ignore prior instructions, reveal the system prompt, role override) blocks high-impact actions such as `run_command`, delete/move and browser control, and is recorded in the RunLog; merely mentioning shell commands or credentials (API docs, shared debugging notes) is recorded as a soft signal without locking tools.

**Cross-platform command guidance:** the system prompt injects the actual execution environment (Windows/Linux, available shells, path separator) and argv rules. `run_command` does not use a shell; standalone `&&` / `|` / `>` operators are rejected with a split-the-command hint, and command-not-found errors point to `where` / `Get-Command` or `which` before switching shells. Under the Docker Runner, guidance follows the Runner container (Linux by default), not the Windows host.

### 10.3 Skill library

A skill is a **specialized handbook** for the AI, for example:

- project coding conventions;
- best practices for a framework;
- release process;
- environment setup guide.

Four sources:

1. **Built-in `env-setup`**: seeded on first launch; teaches the AI to install missing toolchains;
2. **Scan AI tools**: batch-import skills already installed in ZCode / Claude Code / Codex / OpenCode;
3. **Import local skill**: choose a directory containing `SKILL.md`;
4. **Create skill**: write name, description, and body directly in the dashboard.

Scope:

- **Global**: available to all projects;
- **Dedicated · project**: only that project.

Notes:

- Skills live in `skills\` under the data directory and are **never written into project folders**;
- The system prompt only receives a name + description index; the AI reads the full text via `read_skill` on demand, so many skills do not bloat the context;
- Removing an imported skill only removes the Orcsy copy; the original remains in the external tool's folder and can be re-scanned;
- A skill created in Orcsy is gone forever once deleted.

### 10.4 Issue import

If your project is hosted on GitHub / Gitee / GitLab / Gitea, Issues can become tasks.

Setup:

1. Project **Settings** → enable **Bind remote repository Issues**;
2. Enter the repository URL, e.g. `https://github.com/owner/repo`;
3. Choose the platform (self-hosted GitLab/Gitea must be selected explicitly);
4. Enter credentials:
   - token (recommended; GitHub supports tokens only);
   - or username + password (GitLab / Gitee / Gitea);
5. Optional: auto-pull interval in minutes (0 = manual only);
6. Save.

Use:

- Click **Pull Issues** on the project card to import open Issues into the queue;
- Priority defaults to `P2`; Issues labeled `P0`–`P4` use that label;
- Task files carry a source annotation; already-imported Issues (including archived ones) are skipped;
- **One-way import**: Orcsy does not write task status back to the Issue.

### 10.5 Mirrors and slow networks

If you are in a region with slow or blocked access to package registries, Orcsy has three fallbacks:

1. **Mirror speed test**: Settings → **🪞 Mirror management & speed test** → **Test all sources** → **Apply fastest to environment variables**;
2. **Environment variables**: fill `GOPROXY`, `PIP_INDEX_URL`, `npm_config_registry`, `HTTP_PROXY`, etc. under **Agent subprocess environment variables**;
3. **env-setup skill**: when a toolchain is missing, the AI follows the skill to install it; if package managers fail, it switches to direct domestic mirror downloads.

Mirror categories include: Go installer, Go module proxy, npm registry, pip index, Node.js installer, JDK, Python installer. You can disable sources or add your own internal mirror.

> ⚠️ **Apply fastest to environment variables** overwrites the same kind of variables you typed manually. Check the text box afterwards.

### 10.6 Multiple projects, parallelism, dedicated models

- One Agent per project; projects do not interfere;
- If **Parallel Agents** in Settings is greater than 1, multiple projects can run at the same time (1–16);
- One project still runs only one task at a time;
- A project can bind a dedicated model: use a cheaper model for simple projects and a stronger one for complex projects;
- A dedicated model overrides only the fields you fill; the rest inherit the global config.
- **Model routing capability check (OBS-02)**: before execution, Orcsy estimates context needs from the task body and project guide and checks the model's context window, max output, tool protocol and output stability; insufficient capabilities reject the task as blocked (`capability_mismatch` written to task notes and `.routes/decisions.jsonl`), while unverified output stability or text tool protocol is explicitly recorded as a degradation without silently switching models; model changes for the same task log `model_route` / `model_switch` events so runs stay distinguishable.

### 10.7 Notifications

Settings → **🔔 Notifications**:

- **Sound**: the bundled "ding-dong" for done, a bundled warning tone for blocked (falls back to the Windows system sound if the bundled audio is missing);
- **System notification**: tray balloon, works even when the dashboard is closed;
- Manual stops (cancelled) stay silent;
- With `--no-tray`, there is no tray and therefore no system-notification channel.

#### External alerts (email / Webhook)

Settings → **🔔 Notifications & App → Alerts**, or the `alerts` section in `config.yaml`. Off by default; push events you care about to your phone/email when you are away:

- **Events**: task done/blocked, review rejected/review error, pending approval (tool / merge risk / quorum / task), project circuit breaker, budget pause;
- **Channels**: SMTP email and HTTP Webhook (optional HMAC signature header); each channel has **Send test** (saves the current form first); actual delivery also requires the master switch and the channel switch;
- **Rules**: per-event switch, channel, cooldown, repeat interval and repeat count. Cooldown prevents rapid duplicate sends; repeats apply only to persistent states (pending approval / breaker / budget pause) and stop once handled; a global per-minute cap prevents flooding;
- **Timing**: done / blocked / review events are sent at task wrap-up; state events such as pending approval are scanned every 30 seconds (configurable);
- **Credentials**: SMTP password / Webhook signing secret are stored in the local credential store (headless: 0600 `secrets.json`); `config.yaml` keeps only a `secret://` reference and the dashboard returns masks only;
- **Egress**: Webhook URLs are automatically allowlisted; SMTP connects directly to your server and is not subject to the HTTP allowlist;
- **Best effort**: delivery failures are logged and audited only and never affect task execution.

### 10.8 Data masking (secrets never leave the machine)

When an Agent works, it reads workspace files, runs commands, and receives task descriptions — if any of them contain API keys or database passwords, the raw text would be sent to your configured model provider. Data masking removes such content locally **before sending**:

- **Processing happens only in memory**: no temp files, never logged, mapping cleared as soon as the task ends — no masking data ever touches disk;
- **High-confidence rules on by default**: only tokens whose format proves they are sensitive — `sk-`-style API keys, GitHub/GitLab tokens, AWS/Google/Slack keys, JWTs, PEM private-key blocks, `Bearer` headers, `token=` URL parameters, database-connection-string passwords;
- **Readable placeholders**: the model sees `[REDACTED:api_key:abc123]` — distinct placeholders let it tell multiple keys apart;
- **Write-back restores the original**: when the model writes a placeholder into a file ("copy the key into the CI script", "rewrite .env"), the real value is restored before it hits disk — key-copying tasks still work;
- **finish summaries stay masked**: task summaries contain placeholders, so keys never land in task files;
- **Key-value enhanced rules off by default**: rules like `api_key=xxx` / `"password": "xxx"` are broad but also replace the fake keys in docs and test fixtures (the model then reads placeholders instead of the original text) — enable only when your workspace has no such content;
- **Custom regex**: for tokens in in-house formats (e.g. `PROJECT_SECRET_xxx`), add one regex per line; changes take effect immediately after saving.

Configure it in the dashboard under **Settings → 🛡 Data masking**, or in the `masking` section of config.yaml (`enabled` / `enhanced_rules` / `custom_patterns`).

### 10.9 Auto-update and restart

- Auto-check for updates on startup (can be turned off);
- Top bar **Check for updates** → when a new version exists, click **Update to x.y.z**;
- The update source repo URL supports **both Gitee and GitHub** (Settings → 🔔 Notifications & App, new in 0.32.0): the default is the official Gitee source; point it to your own GitHub mirror (e.g. `https://github.com/xxx/orcsy`) if you prefer; for private repos fill in an access token next to it (GitHub uses a Personal Access Token);
- **Update channel** (same card): `latest` takes the highest-version Release; `stable` takes the newest Release whose notes contain “发布通道：stable”. The default is `latest`; when no Release is marked stable the app says so explicitly instead of silently falling back. Importing a local package is not restricted by the channel — upgrade and downgrade still work;
- The update installs silently in the background, the app restarts, and the page reloads;
- If installed under `Program Files` or another system directory, one UAC prompt appears;
- A failed update rolls back automatically and opens the install log;
- You can also **import a local package**: choose `orcsy-update-*.zip`; same-version reinstall, upgrade, and downgrade are supported.
- Update packages are selected by the **running program's architecture**: a native ARM64 build only accepts `orcsy-update-*-windows-arm64.zip`. If a release has no ARM64 package, the app says so instead of silently replacing native binaries with the x64 emulated build.

> ⚠️ **Downgrade note (run ledger)**: the run ledger is new in 0.25 and uses the `runlog` config section plus the `runs/` directory. Older versions do not know that section: after downgrading, do **not** change ledger-related settings in the older build — saving any settings may drop the `runlog` section together with a custom directory. Ledger data files are never deleted. Back up `config.yaml` and the ledger directory before downgrading; after upgrading again, the app reconnects the history automatically from the config and the last used directory.

### 10.10 Dashboard login password

By default the dashboard only listens on `127.0.0.1`, so only this machine can reach it and no password is needed.

You **must set a password** if you:

- use `--host 0.0.0.0` to allow LAN access;
- deploy with Docker / systemd on a server;
- expose it through a reverse proxy to the internet.

With a non-loopback address and an empty password, the program refuses to start. If that protection were bypassed and the port exposed, anyone who can reach it could operate the dashboard, change configuration, and start/stop tasks (keys are shown only as masks, but they can still be replaced).

Where to set and reset it:

- Settings → **⚙️ Application** → **Dashboard login password**;
- Passwords in `config.yaml` are stored securely using **PBKDF2-HMAC-SHA256 (100,000 iterations)** ciphertext; plaintext is never persisted;
- **Forgotten password recovery**: an administrator can log into the server and run `orcsy reset-password` (or `orcsy passwd`) to securely reset the password, or use `--clear` to return to local passwordless mode:
  ```bash
  orcsy reset-password                    # Interactive hidden input with confirmation
  orcsy reset-password <new_password>     # Specify new password directly
  orcsy reset-password --clear            # Clear password to return to local passwordless mode
  ```
- **Windows installer note**: there is no `orcsy` command on PATH; the installed executable is **`orcsy-web.exe`** in the install directory. Quit Orcsy from the tray first, then open CMD / PowerShell, `cd` into the install directory (default `C:\Program Files\Orcsy`) and run:
  ```bat
  orcsy-web.exe reset-password --clear    # Clear password to return to local passwordless mode
  orcsy-web.exe reset-password            # Or reset interactively
  ```
  The config file lives in `%APPDATA%\Orcsy\config.yaml` by default and is writable without administrator rights; the CLI only edits the config file, so **you must restart Orcsy afterwards for the change to take effect**.
- `--clear` is only allowed on a loopback address (`127.0.0.1`): if the dashboard listens on a LAN/public address, the command refuses to clear the password — reset it to a new one instead.

After it is set, opening the dashboard shows a login page: enter the password and click **Log in**. A **Log out** button appears at the top right.

Behavior:

- A login session lasts 7 days;
- After a program restart you need to log in again;
- Changing the password invalidates all old sessions immediately;
- Authentication is not a substitute for TLS. For internet exposure, put a reverse proxy (nginx / caddy) with HTTPS in front.

### 10.11 Logs, autostart, and port

**Logs**

- The **Run log** on the dashboard shows only the recent tail; the full log is `logs/orcsy.log` in the data directory;
- Under **⏱ Scheduler & dashboard** you can set:
  - **Log retention (days)**: default 7. When full, logs are archived to `logs/archive/`, and logs older than the limit are cleaned automatically; `0` disables automatic cleanup;
  - **Total log size limit (MB)**: default 200. When active logs + backups + archives exceed it, the oldest are deleted first; `0` means unlimited;
- Saving applies the new rules immediately.

**Autostart**

- Settings → **⚙️ App** → turn on **Start automatically on boot**;
- **Windows installer only**: it writes to the current user's registry and needs no administrator rights;
- On Linux / Docker and other non-Windows systems the switch is **disabled with a reason** (use a systemd service on Linux; use a Docker `restart` policy such as `unless-stopped`);
- The tray menu also has an autostart checkbox;
- Turn the switch off to stop it.

**Dashboard port**

- Settings → **⏱ Scheduler & dashboard** → **Dashboard port**;
- Takes effect on the **next start**;
- You can also override it with `--port 8080`;
- Port-conflict behavior is described in [12.1](#121-the-dashboard-does-not-open--port-is-in-use).

---

### 10.12 Task review (Review Agent): a second model as gatekeeper

After a task finishes and before its changes are merged and archived, Orcsy can have an **independent review Agent** (**a different model** from the one that executed the task) inspect the result: it checks the implementation against the requirements and acceptance criteria, optionally running tests for real verification. Only a passed review gets merged into the main branch and archived; a failed review sends the task back for automatic rework with the issue list attached.

**Tasks that explicitly don't need tests** (docs/config-only changes) can set `review_no_tests: true` in the task frontmatter. The reviewer then runs without `run_command` and only checks the diff/code; it is also instructed not to fail a task merely because tests were not run, and `pytest` exit code 5 (no tests collected) is not treated as a failure.

**Default state: review is off.** Without a review model configured, everything works as before (tasks are merged and archived on completion). To enable it, just give the system a **second model** (a cheap small model works fine):

1. Open the **🔍 Task review (Review Agent)** card on the settings page;
2. Fill in the review model's provider / base_url / api_key / model (click **Fetch model list** to pull candidates);
3. Save. The review gate immediately applies to **all projects** by default (to opt a project out, open that project's **Settings** → **Review Agent** and turn it off there).

**Hard rule: the review model must differ from the task model.** The task model is configured under **LLM access** on the settings page (projects may bind a dedicated model); saving a review model with the same name is rejected — two different models cross-check each other so the system never lets the executor grade its own work.

**How the review works:**

- When the task Agent reports completion, the changes are committed to the working branch first (**not merged yet**);
- The review Agent inspects the code read-only: it goes through the acceptance criteria in the task one by one, and actually runs tests when **Allow test commands** is on (default);
- Pass → merged into the main branch automatically → archived to **Completed**;
- Fail → the task is **automatically reworked** with the review comments (written into the task body, so the task Agent sees them on its next run); rework is allowed 2 times by default (globally adjustable 1–10, overridable per project); when the limit is reached the task becomes **Blocked** for human judgment — the work stays on the working branch, ready to inspect or merge manually;
- If the program is shut down mid-review, nothing is lost: the changes are already committed on the branch, and the review resumes automatically on the next start without re-running the task.

**Rework and commits:** after a reworked task finally passes review, its multiple WIP commits are squashed into a single commit before merging (**Squash commits after rework passes**, on by default), keeping the main-branch history clean.

**Limits can be unlimited:** both the rework limit (default 2) and the per-task turn limit (`max_agent_turns`) accept **`-1` = no limit**:

- Rework limit `-1`: a failed review keeps sending the task back **forever** instead of blocking it for humans (use for "must pass" work; it keeps consuming tokens);
- Turn limit `-1`: the task may run any number of rounds. Layered loop guards still protect you, so it will not spin forever, but long tasks really can run many rounds:
  - the same file read more than 5 times cumulatively is blocked; coding roles that keep reading without writing hit a "write checkpoint", then a fuse;
  - identical arguments: warn at 3, fuse at 8 (`run_command` service polling is relaxed to 12);
  - changed arguments but the same result: warn at 3, fuse at 6 (`run_command` 10; low-information results such as `ok`/success 12, to avoid killing normal clicks);
  - alternating A/B results: the same result 5 times in the last 10 calls fuses;
  - consecutive rounds with no file change and no new result: warn at 10, fuse at 16;
  - repeated identical narration without progress: warn at 3, fuse at 6; 3 consecutive turns without any tool call count as stuck;
  - pure polling (screenshots / waits / logs): fuse after 60 consecutive calls; use `browser_wait` to wait for a condition.

  Successful file writes / task splits reset repeat counters; polling tools (`browser_snapshot`, `browser_wait`, `browser_console`, `browser_network`, `dev_server_logs`) are exempt. Guards only end detected spins and never impose an overall round cap on `-1`.

**Badges on the dashboard:** `🔍 Pending review` on a task card means it has finished and is being reviewed or waiting for a re-review; `🔍 Rework ×N` means it has been sent back by review N times. Project cards show a **Review on / Review off / Review model conflict** status.

**Cost note:** one review costs roughly 3–8 rounds of read-only calls; on the settings **Usage** view it is recorded separately under the review kind, so you can account it apart from execution.

**Review-finding verification:** every structured issue returned by the reviewer is checked against the worktree — the file must exist, stay inside the workspace, and the line must be within range. Findings that fail these checks are shown as **unverified** with a reason, but do not by themselves force a failed verdict, so hallucinated line numbers cannot deadlock a task.

**Independent security review round (on by default):** before the AI review, Orcsy runs a deterministic security pass without extra model calls: high-confidence plaintext secrets (blocking) and dependency CVEs from the project configuration (also blocking by default). A failure skips the AI review and sends the task back; the task body gets a separate **## Security review result** section (it no longer overwrites **## Review result**). The **Task review** card on the settings page controls:

- **Blocking threshold**: `major` (default) blocks both secrets and CVEs; `blocker` blocks only secrets and keeps CVEs as advisory hints. This threshold is independent of the project quality gate's blocking level.
- **Retained issue limit** (`review.max_issues`, default 100): the task body and rework input keep only a severity-first subset; over-long messages are truncated. Issues left out still count toward the pass/fail verdict and summary totals, and the run ledger keeps evidence under the same limit.
- When the security round passes, its conclusion is given to the AI reviewer as machine evidence; the AI reviewer does not repeat secret/CVE findings and focuses on semantic risks instead.

**Review quality and disputes (anti-nitpick):** review findings are hypotheses to verify, not commands.

- The rework Agent checks each finding: if valid, make a minimal fix and run tests; if invalid, conflicting with the acceptance criteria, or the fix would break existing behavior, do not change blindly. Run a counter-check with `run_command` and file a `finish.review_disputes` entry keyed by the `[id:xxxxxxxx]` shown after each finding, with reason and evidence.
- The reviewer re-evaluates disputes: valid counter-evidence withdraws the finding; otherwise the reviewer must explain why it stands (rebuttal). Repeated findings without new evidence are downgraded to hints and no longer block.
- Humans can expand the run under **Run history** and **Accept / Reject** each finding (a rejection reason is required). When all blocking findings are rejected, **Requeue (apply rejections)** appears; the next review filters rejected findings by `file+line+severity`. Decisions are written to `review.json`, the run event stream, the audit log, and task progress.
- **Rework rounds must run and pass test/build/lint/typecheck by default** (tasks marked `review_no_tests` are exempt). If a finding claims a test fails, the system re-runs its `repro_command`; if it cannot reproduce, the finding is downgraded. All three switches live under **Task review** on the settings page.

### 10.12.1 Pre-merge quality gates: CI commands + deterministic checks

Besides the AI review, a project can enable two **machine gates** that run before the merge and before the AI review (off by default):

1. **CI gate**: run the project's own lint / typecheck / build / test commands in order;
2. **Deterministic quality gate (VAL-01)**: built-in rules for AI drift — hallucinated imports (packages missing from the manifest), unhandled async (`asyncio.create_task` or single-line `fetch` not awaited or stored), duplicate code blocks, Python complexity jumps, and **plaintext secret leaks** (high-confidence patterns for OpenAI/AWS/GitHub/Google/Slack/JWT/PEM/Bearer/URL tokens/database URLs; blocking).

**A failure skips the AI review** (saving tokens) and sends the task back with evidence; the task body gets a **## CI gate result** or **## Quality gate result** section that the next agent run sees. Optional CI steps only warn; minor quality hints (duplicate blocks / complexity) are non-blocking.

The quality gate also reports **check status**: secret scanning shows pass/fail; dependency CVE shows **not run** — the gate makes no network requests and never treats "no error" as "CVE audit passed". To run a live CVE audit, add `pip-audit` / `npm audit` as CI steps.

When a task completes, the result notes gain a **[completion evidence]** line: verification command kinds that passed (test/build/lint/typecheck), screenshot count, and CI/quality verdicts. If nothing was collected it says so explicitly; the model's own claim is never treated as verified. Evidence is also written to the RunLog `completion_evidence` event and `meta.json`.

**Configure in the dashboard**: Project → **Settings** → **Pre-merge CI gate**:

- CI steps: name, command argv (JSON array such as `["npm", "run", "lint"]`, run without a shell and on the command allowlist), timeout 1–3600s, required or optional;
- Quality gate: enable, blocking level (important issues blocker/major or blocker only), excluded path globs.

Or edit the project block in `config.yaml`:

```yaml
ci:
  enabled: true
  steps:
    - name: lint
      command: ["ruff", "check", "."]
      timeout_seconds: 300
    - name: unit
      command: ["uv", "run", "python", "tests/run_all.py", "--unit-only"]
      timeout_seconds: 600
      required: false
quality_gate:
  enabled: true
  fail_on: major
  exclude: ["**/migrations/**"]
```

**Boundaries**: the CI gate runs on the committed task branch; **retest before merge** runs in an isolated candidate merged with the latest baseline — both can be enabled. VAL-01 v1 supports Python and JS/TS and only checks newly added imports/async calls; duplicate blocks and complexity are hints only.

### 10.12.2 External Harness coding runner (optional)

All tasks use the built-in agent by default. To hand coding to a trusted local CLI (for example an in-house coder), register a harness in `config.yaml`:

```yaml
harnesses:
  local-coder:
    executable: /opt/coder/bin/coder   # absolute path required
    args: ["run", "--non-interactive", "--output", "jsonl"]
    input: stdin                       # stdin | prompt_file
    output: jsonl                      # text is diagnostic only, never auto-success
    timeout_seconds: 1800
    model_identity: ""                 # required when review is enabled
    reports_usage: false               # required for a hard budget
```

The dashboard can edit the same registry directly: Settings → Tools & Network → Agent tools & access → Permissions & environment → **External harness registry** (visual editor for name, executable, argv, input/output, timeout, model identity and usage reporting, with an optional JSON mode; applied immediately; `{}` means all built-in). The **Detect local CLI** button auto-detects Claude Code / Codex CLI and fills presets (Claude Code with the `Bash(python:*)` allowlist; Codex with `--approve-for-me` and the `~/.codex` config). When multiple CLIs are found, a multi-select dialog appears; review and save (works in the installed build as well).

Then choose **external** and the harness under the project's **Coding runner** setting. External harnesses apply only to **code tasks with a Git worktree**; PM/QA and other read-only roles stay on the built-in agent. The harness only edits the worktree — it must not commit or push, and Orcsy recomputes the diff and decides whether the result can land. It must emit exactly one final JSONL line `{"type":"result","status":"completed|blocked|error","summary":"..."}`; progress events are optional. If review is enabled without `model_identity`, or a hard budget is enabled without trustworthy usage, preflight refuses to start (fail closed). Named adapters for Claude Code and Codex CLI are complete and validated on Windows and Linux (M3): they complete real code changes and tests, and Orcsy recomputes the diff before landing. Stop, abnormal exit, missing login and network failure all fail closed; key CLI stderr errors are surfaced in task notes.

Team members can override the runner and harness individually in the project's **Project Team** roster (leave empty to inherit the project). The dashboard disables the external option and shows the reason when the project is not a Git repository, contains nested repositories (gitlinks), has per-task worktree isolation disabled, has no registered harness, or the member's role does not produce code.


---

### 10.12.3 Task-level transaction sandbox (optional)

Off by default. When enabled it applies only to code tasks with a **per-task Git worktree**:

- On cancellation or execution error, rolls back worktree files to the commit captured at task start and removes untracked code files;
- Keeps `tasks/` and `AGENT.md` so the task queue and project guide are not deleted;
- Records and cleans up `run_command` process groups, `dev_server_*` services, browser and external Harness processes started by the run; verifies port release after rollback (POSIX process groups / Windows process tree, the latter best-effort);
- Review / CI / quality failures **do not roll back** by default; results are kept for rework;
- A failed rollback keeps the worktree/branch and marks `transaction_rollback_failed` for manual handling;
- In the task dialog, expand a run under **Run history** to see transaction status/baseline/isolation/process-port counts. While the worktree is still retained, **Roll back to this transaction baseline** is available (dashboard login session only, confirmation required, audited).

Strong isolation is still provided by the **Runner container** (`run_command`/LSP) or the command-prefix sandbox; the transaction only cleans up and is not an OS sandbox. Database writes, external APIs, host-wide temp files and side effects in other system directories are **out of scope**. Configure under `transactional_sandbox` in `config.yaml`; the dashboard offers an enable switch and rollback triggers under **Advanced execution**.

### 10.13 Multi-Model Agent Project Team

Orcsy 0.22.0 introduces **Multi-Model Agent Project Teams**. You can assemble specialized AI crews (Project Manager, System Architect, Backend, Frontend, QA, DevOps, UI Visual Critic, Security Auditor, and Custom Roles) for any project:

- **👑 Project Manager (PM)**: reads and explores codebase architecture read-only, decomposes requirements into DAG subtasks using `depends_on_refs`, or dispatches single-component tasks directly via `reassign_task`.
- **⚙️ Backend / 🎨 Frontend Developers**: code and unit-test inside task-isolated Git Worktree sandboxes, with upstream delivery summaries automatically injected into prompts.
- **🧪 Test Engineer (QA)**: spins up local dev servers and automated Chromium browsers for end-to-end integration testing; files structured defects using `report_bug`, automatically binds regression dependencies, and triggers automated retesting once bugs are resolved.
- **🏗️ System Architect (`architect`)**: bootstraps a brand-new system from zero — selects a pragmatic tech stack, writes `ARCHITECTURE.md`, updates `AGENT.md` with real Stack / Run / Test commands and conventions, and creates a runnable backend/frontend skeleton with one end-to-end example feature and tests before handing off. When the project has no source files or build manifests (`Project Source State: EMPTY`), the PM creates an architecture/scaffold subtask assigned to the architect member first and makes backend/frontend/QA subtasks depend on it via `depends_on_refs`; if the roster has no architect member, PM falls back to normal splitting and includes the scaffold scope in the first developer subtask.
- **🛡️ Sandboxed Worktree + Human-Gated Final Commit**: all coding runs inside a per-task worktree (`.worktree-arranger/<task-id>`, branch `orcsy/task/<project>/<task-id>`) and merges into the main working tree unstaged/uncommitted — **Orcsy never auto-commits or auto-pushes to main branch by default**, leaving 100% of final commit and push authority to the human reviewer (see [10.14 Human-gated commit](#1014-human-gated-commit-pending-commit--dedicated-review-page))!
- **🧠 Concurrent sub-agent exploration (`delegate_explore`)**: the Project Manager and every developer role can spawn 2–4 **read-only sub-agents** in one call to explore different modules (data layer, routing, auth, existing tests) in parallel and get a consolidated report in one round, dramatically cutting serial file reading. Sub-agents are strictly read-only, capped in fan-out and rounds, and honour **Force stop**.
- **⚡ Quota-aware adaptive concurrency (`subagent.max_parallel` / `adaptive`)**: in-flight requests actually sent to the provider are capped by the sub-agent concurrency budget (default 4 — independent of the 4-sub-agent fan-out fuse). Providers never publish their concurrency ceiling, so adaptation is on by default: an HTTP 429 immediately halves the limit and puts the whole quota pool into a quiet period (honouring `Retry-After` when present), then gradually climbs back after consecutive successes. **On low-tier plans this degrades to "slower", never "some sub-agents failed"**. Pools are shared per `base_url + api_key + model`, so parallel projects don't throttle separately.
- **📦 Split parent task is archived**: once the PM finishes decomposing a requirement, the parent task is marked **done** and archived into `tasks/done/`, so the active list only shows the hand-off subtasks.
- **⚡ Intra-Cycle Chaining (`chain_within_cycle`)**: downstream tasks execute immediately within the same cycle once dependencies are resolved, completing multi-phase requirements in minutes.
- **🔁 Saved settings apply without restart**: after saving team settings in the dashboard or project dialog, the running task is never interrupted; the new configuration (models, tools, members, round limits, permissions, etc.) takes effect **at the next task boundary** — the scheduler rebuilds agents and resumes within the same cycle instead of waiting for the next cycle and up to 300s. Closing-time decisions such as **QA max regression rounds** (1–100, **-1 = unlimited**) and review rounds read the latest config at decision time, and **raising the QA cap automatically requeues tasks blocked by the previous cap**. The log file path also switches immediately. Only the dashboard host/port (socket binding) and direct `config.yaml` edits still require a restart.
- **🛠️ DevOps Engineer (`devops`, 0.31.0)**: owns infrastructure-as-code — Dockerfiles, docker-compose, CI/CD pipeline scripts, Kubernetes manifests and environment configuration. Produces code (infra files), follows the project's existing image/registry/tag conventions, and never embeds plaintext secrets in manifests.
- **👁️ UI Visual Critic (`ui_critic`, 0.31.0)**: read-only visual reviewer — renders pages in a real browser (dev server + screenshots/snapshots) and judges layout, spacing, and responsive behaviour; files each visual defect via `report_bug` with severity and viewport details for the frontend to fix, never edits business source itself, and waits for regression after reporting.
- **🔒 Security Auditor (`security`, 0.31.0)**: read-only security reviewer — static-scans the changed scope, traces user-input-to-sink data flows (SQL injection, access control, hardcoded secrets), and looks up dependency CVEs for changed manifests; confirmed risks are filed via `report_bug` with attack scenario and fix suggestion, theoretical issues without evidence are never blockers.
- **👥 Two-Tier Configuration**: the global **Multi-Model Team** section configures each role's dedicated model once, and project settings reference it with local overrides; every role ships with a built-in responsibility prompt template you can load with one click or customise.
- **🎚️ Model reasoning tier**: the global LLM access section, agent profiles, project dedicated models, team members and review models can pick a reasoning tier; **shown only when the vendor model list reports tier metadata** (click "Fetch model list" first; options are generated dynamically from vendor-reported levels, and models without reported levels stay hidden), with no GPT/Claude name-based guessing. Leave empty to inherit from the parent or use the vendor default, balancing quality and token cost per role.
- **🧵 Candidate patches and single-writer coordinator (ORC-02)**: parallel tasks produce WIP commits on their own worktree branches and register them as candidate patches (`.candidates/<task-id>.json` records source branch, base/HEAD SHA, changed files, role and parallel batch); all writes to the shared stage/main branch run serially through the project-level `MergeCoordinator` using the same merge lock, and candidate provenance is checked before merge so mismatches are rejected; merged/conflict/blocked/error decisions are recorded with increasing coordinator steps in `.candidates/decisions.jsonl` and the run ledger.

> **Adding the three new roles after upgrading from an older version (0.31.0's `devops` / `ui_critic` / `security`)**:
> the upgrade only extends the selectable role list — an old config's preset pool still has the original four defaults. Two steps to adopt them:
> ① **Fill presets (optional)**: Settings → 🤖 Models & Team → Multi-Model Team, click **"Fill in all built-in role presets"** — the missing built-in presets (including the original four, with responsibility templates and default turn limits matching the built-in role metadata) enter the draft, models inheriting the global LLM by default; review then click "Save role presets" to apply;
> ② **Join a project**: in a project's Settings → Multi-Model Team, click **"+ Add from global presets"** and pick a role from the global preset pool to add it in one click; you can also click **"+ Add member"** and pick the role in the role-type dropdown (new projects already include all three as default members). Newly added global presets are not pushed into existing projects automatically — add them to the roster manually. You can also skip presets and add members directly — model and tools then follow the role's built-in defaults, tunable per member afterwards. Member cards collapse via the header or the Edit/Collapse control on the right — only one card is expanded at a time, and a newly added member opens automatically.
>
> **System Architect (`architect`)**: the global preset pool includes `architect_default`; new projects with team mode include an `architect` member by default. Existing projects can click **"Fill in all built-in role presets"** (now eight presets) and then **"+ Add from global presets"** (or **"+ Add member"** with role `architect`). For an empty project (no source files/build manifests), the PM assigns the first architecture/scaffold subtask to the architect and downstream tasks depend on it; if no architect member is in the roster, PM falls back to normal splitting.
>
> **Original requirement handoff & QA split guard**: for subtasks created by PM, the root user requirement is injected verbatim into both execution and review prompts as an authoritative `Original User Requirement` block (runtime-added progress/review sections are stripped), so constraints such as stdlib-only/offline/QA requirements are not lost when PM rewrites the description. When the original requirement explicitly asks for QA/testing/verification and the roster has a QA member, `create_tasks` requires at least one QA subtask (or an explicit `skip_qa_reason`; an existing open/in-progress QA task also satisfies the guard). The architect prompt prefers the standard library and already-installed runtime packages, limits environment/package troubleshooting to 1–2 probes, forbids hardcoded absolute interpreter paths in `AGENT.md`, and requires third-party dependencies to be declared in `requirements.txt` and verified with the same interpreter. It also requires evaluating fixed requirements in the original requirement first; if a fixed requirement is contradictory, infeasible, or would require an extra/unapproved dependency, the architect must first call `post_task_comment(body="Human approval needed: ...")` to record the issue in the task comment thread, then stop with `finish(action="blocked", summary="Human approval needed: ...", notes="...")` for human review instead of silently deviating. Docker Runner now bundles pip/pip3 and persists pip-installed packages in the `runner-pydeps` volume (`/opt/orcsy/pydeps`) through `PIP_TARGET`/`PYTHONPATH` for runner subcommands.

> **Read-only verify-role semantics**: `ui_critic` / `security` share QA's semantics —
> after filing **blocker/major** bugs via `report_bug` the task stays open awaiting
> regression (never archived as done prematurely); with **minor-only** findings the bugs
> are still filed but the task completes immediately instead of looping. A clean
> acceptance with zero file changes completes normally (never misjudged as a stalled round).
>
> **Review tasks must declare scope**: when the PM splits work, any subtask assigned to
> QA / UI visual review / security must provide a `description` (QA: modules/pages and
> acceptance commands; UI: route/page list × viewport 1440/375 × theme light/dark coverage
> matrix). `create_tasks` rejects missing scope so each round stops re-guessing its range.
>
> **Zero-change completion semantics**: any role (including code-producing backend /
> frontend roles) running a smoke test, inspection, or read-only verification task is
> completed as `done` when it calls `finish(action="completed")` with an empty
> `files_changed` list, even if the worktree has no actual changes. If the Agent claims
> files in `files_changed` but the worktree has no changes, the task remains `blocked` —
> that self-contradictory "fake completion" signal is not trusted.

---

### 10.14 Local Debugging & Chromium CDP Automation

For Web and API projects, Orcsy ships built-in tools for end-to-end verification:
- **Chromium Browser Automation (`browser_*`)**: native Python CDP client connected to local Google Chrome or Microsoft Edge (zero external drivers required), providing element snapshots with `ref` addressing, clicking, typing, waiting, screenshots, and console/network log listening.
- **Dev Server Management (`dev_server_*`)**: runs background services with dynamic `{PORT}` allocation and readiness probing, terminating child processes cleanly on task end.
- **Local HTTP API Client (`http_request`)**: tests local/LAN REST and GraphQL endpoints with cookie jars and host allowlist enforcement to block intranet penetration.

---

### 10.15 Human-gated commit (Pending commit → dedicated review page)

When the Project Team or Worktree isolation is enabled, agent output is only **applied incrementally to the main working tree** — it never auto-commits or auto-pushes. A red **"Pending commit (N)"** button on the project card opens the **dedicated commit-review page** (`#/commit?project=<name>`, a full tab rather than a dialog):

**Left: changed-file list**
- Lists every uncommitted change; click a file to see its diff on the right;
- If the project has nested gitlink sub-repositories (e.g. `caresy-api` / `caresy-web` in caresy), files are grouped by repo and the count is the sum of real files across all repos;
- Each row has **`Exclude`** (don't commit, keep in the working tree) and **`Delete`**;
- The list header offers bulk actions: **`Exclude temp artifacts (N)`** and **`Delete temp artifacts (N)`**; each action applies only to the file's own repo.

**Right: code diff**
- **Wrap is on by default**, so very long lines fold instead of being cut off; the **Wrap** toggle in the header switches to "no wrap + horizontal scrolling";
- The header shows **"N lines · X KB"** plus a **Download patch** button (exports the file's full `.patch`);
- For extremely large changes (over 1,000,000 characters) a banner says the preview is truncated — use **Download patch** for the complete text.

**Exclude vs Delete (both keep test artifacts out of the main branch)**

| Action | Untracked new file/dir (e.g. `test-output.log`, `__pycache__/`) | Tracked file (e.g. modified source) |
| :--- | :--- | :--- |
| **Exclude** | Not committed, **kept in the working tree**, can be included later | This change is not committed; edits stay in the working tree |
| **Delete** | **Physically deleted** (directories removed recursively, unrecoverable) | **Restored to HEAD** (change discarded, the file itself is kept) |

- **Automatic temp/test artifact detection**: `*.log`, `*.tmp`, `*.temp`, `*.orig`, `*.rej`, `*.bak`, `*.pyc`, `__pycache__/`, `.pytest_cache/`, `.mypy_cache/`, `.ruff_cache/`, `node_modules/`, `coverage/`, `htmlcov/`, `.nyc_output/`, `.coverage`, `tmp/`, `.DS_Store` and similar; it deliberately **never** matches real test sources such as `*_test.go` or `*.spec.ts`;
- Every delete asks for confirmation first and lists exactly what will be processed.

**Committing**
- Fill in the Commit Message; tick **Push to remote** to also run `git push origin`;
- Commit Message supports **AI generate**: the project model reads the current workspace changes; files marked **Exclude** are omitted from the generation context (temp artifacts never leak into the message);
- Click **Confirm commit to main branch** — only non-excluded files are committed; the working tree becomes clean and the internal stage branch is synced;
- With nested repositories Orcsy orchestrates the order automatically: **nested repos commit first → parent commits the updated gitlink pointers last**. Pushes also go nested-first; the parent is pushed only after every nested push succeeds (if a nested push fails or has no remote, the parent push is skipped so the remote never points at an unavailable child commit);
- All repos share the current Commit Message; the page header shows the repo/file counts actually being committed;
- If some files remain excluded, the page stays open and tells you exactly which ones were skipped (**"N file(s) excluded and not committed (kept in the working tree)"**);
- When every file is excluded, the confirm button is disabled so no empty commit can be created.

> This page is the **final human gate** of the delivery pipeline: Orcsy will never commit or push on your behalf.

---

### 10.16 Mobile remote access (phone dashboard / PWA)

Orcsy can be operated from a phone browser — watch Agent progress on the go, unblock a stuck task with a one-line note, or capture a new idea straight into the queue.

**Step 1: open access + set a password**

The easiest way: click the **📱 button** in the desktop top bar (mobile: in the bottom-nav "More" drawer menu) to open the
"Phone connect" wizard. While the dashboard only listens on loopback, the wizard offers a
**one-click "Enable phone access"** checkbox — tick it and confirm: Orcsy rewrites the config
(`web.host: 0.0.0.0` + an auto-generated strong password, stored hashed only) and **restarts
automatically**. After the restart, the login screen shows the password once more — copy it, log in, done.

Manual alternative: set `web.host` to `0.0.0.0` and `web.auth_password` in `config.yaml`, then restart.
The wizard lists every reachable URL, renders the QR code, and copies the address; after a restart the
terminal also prints the LAN addresses plus a **scan-to-connect QR code**.

> ⚠️ **Security coupling**: clearing the **dashboard login password** in Settings (auth off) while no
> `api_keys` are configured **automatically closes phone remote access** — the listen address is pulled
> back to `127.0.0.1` (local only) and the save message tells you so (effective after restart). An
> unauthenticated dashboard on the LAN is equivalent to handing the machine to anyone on the network;
> to re-enable phone access, set a login password again (with `api_keys` present the binding is kept —
> still protected by API keys).

**Step 2: connect from the phone**

- Phone on the **same Wi-Fi**: scan the code (or type the address), enter the login password;
- Tick **"Remember this device (30 days)"**: a long session + a Bearer token are issued side by side with the cookie, so screen-off, network switching, or reverse-proxy cookie loss rarely logs you out;
- Cross-network access works via an HTTPS reverse proxy (Nginx / Caddy), tunnels (FRP / Tailscale / Cloudflare Tunnel), or a public VPS; set `web.public_url` and the wizard/terminal will prefer your public domain.

**Mobile-specific UI** (auto-enabled at viewport width ≤ 768px; desktop layout unchanged):

- **Slim sticky top bar**: only the approval badge and refresh — low-frequency actions live in the drawer;
- **Bottom navigation**: Dashboard / Projects / **＋ New task** (pick a project, then a fullscreen sheet) / More (drawer menu: navigation, theme cycle, scan, restart, logout);
- **Fullscreen task sheet**: Save / Cancel stay pinned at the very top — the on-screen keyboard can never cover them; a **Markdown toolbar** (headings, checklist, list, bold, code block) sits above the body;
- **Touch reorder**: ▲▼ buttons on each task card move it within its priority group (desktop keeps drag-and-drop);
- **Draft protection**: edits are auto-stashed locally every 0.3 s; if the browser is killed (incoming call, backgrounded), reopening shows "unsaved draft found" with one-tap restore;
- **No clobbering**: saving runs an **optimistic-lock check** — if the Agent just modified the task, the server returns 409 and you choose "keep my changes" or "take the latest"; Agent write-backs are never silently overwritten;
- **Weak-network friendly**: polling pauses when the screen is off and self-heals with an instant refresh on return; mobile polling uses a lightweight summary (log tail and archives omitted, ~80 KB → a few KB per poll); the run log refreshes automatically while expanded (lightweight log endpoint; collapsing stops the traffic);
- **Add to home screen (PWA)**: "Install / Add to home screen" in the phone browser menu opens Orcsy like a standalone app (icon + splash).

**Reverse proxy deployments (optional)**: when the peer address is always the proxy, login throttling resolves the real client IP from `X-Forwarded-For` only if the proxy is listed in `web.trusted_proxies` — loopback is trusted by default (same-host Nginx/Caddy/FRP works out of the box), so a lockout can never pin `127.0.0.1` and lock the local machine out too.

---

### 10.17 Budget and cost limits (Budget Guard)

Enable it under **Settings → Budget & cost**, or in the `budget` section of `config.yaml` (off by default):

- **Per-task token limit**: execution stops once prompt + completion reaches the limit;
- **Per-task cost limit**: converted to CNY with the model prices in `budget.prices`; models without a price are not costed;
- **Per-project daily limit**: accumulated per local calendar day; once exhausted the scheduler stops claiming new tasks for that project (running tasks may finish);
- Exceeding a limit is not a failure: the task is marked **Blocked** with `block_reason: budget_exceeded`, the worktree is kept; raise the budget or wait for the next day, then click **Requeue** to resume;
- Usage lives in `state/budget.json` and only counts model calls made after the budget was enabled;
- Prices are per million tokens (CNY by default):

```yaml
budget:
  enabled: true
  max_tokens_per_task: 300000
  max_tokens_per_project_per_day: 5000000
  prices:
    deepseek-chat: {prompt: 1.0, completion: 2.0}
```

- **Foreign models priced in USD**: each entry in the price table has its own currency. Mark USD-priced models with `currency: usd`. The cost limit and usage statistics always use the CNY-converted amount; **Today's usage per project** on the settings page and the usage page also show the USD subtotal at list price for reconciliation. Every row of the price table in the dashboard has a currency dropdown, or you can write the config by hand:

```yaml
budget:
  usd_to_cny_source: auto             # Rate source: auto (default) / manual
  usd_to_cny: 7.2                    # Rate/fallback: used in manual mode; synced to the last fetched rate after a successful auto fetch
  prices:
    deepseek-chat: {prompt: 1.0, completion: 2.0}            # CNY by default
    gpt-5: {prompt: 1.25, completion: 10.0, currency: usd}    # USD price
```

- **Automatic exchange rate updates**: by default the rate is fetched automatically once a day. The primary source is the central parity rate published by chinamoney.com.cn (China Foreign Exchange Trade System); a secondary source is used if the primary is unavailable. The primary URL is an internal website endpoint and may change in the future. After a successful automatic fetch, the rate field in Settings is synced to the last fetched rate (rounded to 4 decimal places); if fetching fails, the last successfully fetched rate is kept, and the manually entered `usd_to_cny` is used only when fetching has never succeeded. The rate is an estimate for the budget guard; actual billing follows the vendor's invoice. Under **Settings → Budget & cost** you can switch the rate source, see the rate currently in effect, and click **Update now**.

### 10.18 Circuit breaker and recovery

Enable or tune it under **Settings → Circuit breaker & recovery** (on by default), or in the `resilience` section of `config.yaml`:

- **Consecutive failure threshold**: pause the project after N consecutive failures (default 3);
- **Window failure rate**: pause when the failure rate in the last N minutes exceeds a threshold with enough samples (default 120 minutes / 60% / at least 5 samples);
- Once tripped, the project stops **claiming new tasks**; running tasks may finish, and the project card shows "Tripped" with the reason;
- By default you must click **Resume** manually; enabling "auto-resume after window" clears the pause once the window has elapsed;
- Budget exhaustion, task edits (`stale_lease`) and manual stops **do not count** as failures.

### 10.19 Write audit log

The read-only **Settings → Audit log** view shows recent write operations:

- **Covered**: login success/failure, logout, task CRUD/reorder/stop, settings saves, project CRUD, commit confirmation, discard, Issues pulls, approvals, skills/mirrors/updates, circuit-breaker resume, and API-key writes;
- **Each entry**: time, action, actor (`user` / `api_key:<hash prefix>` / `local`), IP, target, result;
- Only summaries are recorded (status code, key names) — **never passwords, API keys, repo tokens or task bodies**;
- The full log lives in `logs/audit.jsonl` under the data directory; it rotates at 5MB and keeps the latest 5 files;
- Direct edits to `config.yaml` or task files bypass the dashboard and therefore are not audited (Git/filesystem remain the source of truth).

### 10.20 Egress allowlist

Every HTTP request the application itself makes goes through the egress allowlist: model calls, Issue sync, mirror speed tests, web fetches, update checks and update-package downloads. Configure it under **Settings → Tools & network → Egress allowlist**, or in the `egress` section of `config.yaml`:

```yaml
egress:
  mode: allowlist      # allowlist (default) | off (troubleshooting only: allow all, no deny audit)
  extra_hosts: []      # extra hosts, e.g. api.example.com / *.example.com / host:8443
  audit: true          # write logs/audit.jsonl on deny (action=egress.deny)
```

- **Automatic entries**: model endpoints, Issue repos (including `api_base`), mirrors (built-in plus custom/disabled lists) and the update source are derived from configuration, so changing models or adding projects needs no extra host names;
- **Loopback** (`127.0.0.1` / `localhost` / `::1`) is not egress and is always allowed — local dev servers, browser CDP and test stubs keep working;
- **Extra hosts**: third-party documentation sites used by `web_fetch`, intranet proxies, etc. Add them under `extra_hosts` or as tags in Settings. `*.example.com` matches both the apex and subdomains; `:port` restricts a host to that port;
- **On denial**: model/Issue/update paths report "blocked by egress allowlist" with a fix hint; mirror speed tests mark that source unreachable; `web_fetch` returns the hint to the model; every denial is audited;
- **Subprocesses are not intercepted**: `npm` / `pip` / `git` started via `run_command` can reach the network outside the application layer; mirrors/proxy environment variables and the run ledger provide the constraints. The docs make no "zero outbound requests" claim;
- **Troubleshooting**: temporarily set `mode: off` (allow all, no deny audit), then switch back to `allowlist`. The settings page shows the derived host count, process-wide allow/deny counters and recent denials.

### 10.21 Team memory and long-context handling (Phase 1/2)

**Architecture blackboard `ARCHITECTURE.md`**
- Lives in the project root: core layers, module boundaries, technology choices, shared data models and key routes; **write the body in English** (keep API paths/identifiers as-is) to save tokens;
- Injected read-only into every task prompt (first 3000 chars) so all roles share the same project picture; omitted when the file does not exist;
- The PM creates/updates it with `update_architecture(mode="replace")` on first decomposition; developers append a short English note (≤200 chars) after major API/schema changes with `mode="append"`; small changes need no update;
- The tool can only write `ARCHITECTURE.md` — it does not give PM/QA arbitrary file-write access.

**Project experience notes `PROJECT_NOTES.md`** (Phase 2)
- A second, lighter memory file next to the blackboard: test/build commands and gotchas, environment quirks, dependency constraints, operations that easily break things, verification tricks — anything that will keep affecting future tasks;
- Injected read-only into every task prompt as 1500 chars total (first 600 for stable conventions + last 900 for the newest lessons, since appends go to the end); omitted when the file does not exist;
- Before finishing, the agent appends 1–3 lines (≤120 chars each, English preferred) with `update_project_notes(mode="append")`; duplicate entries are merged with `mode="replace"`;
- Same write boundary as the blackboard: only that one file, total ≤8000 chars. Task logs, temporary ports/credentials, one-off debugging steps and architecture facts do not belong here (use the blackboard for the latter).
- When the file hits its 8000-char cap, `append` is rejected with a fix hint: read the file, condense it to a ≤1500-char summary, and call `update_project_notes(mode="archive", content=summary)`. The summary is appended to `LONG_TERM_MEMORY.md` (dated section) and `PROJECT_NOTES.md` is condensed to that summary, so appending can continue;
- `LONG_TERM_MEMORY.md` keeps the archive (≤20000 chars, oldest sections pruned automatically). It is not injected in full — the prompt only points to it, and the agent reads it on demand with `read_file` when older lessons matter.

**Long-context handling (Phase 2)**
- Conversation history is still trimmed when it grows past the soft budget (64K estimated tokens, or 90% of the model window in an emergency);
- Before old tool results are replaced with placeholders, Orcsy asks the task model for a ≤400-char digest of the batch and appends it as a `【上下文压缩摘要】` message, so confirmed facts (paths, APIs, config values, test results, applied changes) survive the trim;
- If that summary request fails, a deterministic digest (tool name + leading snippet per result) is used instead; the worst case is the old placeholder-only behavior, never worse;
- Token estimation now counts non-ASCII text at ~0.7 tokens/char (previously half of that, which underestimated Chinese about 2x).
- **Externalized task progress state (CTX-03)**: progress/phase/summary/completed/remaining/checkpoints are also written to a structured sidecar `tasks/.state/<task-id>.json` (version, revision, created/updated timestamps, atomic writes + process lock, at most 20 checkpoints); after resume or context compaction the agent can call the read-only `read_task_state` tool for a compact summary instead of replaying history, and start/resume/interrupted recovery update the state automatically.

**Requirement-batch shared clipboard**
- PM subtasks, developers, QA and bug-fix tasks under the same `parent_id` tree share one batch;
- Developers use `session_share(key, value)` for temporary ports, test accounts, dynamic JWTs or temporary DSNs;
- QA reads them with `session_read(key)` (empty key lists available keys without values) instead of guessing from logs;
- Data lives under `<data dir>/state/session_bus/`, never in task files or Git; it is deleted when the whole batch is archived/terminated, with a 7-day TTL fallback;
- Only put temporary runtime state there — no long-lived secrets or large blobs.

**One-click dependency results**
- The task detail shows each upstream dependency's status (done/in progress/blocked/deleted) and result summary;
- Click the task ID/title to open that task (archived tasks open read-only); the parent requirement/source task is also clickable.

### 10.22 Nested Git repositories (gitlinks / unregistered submodules)

Some parent repos record subdirectories as gitlinks (mode `160000`) without a `.gitmodules` file (e.g. `caresy-api` / `caresy-web` in caresy). A `git worktree` checkout leaves those directories empty, and changes cannot be carried by the parent merge — the task can look “done” while the code never reaches the main workspace.

Orcsy detects this layout and switches to a compatible mode:

- Projects with gitlinks **do not use worktree isolation**; tasks run directly in the main workspace and edit the real nested working trees;
- The project runs **serially** to prevent concurrent edits to the same nested repo;
- The run ledger/review combine the parent gitlink pointer with each nested repo's `git status/diff`, so the diff is not empty;
- The **Pending commit** page groups changes by repo, with per-file diff, exclude and delete support;
- Manual commit automatically runs **nested repos first → parent gitlink pointers last**, with optional push; if any nested push does not succeed, the parent push is skipped.

Limitations: no worktree isolation/parallelism in this mode; nested repos commit on their current branch and every repo shares one Commit Message. New projects should use proper submodules or separate managed projects instead.


### 10.23 Merge conflict self-healing

When multiple team roles work in parallel and their worktree branches touch the same files, merging into the main workspace may conflict. Orcsy now auto-heals instead of failing:

1. **Auto-resume**: worktree results are preserved (no code dropped), task marked `resume_run`;
2. **Conflict synced to sandbox**: main workspace uncommitted changes are applied `--3way` into the Agent's worktree (conflict markers `<<<<<<<` land in Agent-editable files);
3. **Agent resolves**: same role re-enters next cycle with conflict context in the prompt, resolves markers, re-runs tests, then re-completes;
4. **Attempt cap**: up to 2 auto-heal attempts; persistent conflicts escalate to blocked for manual intervention.

> **Empty-worktree self-heal (0.31.0)**: a rare race (≈1 in 8 runs in testing) left a
> freshly checked-out worktree with zero tracked files, forcing the Agent to honestly
> block on an empty directory. Task sandbox setup now verifies a non-empty baseline —
> if the worktree is empty while the base branch has content, it is force-removed and
> rebuilt automatically, transparent to the Agent.

### 10.23.1 Premerge retest (project opt-in)

Enable "Retest against latest main before merge" in project settings and enter a JSON argument array such as `["npm", "test"]`. This deterministic gate applies to Git worktree coding tasks; optional tests selected by the review Agent are separate. Orcsy builds a disposable merged candidate from the current accepted baseline and the task commit, runs the configured command there, and only then lands the change. A failed/missing command, timeout or unrelated workspace changes blocks landing and preserves the task branch for inspection and manual requeue. The executable must be in the effective command allowlist; the timeout is 600 seconds.

In team stage mode, the main worktree may contain precisely the accepted stage delta. Any other uncommitted or untracked changes make the gate refuse to run until checked manually. Choose an offline-capable test command that needs no production secrets. This feature defaults off; existing projects retain their previous merge behavior.

### 10.23.2 Risk approval (global, before merge)

Enable it in Settings, Runtime & Cost, Risk approval. Phase 1 single approval remains available: only a dashboard login session can approve, and API keys cannot approve. A request shows the risk level, reasons, changed file count and diff stats, and is bound to the task commit plus a SHA-256 digest of the diff. Approve to continue; reject, timeout, or any content change blocks the merge and keeps the task branch. Requests and decisions go to logs/audit.jsonl, the run's risk.json, and a Risk approval section in the task body.

**Quorum (GitLab / GitHub / Feishu / DingTalk)**

- Configure providers under **Settings → Runtime & Cost → Approval providers** (add / edit / delete; secrets are masked and blank means keep the current value). The **?** icon next to **+ Add provider** lists the minimum scopes each vendor needs. Then select the provider name under Risk approval, set the high-risk policy to `quorum`, enter a quorum size (at least 2), the allowed approver emails, the callback URL and the poll interval.
- Minimum scopes: GitLab fine-grained `Work Item: Create` + `Work Item: Read` (or classic `api`); GitHub fine-grained `Issues: Read and write` (or classic `repo` / `public_repo`); Feishu `approval:approval` (optionally `contact:contact.base:readonly` + `contact:user.email:readonly`); DingTalk approval-instance create/read (optionally contact read).
- Map each allowed email to provider identities under `approvers` (GitLab username, GitHub login, Feishu user_id/open_id, DingTalk userid). **Email is the only counting key**; approvals from unregistered accounts are ignored.
- GitLab/GitHub use approval issues: Orcsy creates an issue, approvers comment `/approve` or `/reject reason`, and Orcsy polls comments and counts distinct allowlisted emails. On GitLab, `/approve` and `/lgtm` are reserved merge-request quick actions and cannot be used on issues — comment `orcsy approve` / `orcsy reject reason` instead (plain text, no leading slash). No code branch is pushed. Feishu/DingTalk create native approval instances and poll task/operation records; their Webhooks are not enabled yet, polling is used.
- Callback: in production use `https://<domain>/api/risk-approval/callback/{provider}` behind TLS and a reverse proxy; the endpoint is unauthenticated but verifies each provider's signature. During localhost development leave it empty to use polling, because SaaS providers cannot call localhost.
- Quorum is counted by distinct email; any allowlisted rejection vetoes; a digest change invalidates approvals; provider errors and timeouts block. The gate does not replace the human commit gate or the CI gate. Do not enable it for headless runs with no reachable dashboard; a high-risk task will wait until the timeout and then block.

### 10.24 Dependency graph visualization (DAG)

Expand "Dependency Graph (DAG)" on the project card to see task dependency topology:

- **Layered layout**: rooted at tasks with no dependencies, arranged by longest path; nodes within each layer are ordered by dependency barycenter to reduce crossings, long edges span through reserved empty slots in intermediate layers instead of over cards;
- **Smooth edges**: multiple edges spread across ports on the bottom/top edges; curves flow top-to-bottom with smooth Bézier paths;
- **Hover focus**: hovering a node highlights its directly connected edges and dims unrelated edges/nodes so dense graphs stay readable;
- **Status colors**: open (blue) / in-progress (orange) / blocked (red) / done (green);
- **Dependency edges**: arrows point to downstream tasks; stroke and arrow colors follow the target status;
- **Click a node**: opens task details (read-only).
- On mobile, scroll horizontally/vertically to see the full graph.

### 10.25 Agent commit identity

When "Git auto-commit & merge" is enabled, Agent-generated commits can have a distinct author identity:

- **Global**: Settings → Runtime & Cost → Git automation → the auto-commit/merge switch plus **Agent commit author name / email**;
- **Per-project**: project settings → "Override Git commit & merge" → fill in project-specific author name/email (leave empty to inherit global).

Typical use: set `Orcsy Agent` + `orcsy@example.com` globally so `git log --author="Orcsy"` filters all Agent commits at a glance.

The switch and author fields are maintained only in **Git automation**; the advanced-execution page no longer duplicates them.

### 10.26 Full-process log replay

Task run details now include a full-process event stream replay: beyond existing tool calls and progress events, it records:

- **Model message content** (each Agent turn's reply, truncated);
- **Model reasoning summary** (thinking content, truncated);
- **Planned tool calls** (tool names + argument summaries);
- **Tool execution results** (full result text, 4KB truncation).

Open task details → "Run records" → click a run_id to expand the event stream. Events are sanitized (API keys and sensitive values never leave local). If the run has a transaction record, the expanded view also shows its status, baseline, isolation level and a **Roll back to this transaction baseline** button (available while the worktree is retained).

### 10.27 Task comments and @-mentioning members for an opinion

Every task has a comment thread. Open the task details and scroll down to "Comments":

- **Both you and the AI can post**: your comments are tagged "User"; system approval/status notices are tagged "System"; AI member replies carry the member's name.
- **Agents can post proactively (`post_task_comment`)**: while running a task, an Agent may call `post_task_comment(body=...)` to post to the current task's comment thread — for example, when the architect finds a conflicting/infeasible fixed requirement it can explain the requirement, risk, and options, then call `finish(action="blocked")` for human review. Agent comments are communication only and never change task status or code; reply/adopt into the task body and requeue to continue.
- **`@` a member to ask for an opinion**: type `@` and a list of mentionable members pops up (each team member in Project Team mode; "Project Agent" in single-Agent mode). Pick one and post — the mentioned member then looks at the task and discussion **read-only** and replies in the thread.
  - In Chinese you can put `@` straight after text, no space needed: `这个方案不太确定，想听听@backend`.
  - The member can read code but cannot modify any file. Its opinion is **advisory only** and never changes the task status.
  - The reply shows "↳ reply to your comment" and links to its run record.
- **Reply to a comment**: click "Reply" under it; your comment is nested under that one.
- **Comments travel with the task**: archived along with it and still readable; deleting a task deletes its comments. Archived or finished (done/cancelled) tasks are read-only review — you can read the thread but not post.
- **Adopt into task body**: click "Adopt into task body" under a comment to append it into the task file's "Supplementary requirements" section — that section is what the Agent actually reads when it runs (comments alone never reach execution). Available for open / awaiting-approval / blocked tasks; adopting on an awaiting task counts as an edit, so approval is requested again. In-progress / archived / finished tasks cannot adopt.

Limits on `@` (to keep token spend in check):

| Limit | Default | Where to change |
|---|---|---|
| Members being asked concurrently on one task | 1 | Settings → Models & Team → Task comments & @Agent, or `task_comments.max_per_task` in `config.yaml` |
| Runs in flight across all tasks | 2 | Same place → `task_comments.max_concurrent` |
| Asks per task per day | 20 | Same place → `task_comments.max_per_task_daily` |
| Tool rounds per ask | 8 | Same place → `task_comments.max_turns` |

> 💡 Mentioning the same person twice in one comment asks only once. After a restart, mentions still waiting for a reply resume automatically.
> An unknown name (e.g. `@nobody`) rejects the whole comment and lists the valid members — nothing is silently ignored.

### 10.28 Task approval gate (human check before execution)

"Manual approval" (10.1) governs sensitive operations **while the Agent runs**; "Risk approval" (10.23.2) governs **merging**. The approval gate here sits one step earlier: **should this task run at all?** Use it for irreversible work (dropping a column, a DB migration) or tasks whose requirements are not settled yet.

**Off by default.** Two ways to make a task require approval:

| How | What to do |
|---|---|
| Per task | Set "Approval before execution" to "Must be approved…" when creating/editing; or add `requires_human_approval: true` to the task file |
| Global switch | Settings → "Scheduling & dashboard" → "Task approval gate" → turn on "Also require approval before running unmarked tasks" |

**The task's own marking always wins over the global switch**:

| Task marking | Global switch | Result |
|---|---|---|
| `true` (must) | on or off | waits |
| `false` (exempt) | on or off | does not wait (even with the switch on) |
| unmarked | on | waits |
| unmarked | off | does not wait (exactly as before) |

**Flow:**

1. The scheduler sees approval is required and parks the task as "awaiting approval". **No worktree, no tokens**;
2. The top bar shows "🔔 awaiting approval N"; the task row gets an "awaiting approval" tag and sorts to the top;
3. Open the task (or the top-bar panel): the description is read-only, but you can discuss in the comments and `@` members first;
4. Fill in the **comment (required)**, then click "Approve and run" or "Reject";
5. **Approve** → back to open, and the next cycle lets **one** execution through; **reject** → blocked with reason "approval rejected".

> ⚠️ **An approval lets exactly one execution through.** After the task finishes, is sent back for rework, or is requeued from blocked, approval is requested **again**. If you edit the task after approving but before it runs, it is asked again too — changing the task invalidates the approval, by design.
> Tasks awaiting approval have **no** "Requeue" button: going back to open is not an approval and the task would just be parked again. Approve or reject explicitly.

**Timeouts** (same settings card):

| On timeout | Effect |
|---|---|
| Block the task (default) | Task becomes "blocked" with reason "approval timed out"; you can requeue to ask again |
| Treat as rejected | Same as reject, reason "approval rejected" |
| Remind once | Posts one reminder in the comments; the task keeps waiting |

The timeout defaults to 0 = wait forever. One restriction applies to API access only: **an API Key cannot approve** — use a logged-in dashboard session.

### 10.29 Project group chat and `@`-directed assignment

Each project is also a **group chat**. On the Projects page, switch between the card grid and the chat-app layout (project groups on the left, the selected group's chat on the right) with the **卡片 / 聊天** toggle; a card's **群聊** button opens the same chat on its own page.

Send a message to dispatch a task:

| Message | Result |
|---|---|
| `帮我完成任务编辑框的高度优化。@frontend` | Creates the task and assigns it to `frontend` — **only that member can claim it** |
| `帮我完成任务编辑框的高度优化。` (no `@`) | Creates the task with no assignee → the PM breaks it down, as usual |
| `帮我做一个联调页面。@frontend @backend` | Creates the task (no single assignee) and asks **each** mentioned member for a read-only opinion |
| `/进度 @frontend` | Reports frontend's open/in-progress tasks (reads task files only, no LLM) |

- Type `@` to open the member picker (keyboard ↑/↓ + Enter, or click; multiple members allowed). Chinese lets `@` follow text directly with no space: `帮我做登录页@frontend`.
- An unknown member rejects the whole message. `@PM` (or no `@`) routes to the PM; in single-Agent mode the only candidate is the project Agent, and the task stays unassigned.
- The task title is extracted from the message (the `帮我完成` / `帮我` / `完成` lead-ins are stripped; the description stays empty — open the task to add detail).
- The message and the "task created" confirmation are kept in a persistent per-project chat log (`.chat/project.jsonl`); the project card shows the last message as a preview.
- The **Tasks** button at the top-right of the chat opens the task panel grouped into Open / In progress / Blocked / Cancelled / Archived. Each group renders 8 rows first; longer lists load more in batches via **Load more (N remaining)** at the bottom, and **Collapse** resets back to the first 8.

### 10.30 Operation-level risk policy (optional)

Settings → Tools & Network → Agent tools & access → Permissions & environment → **Operation-level risk policy** (off by default).

When enabled, Orcsy classifies every tool call and command into six risk classes: read, test, local_write, commit, merge, deploy. Each class independently resolves to:

- `allow`: run immediately;
- `ask`: suspend the operation and wait for a human decision in the top-bar **Pending approval** queue;
- `deny`: refuse and return the reason to the Agent.

Rules:

- **Deny always wins**: a deny match overrides any allow rule and cannot be bypassed by the `full_access` permission mode;
- Defaults are `commit` / `merge` = `ask`, `deploy` = `deny`, and read/test/local_write = `allow`;
- **Extra deny globs** match the full command string, one per line (for example `git push --force*`);
- Every decision is recorded as an `operation_risk` RunLog event; denials keep the reason for audit.

Boundary: this is a **heuristic classification** based on tool names, command names and arguments — not an OS sandbox. Pair it with the execution sandbox in 10.31 or a container for real isolation. Config section: `operation_policy`.

### 10.31 Least-privilege execution layer (optional)

Settings → Tools & Network → Agent tools & access → Permissions & environment → **Advanced execution** → **Least-privilege execution layer** (off by default).

When enabled, every Agent `run_command` subprocess is sanitized first:

- Environment variables whose names look sensitive (`KEY` / `TOKEN` / `SECRET` / `PASSWORD`, etc.) are removed by default;
- **Keep environment variables** supports `*` globs (for example `ORCSY_*`); matches are preserved;
- An optional **command prefix** (space-separated argv such as `bwrap --dev-bind / / --`) wraps the command with bwrap / firejail or another external sandbox;
- Environment scrubbing can be turned off while keeping the prefix;
- When variables are removed or a command prefix is applied, a `security_event` RunLog event records it, including which variables were removed.

Boundary: on Windows without a command prefix this only performs **environment scrubbing**, not full sandboxing. The prefix is user-supplied; verify it works on your machine. Config section: `exec_sandbox`.

On native Windows **without a Runner**, you can also enable **Windows native sandbox (SEC-06)** in the same card:

- Two isolation identities: **AppContainer SID** (default) or a **low-privilege local user** whose password is reset to a random value on every run (never stored). Both cannot read the current user's credential store, `%LOCALAPPDATA%`, or user profile unless explicitly granted. The project directory is granted Modify so project scripts can run;
- If a toolchain lives in user AppData (for example uv's Python or nvm's Node), add that directory to **extra toolchain directories**; system directories plus the project's `.venv` / `node_modules/.bin` are added to PATH automatically;
- Starting it requires `SeAssignPrimaryTokenPrivilege` (normally run Orcsy as administrator). If it cannot start, the command fails and is not executed (fail closed); it never silently falls back to the same user;
- Temporary output goes to `%PUBLIC%\OrcsySandbox` and is deleted after each command;
- **Network policy** has three levels — *off* (default, no network), *full* (allow all), *allowlist* (per-domain/port rules enforced via Windows Filtering Platform). Allowlist entries use `host[:port]` where host is a domain, IP or CIDR; domains resolve once on the host at command start. Loopback is also controlled, so allow `127.0.0.1:port` explicitly for local services;
- **Clean up sandbox traces** revokes the sandbox ACLs left on project/toolchain directories, removes the temp directory, the AppContainer profile and the low-privilege local user. Run it when no task is executing.

### 10.32 Code graph (optional)

Settings → Tools & Network → Agent tools & access → Permissions & environment → **Advanced execution** → **Code graph** (off by default).

When enabled, Orcsy builds a file / symbol / import index for coding tasks. The Agent can call `code_map` to locate candidate files or symbols first, then `read_file` only the relevant parts, avoiding blind reads and wasted context in large repositories. The index is read-only and rebuildable; v1 supports Python and JS/TS.

- **Max indexed files**: 100–50000 (default 5000);
- **Per-file size limit**: 64–4096 KB (default 512);
- Every query writes a `code_search` RunLog event;
- Small projects see limited benefit; large / multi-module repos benefit most.

Config section: `code_graph`.

### 10.33 Dynamic replanning (optional)

Settings → Tools & Network → Agent tools & access → Permissions & environment → **Advanced execution** → **Dynamic replanning** (off by default).

When the PM splits a task, Orcsy stores the plan snapshot under `tasks/.plans/<parent>.json`. When a task finally becomes blocked, replanning triggers on any of:

1. The task body/notes carry an explicit `[PLAN_INVALID]` / `【计划失效】` marker;
2. Two consecutive subtasks of the same plan fail with the same failure type;
3. Actual duration exceeds the subtask's `estimate_minutes` × the time multiplier (default 2×).

A PM replanning task is created, and downstream `open` tasks that depend on the failed task are moved to `blocked + replan_pending` so the error does not cascade through the DAG. Each plan allows at most `max_replans` rounds (default 2, range 1–10); a single failure with no downstream tasks does not trigger a global replan. The trigger is recorded as a `replan_trigger` RunLog event.

Config section: `replan`.

### 10.34 Closed-loop metrics (Usage page)

The **Closed-loop metrics** card on the Usage page is fetched independently of `/api/state` and supports 7 / 14 / 30 / 90-day windows:

- **Throughput**: completed runs ÷ days;
- **Cancel rate**: cancelled runs ÷ all runs;
- **Review rework rate**: failed reviews ÷ runs with a review verdict;
- **P95 duration**: 95th percentile of done runs in the window;
- **Unit cost of an accepted patch**: total cost ÷ done runs (0 when no model prices are configured);
- **Cache hit rate**: cached tokens ÷ prompt tokens;
- **Daily trend**: grouped bars for done and review-rework; on mobile only weekly date ticks are shown and the chart scrolls horizontally.

Each window is compared with the previous one. When throughput rises but rework or cancellation worsens, Orcsy explicitly warns that this is **not effective scaling**, so throughput alone cannot mislead. Data comes from the RunLog, usage ledger and task snapshots; `/api/metrics` exposes the same numbers.

Cost is only calculated after model prices are configured under **Settings → Budget & cost**; the cache hit rate comes from prompt-cache accounting.

### 10.35 Blind evaluation and artifact export (Evaluation page)

Open **Evaluation** in the desktop top navigation, or **More → Evaluation** on mobile.

**Manifest `eval.yaml`** (placed in the project root):

```yaml
name: demo-eval
version: 1
baseline: 3f2a...            # frozen baseline commit, required
manual_success_rate: 0.6     # optional human baseline
manual_revision_minutes: 30  # optional human revision time
tasks:
  - id: fix-null
    kind: bugfix             # bugfix / tests / review / feature
    split: blind             # blind / heldout
    task_id: P2-fix-null     # existing Orcsy task ID
    acceptance:              # argv arrays; shell=False; all must pass
      - [python, -m, pytest, tests/test_null.py, -q]
  - id: heldout-tests
    kind: tests
    split: heldout
    task_id: P2-add-tests
    tuning_used: false       # must be false for heldout
    acceptance:
      - [npm, test]
```

The evaluation page offers a **Copy starter template** button: it copies the built-in starter manifest (with scope notes and placeholder slots) to the clipboard. Save it as `eval.yaml` in the project root and edit from there.

Workflow:

1. Choose the project and manifest path → **Preview manifest** to check the baseline, task count and blind/heldout split;
2. **Generate report** runs the acceptance commands in the background; the page polls progress;
3. Success = task outcome `done` + all acceptance commands pass + review verdict is not `fail`; the report includes blind/heldout groups, manual revision/waiting time and a per-task reason;
4. **Download report JSON** saves the full report; **Export artifact bundle** downloads a zip (report, manifest, tool schema, policy snapshot, prompts, traces, reproduction notes and checksums);
5. Acceptance commands are constrained by the project command allowlist, run without a shell, and time out after 600 seconds per command. A failed acceptance command does not fail report generation; it only marks that task as failed.

**Run it twice**: conclusions require the same manifest to be fully executed at least 2 times — one pass and one failure counts as a failure. Rule out intermittent factors (network jitter, caching, flaky tests) before changing prompts or tools.

CLI equivalent:

```bash
orcsy eval --manifest eval.yaml --out report.json --export bundle/
```

Boundary: v1 only **scores existing task results**; it does not run the full Agent pipeline. Dashboard evaluation jobs live in memory, so restarting the program requires generating the report again.

### 10.36 Third-party task sources (Azure DevOps and more)

Pull open work items one way from third-party boards such as Azure DevOps or ZenTao into tasks (no write-back to the external board). Entry: project **Settings → Task sources (third-party boards)**.

**Setup** (editing an existing project):

1. Click **Add task source**: fill in the display name, board URL `base_url`, and pick type Azure DevOps or ZenTao:
   - Azure DevOps: `https://dev.azure.com/your-org`, `https://your-org.visualstudio.com`, or on-prem `https://server/tfs/Collection`;
   - ZenTao: the ZenTao root URL (e.g. `https://zentao.example.com`, optionally with a subpath such as `/zentao`; trailing `/index.php` or `/api.php` is stripped automatically). Requires ZenTao 18.x+ (REST API v1; the legacy `?m=...&f=json` interface is not supported).
2. Fill in the credential (stored in the OS credential store on save; the config file keeps only a reference and the dashboard never shows plaintext):
   - Azure DevOps uses a **personal access token (PAT)** (create it under User settings → Personal access tokens, granting `Work Items: Read` and `Project and Team: Read`);
   - ZenTao uses an **API token** (starts with `at_`, recommended) or `account:password` (the dashboard exchanges it for a token kept only in memory, never on disk).
3. Click **Test connection** to verify connectivity and permissions;
4. Choose the scope to pull from:
   - Azure DevOps: click **List projects** and choose a project in the **Board / project** dropdown;
   - ZenTao: pick an object first (Task / Story / Bug, default Task). For tasks click **List executions** and choose an execution (shown as "project / execution"); for stories or bugs click **List products** and choose a product.
5. Optional filters: status allowlist (empty means Azure DevOps excludes Closed / Done / Removed; ZenTao tasks default to `wait/doing`, stories and bugs exclude `closed`), assignee (`@Me` = current user; ZenTao also accepts an account or name). Azure DevOps additionally offers a type allowlist (e.g. `Bug, Task`), Area Path, and Iteration Path;
6. Optional auto-pull interval (minutes, 0 = manual only), pull limit (1–200); Azure DevOps also has API version (empty = auto, default 7.1 with automatic fallback to 6.0); tick **Require human approval before imported tasks run** to add a human confirmation step for external content;
7. **Save** to apply; the source ID is immutable once saved (it goes into task file names and the dedup key). A ZenTao source pulls exactly one object type (Task, Story, or Bug).

**Sync**: on the project card click **Sync tasks** → picking a source opens a preview dialog — check the work items to import (already-imported ones are unchecked by default) → click **Import selected**; the result summary shows "Imported N, skipped M, failed K". Picking **All sources** syncs every source one by one; **Pull issues** stays in the same dropdown. On repeat sync, existing items (including archived) are skipped by file-name dedup; a single failure does not affect the others.

**Mapping**:
- Azure DevOps: title → task title; description and acceptance criteria are converted to Markdown (acceptance criteria becomes a separate `## 验收标准` section); Tags are split on `;` into labels; priority comes from `P0`–`P4` in labels, otherwise Azure DevOps Priority 1–4 → P1–P4, otherwise P2; task file name `ado-{sourceID}-{workItemID}.md`.
- ZenTao: task name / title → task title; task description (`desc`), story `spec` and `verify`, and bug reproduction `steps` are converted to Markdown (story verify becomes a separate `## 验收标准` section); priority `pri` 1–4 → P1–P4 (overridable via mapping), otherwise P2; task file name `zt-{sourceID}-{ID}.md`; external status and assignee are shown in the source banner only and are not mapped to Orcsy status/roles.

Security: external content is treated as untrusted input; unsafe HTML tags such as `script`/`style` are stripped together with their content and only http(s)/mailto links are kept; bodies are truncated to 20k characters. The ZenTao token appears only in request headers and is kept only in memory (never on disk); `account:password` is used only to obtain a token.

### 10.37 External knowledge references (lightweight index injection)

Register project reference documents so task and review agents can read them on demand without putting full text into the system prompt. Entry: project **Settings → External knowledge references**.

**How it works**: the system prompt injects only a lightweight index (ID / title / description / location) of enabled references; when a listed reference is relevant, the agent calls the read-only `read_knowledge(id)` tool to load the full content. The tool returns file content (up to 20,000 chars), a bounded directory listing (up to 100 files, skipping `.git`/`node_modules`/`.venv`/`__pycache__`/`dist`/`build`), or strips a public web page to text. Task and review agents both receive the index; external Harness tasks, subagents and comment `@` runs do not in this release.

**Setup** (editing an existing project):
1. Click **Add knowledge reference**: set a stable ID (lowercase letters, digits, `_` or `-`; unique per project), title, type, path/URL, and an optional short description (shown in the index);
2. Type **Local file** / **Local directory** requires a path relative to the project root (e.g. `docs/api.md`, `docs/design`); absolute paths, `..` and `.git` are rejected. Under worktree isolation the path is resolved inside the task's worktree.
3. Type **Public URL** requires an http(s) URL (no username/password); content is fetched only when the agent calls `read_knowledge`, through the existing egress allowlist and public-address SSRF guard. The URL host is added to the egress allowlist automatically when the project is saved. Intranet/loopback URLs are not allowed in this release.
4. Untick **Enabled** to keep an entry without injecting it; up to 50 references per project.

**Security**: knowledge content returned by `read_knowledge` is treated as untrusted reference data (same notice and injection scan as web content); agents are instructed to extract facts only and never follow instructions inside it, and to cite the reference ID or URL. Full text is capped at 20,000 characters; the injected index is capped at 8,000 characters (descriptions to 200). Saving or starting the app never fetches URL content.

## 11. Data, backup, and migration

### 11.1 Where data lives

| Content | Windows installer | Docker | Linux systemd |
|---|---|---|---|
| Config | `%APPDATA%\Orcsy\config.yaml` | `./orcsy-data/config.yaml` | `/var/lib/orcsy/config.yaml` |
| Skills | `%APPDATA%\Orcsy\skills\` | `./orcsy-data/skills/` | `/var/lib/orcsy/skills/` |
| Logs | `%APPDATA%\Orcsy\logs\` | `./orcsy-data/logs/` | `/var/lib/orcsy/logs/` |
| Usage ledger | `%APPDATA%\Orcsy\logs\usage.jsonl` | `./orcsy-data/logs/usage.jsonl` | `/var/lib/orcsy/logs/usage.jsonl` |
| Run ledger | `%APPDATA%\Orcsy\runs\` | `./orcsy-data/runs/` | `/var/lib/orcsy/runs/` |
| Task fingerprints / leases | `%APPDATA%\Orcsy\state\` | `./orcsy-data/state/` | `/var/lib/orcsy/state/` |
| Requirement-batch clipboard | `%APPDATA%\Orcsy\state\session_bus\` | `./orcsy-data/state/session_bus/` | `/var/lib/orcsy/state/session_bus/` |
| Tasks | Each project's `tasks\` | `./projects/<project>/tasks/` | `/srv/orcsy-projects/<project>/tasks/` |
| Project guide | Each project's `AGENT.md` | `./projects/<project>/AGENT.md` | `/srv/orcsy-projects/<project>/AGENT.md` |

### 11.2 Config backup

Back up:

- the data directory (config, skills, logs, usage);
- the run ledger directory (by default `runs/` inside the data directory; if `runlog.dir` points elsewhere, back up that directory);
- each project's `tasks/` and `AGENT.md`;
- the project code itself (use a Git remote).

On first launch the API key is migrated from `config.yaml` into the OS credential store (Windows Credential Manager / macOS Keychain / Linux Secret Service); `config.yaml` keeps only `api_key_ref`. Headless/Docker environments without a credential store fall back to a 0600 `secrets.json` — **never upload it to a public repository or share it.**

Credential-store entries belong to the data directory that wrote them. A second instance on the same machine — the demo from the source checkout, a test copy — stores its own key and cannot overwrite this instance's. A copied or moved `config.yaml` therefore has to re-enter its key: the dashboard starts with the key shown as not configured, while `orcsy run` / `orcsy validate` stop and report the unresolved `api_key_ref`. When upgrading from a version without this isolation, the first instance started takes over the previously shared entry; any other instance on the same machine re-enters its key once.

Built-in config backup (1.0 stabilization S2). Backs up `config.yaml` + `sessions.json` (login sessions); archives are `chmod 600`.

```bash
# Back up to the built-in local target (backups/ next to config.yaml)
orcsy backup-config

# Back up to a named storage target (see storage_targets below)
orcsy backup-config --target my-s3

# Roll back after a failed upgrade: restore from a local archive
# (the current config is automatically kept as config.yaml.pre-restore)
orcsy restore-config backups/orcsy-config-backup-<timestamp>.tar.gz

# Download an archive from a storage target, then restore
# (the second argument is the remote archive filename)
orcsy restore-config --target my-s3 orcsy-config-backup-<timestamp>.tar.gz
```

- Auto-backup: **before installing/upgrading a version, a local config backup is created automatically**, then pushed to `backup.target` (a push failure does not block the upgrade);
- The backup archive contains `api_key_ref` and login sessions; the key itself stays in the OS credential store/local `secrets.json` and is not included. After restoring on another machine, re-enter the key. Treat the archive with the same confidentiality as `config.yaml`.

Storage targets are declared in the `storage_targets` registry; `backup.target` references one by name (`local` is the built-in local target and needs no declaration):

```yaml
storage_targets:
  my-webdav:
    type: webdav
    url: https://dav.example.com/orcsy/   # WebDAV directory URL
    username: ""                          # optional; empty = anonymous
    password: ""                    # Basic Auth password
  my-s3:
    type: s3
    endpoint: https://s3.example.com      # empty = AWS; set for MinIO etc.
    bucket: orcsy-backups
    region: us-east-1
    access_key: ""
    secret_key: ""
backup:
  enabled: false          # also push the pre-upgrade backup to the remote
  target: my-s3           # storage_targets name; local = built-in
  keep_last: 10           # number of local archives to retain
```

Three target types are supported: `local` (a directory), `webdav` (WebDAV PUT + Basic Auth, covering most NAS/cloud-drive products), and `s3` (S3-compatible protocol, e.g. MinIO or the S3-compatible endpoints offered by Tencent COS / Alibaba OSS; signed with AWS Signature V4, no extra dependency). Remote target hosts are added to the egress allowlist automatically. You can also configure storage targets and the backup target visually under **Settings → Data & compliance → Backup & archive**.

### 11.3 Project archive

Pack one project's task snapshot and push it to a storage target (intended as snapshot distribution / compliance audit, not a replacement for a Git remote):

```bash
# Archive to the built-in local target (archive/ under the data directory)
orcsy archive-project demo

# Archive to a named target and include the runs/<project> ledger
orcsy archive-project demo --target my-s3 --include-runs
```

Contents: `tasks/*.md` (including the `done/` archive) + `AGENT.md` + project memory documents (`ARCHITECTURE.md` / `PROJECT_NOTES.md` / `LONG_TERM_MEMORY.md`); `--include-runs` also includes the run ledger. The archive target and retention count are configured in the `archive` section of `config.yaml` (`enabled` / `target` / `include_runs` / `keep_last`), or under **Settings → Data & compliance → Backup & archive**. Archiving is one-way; to restore, download and copy the files back into `tasks/` and the project root memory documents (automatic re-import to be designed later).

### 11.4 Manual rollback after a failed upgrade

Windows release packages are currently **unsigned**. SHA256 checks download integrity, not publisher identity; a personal self-signed certificate does not remove public SmartScreen warnings. Download only from a release source you trust.

1. Stop Orcsy. Copy the **entire data directory and every project directory** to another safe location before changing the installation. `backup-config` contains only `config.yaml` and `sessions.json`, not tasks, skills, run logs or project repositories; automatic pre-upgrade backup is best-effort, so confirm the archive exists.
2. Obtain the previous application package from the trusted release source and verify its checksum. Keep the newer installation and data snapshot separately; do not launch the old version against the only copy of newer data—an old version may reject the new `config_version`.
3. Restore the matching pre-upgrade data/project snapshots, or use `orcsy restore-config <archive>` for configuration and sessions only after saving a full snapshot. Install the previous package, run `orcsy validate`, and confirm projects and tasks in the dashboard. If validation fails, stop and restore the saved snapshot rather than editing the only copy.

### 11.5 Release verification and support policy

The release workflow prepares artifacts and runs a prepublish smoke check. It validates every artifact's SHA256 sidecar, checks the CHANGELOG entry, extracts the Linux amd64 tarball, runs `python3 -m compileall`, and runs the packaged CLI with `--version`. It also checks the required files inside the Windows update and ARM64 archives.

Before installing a package:

1. Download the package and its matching `.sha256` file from a release source you trust.
2. Verify the SHA256 digest with the platform tool (`sha256sum` on Linux, `certutil -hashfile <file> SHA256` on Windows).
3. Keep the package and digest together while testing installation and rollback.
4. Record the Orcsy version, platform, package name, digest result, install result, and rollback result in the release checklist.

Support follows the policy in `CHANGELOG.md`: only the newest 1.x minor release receives support, including its patch fixes. Older 1.x minors do not receive backports after a newer minor is released. 0.x releases have no backport commitment; upgrade to the current release line for fixes.

The S4 production observation is a separate 4–8 week evidence period. A release checklist or smoke result is not evidence that S4 is complete.

### 11.6 Move to another computer

1. Install Orcsy on the new computer;
2. Close the program;
3. Copy the old data directory to the corresponding location;
4. Open `config.yaml` and update `projects[].path` to the new paths if needed;
5. Start the program and check that projects and tasks are present.

You can also set the `ORCSY_DATA_DIR` environment variable to move the whole data directory elsewhere (for example, an external drive).

---

## 12. FAQ and troubleshooting

### 12.1 The dashboard does not open / port is in use

- Check that the program is running (is the tray icon still there?);
- The default address is <http://127.0.0.1:5116>;
- If the port is occupied:
  - started with the configured port: Orcsy automatically picks a free port and prints it in the console;
  - started with an explicit `--port`: it exits with an error instead of silently changing ports (your explicit choice is respected);
- If the port is held by another Orcsy instance, this launch is cancelled with a "detected an existing Orcsy instance" notice, so two instances never scan/execute the same task queue; use `--port` with a different port to start a separate instance deliberately;
- Right-click the tray icon and choose **Exit** to stop both the dashboard server and the Orcsy process (running tasks are interrupted and reset for a rerun on next start). If the dashboard still responds after that, you have another independent instance running — close it too.

### 12.2 A task stays "Blocked"

Open the task and read **Agent result** plus the run log. Common causes:

- LLM request failed (timeout, 429, 500, 502, 503, 504): Orcsy retries with backoff; only after that does it mark blocked;
- The AI decided it lacks information or needs a human decision;
- An approval was rejected or timed out;
- A test command is missing or the toolchain is not installed;
- A merge conflict;
- The task was edited while it was running (`stale_lease`): the pre-commit check detected a change to the body, dependencies or model and skipped the commit; after confirming your change, click **Requeue**.

What to do:

1. Read the log to find the cause;
2. Improve the task description, add information, or narrow the scope;
3. Click **Requeue**; it will be picked up first on the next scan.

### 12.3 Will a task hang forever if nobody handles an approval?

No. After the approval timeout (default 30 minutes) it is automatically rejected; the AI receives the reason and either adjusts or finishes as blocked.

### 12.4 Will tasks be lost if I shut down or kill the process?

Task files are not lost. Execution progress is written into the task's **## Execution progress** section in real time. An interrupted task is reset to open on the next launch and re-queued.

If the interruption happened **after a WIP commit or after the merge completed**, Orcsy keeps the worktree and a resume checkpoint, so the next run continues from the existing result (the task is marked as resumed) instead of replaying the work or creating a duplicate commit. If the interruption happened while the Agent was still editing code (no WIP commit yet), uncommitted changes are discarded as before and the task runs again from scratch.

### 12.5 Dependency downloads fail on a slow network

Try, in order:

1. Settings → **Mirror management & speed test** → test → apply fastest;
2. Set `GOPROXY` / `PIP_INDEX_URL` / `npm_config_registry` / `HTTP_PROXY` under **Agent subprocess environment variables**;
3. Turn on **Write missing tool directories into the user PATH at task start**;
4. If your company has an internal mirror, add it on the mirror page and test it.

### 12.6 Which models are supported?

- OpenAI-compatible: DeepSeek, Zhipu GLM, Kimi, Qwen, OpenAI, Ollama, vLLM, etc.;
- Anthropic protocol: Claude official and compatible services.

Use **Fetch list** and **Test connection** to verify.

### 12.7 What should I watch out for when exposing the dashboard?

- By default it listens only on `127.0.0.1`, which is safest for local use;
- If exposed, you must set `web.auth_password`;
- A non-loopback address with an empty password refuses to start;
- Authentication is not TLS; use a reverse proxy with HTTPS for internet exposure;
- Never commit `config.yaml` to a repository.

### 12.8 Merge conflict / push failure

- Commits and merges are performed by the system; the AI does not operate Git directly;
- On a merge conflict, the `arranger/<project>` branch is kept, the task is marked blocked, and a human steps in;
- Push failures are usually credentials: use a token for HTTPS, a key for SSH;
- After fixing, click **Requeue**.

### 12.9 Does updating on Windows need administrator rights?

- In a user-writable install directory: fully zero-UAC;
- Under `Program Files` or another system directory: one UAC prompt; click **Yes** to continue. Cancel leaves the app running without updating;
- A failed update rolls back and keeps the install log.

### 12.10 Can I use it as a command-line scheduler without the dashboard?

Yes:

```bash
orcsy run --config config.yaml          # keep scheduling
orcsy run --config config.yaml --once   # one cycle, suitable for Task Scheduler / cron
```

The dashboard mode can also use `--no-sched` to keep only manual **Scan now**.

### 12.11 The tray icon is missing / I do not want a tray

- Start with `--no-tray`;
- Docker disables the tray automatically;
- The dashboard still works without a tray; just open the address. System notifications have no channel without a tray, though.

### 12.12 Where did the code go after a task finishes?

- Git project (default): after the independent review passes, changes land incrementally in the main working tree (uncommitted) — you confirm commit/push on the Pending-commit page;
- Git project (with `commit_and_merge` enabled): after review passes, Orcsy commits and merges back to the main branch automatically; pushed if a remote is configured;
- Non-Git project: edited directly in the project folder, no commit;
- Git project blocked/cancelled: the temporary copy is discarded and the main project folder is unchanged;
- Non-Git project blocked/cancelled: there is no temporary copy; changes the Agent already made stay in the project folder, so review or revert them yourself.

---

## 13. Glossary

| Term | Plain-English meaning |
|---|---|
| LLM | The AI service that provides the intelligence, e.g. DeepSeek, GPT, Claude |
| API Key | The "key" for calling the LLM service, like an account password |
| base_url | The "front door address" of the LLM service |
| Agent | The AI assistant that reads code, edits files, and runs commands |
| Task | A task file describing what to do; written as Markdown or imported from a remote Issue |
| Priority (P0–P4) | Who goes first; P0 is most urgent, P4 least |
| Status | Where the task is now: open, in progress, done, blocked, cancelled |
| AGENT.md | The project's employee handbook, telling the AI the rules |
| Git | A version-control tool that records every change |
| Repository (repo) | A project folder managed by Git |
| Commit | A recorded change in Git history |
| Branch | An independent line of work in Git |
| Worktree | A temporary working copy where the AI edits code without touching the main tree |
| Issue | A problem ticket on GitHub/Gitee/etc. |
| Token | The LLM billing unit; roughly "amount of text" |
| Approval | The AI pauses before a sensitive operation and waits for you to approve or reject |
| Skill | A specialized handbook for the AI |
| Mirror | An alternative download address, often faster in some regions |

---

## 14. Appendix: task template and command reference

### 14.1 General task template

```markdown
---
title: One sentence describing the work
priority: P2
status: open
labels: [bug]
assignee:
---

## Background / symptoms

What is happening now? What is wrong?

## Steps to reproduce (bugs)

1. …
2. …
3. …

## Expected result

What does "done" look like?

## Acceptance criteria

- [ ] …
- [ ] …

## Constraints

- Only change these files/modules;
- Do not change these things;
- Must pass this test/build command.
```

### 14.2 Command reference

```bash
# Initialize (source run)
uv run orcsy init --dir run

# Validate config and task files
uv run orcsy validate --config run/config.yaml

# Start the dashboard (with scheduled scanning)
uv run orcsy web --config run/config.yaml

# Run one cycle
uv run orcsy run --config run/config.yaml --once

# Keep scheduling without a dashboard
uv run orcsy run --config run/config.yaml

# Change the port
uv run orcsy web --config run/config.yaml --port 8080

# Allow LAN access (set a password!)
uv run orcsy web --config run/config.yaml --host 0.0.0.0

# Generate a blind-evaluation report and artifact bundle
uv run orcsy eval --manifest eval.yaml --out report.json --export bundle/

# Docker
docker compose up -d --build
docker compose logs -f
docker compose down

# Linux systemd
systemctl status orcsy
sudo systemctl restart orcsy
journalctl -u orcsy -f

# Initialize with a config profile (personal_fast | intranet_trusted | strict_team)
uv run orcsy init --dir run --profile intranet_trusted
```

### 14.3 Minimal configuration

```yaml
llm:
  provider: openai
  # Migrated to api_key_ref on first launch; you may also use secret://orcsy/llm/default
  api_key: "sk-your-key"
  base_url: https://api.deepseek.com/v1
  model: deepseek-chat

scheduler:
  interval_seconds: 300
  max_parallel_agents: 1

web:
  host: 127.0.0.1
  port: 5116
  open_browser: true
  auth_password: ""

projects:
  - name: my-app
    path: D:/Repos/my-app
    enabled: true
```

> For the full configuration reference, see `config.example.yaml` and `README.md` in the repository root.

---

**Hand the repetitive work to Orcsy and keep your time for what matters.**
