---
name: env-setup
description: "Environment guidance when a project's language/toolchain is missing — preflight diagnosis, mirror speed test and source selection, idempotent install (package manager first, direct CN-mirror download fallback when no proxy), in-session PATH/variable repair, then verify and resume the task."
scope: global
enabled: true
origin: created
---

# Environment Setup: Preflight and Repair for Missing Toolchains

Use this skill when `run_command` returns "command X not found (not installed or not on PATH)".
The flow is a closed loop of **preflight → repair → verify**: re-verify after every
stage and decide the next step from the latest result, rather than blindly running
a fixed checklist from top to bottom.

## Stage 1: Preflight (diagnose before touching anything)

Collect facts in order. **Do not skip preflight and install directly** — many
"command not found" cases are actually installed already:

```powershell
# Windows (replace <cmd> as needed)
where <cmd>
Get-Command <cmd> -ErrorAction SilentlyContinue
```
```bash
# macOS / Linux
command -v <cmd> || true
```

Preflight decision table:

| Result | Conclusion | Action |
|---|---|---|
| Found | Already installed | Use it directly; if the bare name still fails, it's an invocation issue — check spelling/version suffix |
| Not found, but present in common install dirs (check Program Files, %LOCALAPPDATA%\Programs, ~\scoop\shims, /usr/local/bin etc. with dir/ls) | Installed but not on PATH | **Do NOT reinstall**: call it by absolute path (the allowlist matches by file name, `go.exe` ≡ `go`), or register the user-level PATH per Stage 3 |
| Genuinely not installed | Install needed | Go to Stage 2 |

**probe-before-install**: when the binary is already on disk, only PATH
registration is needed — re-downloading hundreds of MB is pure waste.

## Stage 2A: Install via the system package manager (preferred when the network is fine, idempotent)

Pick the first **already available** package manager by platform priority
(confirm which exists with `where` first):

| Platform | Package manager | Example |
|---|---|---|
| Windows | winget (preferred) | `winget install --id GoLang.Go -e --accept-source-agreements --accept-package-agreements` |
| Windows | scoop | `scoop install go` |
| Windows | choco | `choco install golang -y` |
| macOS | brew | `brew list go >/dev/null 2>&1 \|\| brew install go` |
| Linux (deb) | apt | `apt-get install -y golang` |
| Linux (rpm) | dnf | `dnf install -y golang` |
| General | Official channel | nvm for Node, uv for Python — refer to official docs |

**winget and official sources are mostly overseas CDNs and often time out on
networks without a proxy in mainland China.** When the install output shows
network errors (`timeout`, `connection reset`, `0x80072ee2`, etc.), do not retry —
switch straight to Stage 2B mirror download.

## Stage 2B: Direct download from CN mirrors when there is no proxy (auto-switch when the package manager fails or is unavailable)

CN mirrors below are **domestic CDNs reachable with no proxy at all**. First run a
3-second probe to choose the route (always execute PowerShell via
`powershell -NoProfile -Command`):

```powershell
try { Invoke-WebRequest -Uri "https://go.dev" -TimeoutSec 3 -UseBasicParsing | Out-Null; "official source reachable" }
catch { "official source unreachable -> use mirror download" }
```

**Source priority**: if the body ends with a **"Mirror speed test selection" dynamic
section** (appended after the system measures latency), use its first source. If the
section is absent, you may call the `speedtest_mirrors` tool (optionally for a single
category, e.g. `{"category": "go_dist"}`) to get the fastest ordering — the result is
synced to the dashboard. If neither exists, fall back to the default order below.

Download/install commands in this section are **also subject to the access-permission
approval gate**: in ask-before-change / autonomous modes they hang until the user
approves (the approval dialog shows the full command, so the user can see the download
source and target path). If rejected, finish with action=blocked explaining the missing
environment.

### General flow (zip-extract style: no admin, no proxy, idempotent)

1. Download the zip from a mirror: `Invoke-WebRequest -OutFile`, give run_command a
   generous `timeout_seconds: 600`; set `$ProgressPreference='SilentlyContinue'` first,
   otherwise the download is noticeably slower;
2. Extract to a **user-writable directory** `%LOCALAPPDATA%\Programs`
   (`Expand-Archive -Force`, no admin rights needed; do not extract into Program Files);
3. **Register the user-level PATH immediately after install, don't defer it to the
   end**: `[Environment]::SetEnvironmentVariable("PATH", "$userPath;$bin", "User")`
   (avoid `setx` — it has a 1024-character truncation trap);
4. PATH registration only affects newly started processes; verify in the current
   session by **absolute path**. run_command re-reads the latest user PATH each time,
   so from the next command the bare name works;
5. For installers that require administrator rights (msi/exe), do not act on your own —
   finish with action=blocked and ask the user in notes to install manually, then rerun the task.

### Example: install Go (complete flow, directly executable)

```powershell
$ProgressPreference = 'SilentlyContinue'
$Arch = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "arm64" } else { "amd64" }
# golang.google.cn is Go's official China mirror, reachable without a proxy
$Ver = ((Invoke-WebRequest "https://golang.google.cn/VERSION?m=text" -UseBasicParsing -TimeoutSec 15).Content -split "`n")[0].Trim()
$Zip = "$env:TEMP\$Ver.windows-$Arch.zip"
Invoke-WebRequest "https://golang.google.cn/dl/$Ver.windows-$Arch.zip" -OutFile $Zip -UseBasicParsing
Expand-Archive $Zip "$env:LOCALAPPDATA\Programs" -Force          # yields ...\Programs\go
$GoBin = "$env:LOCALAPPDATA\Programs\go\bin"
$UserPath = [Environment]::GetEnvironmentVariable("PATH", "User")
if ($UserPath -notlike "*$GoBin*") { [Environment]::SetEnvironmentVariable("PATH", "$UserPath;$GoBin", "User") }
if (-not [Environment]::GetEnvironmentVariable("GOPROXY", "User")) {
  [Environment]::SetEnvironmentVariable("GOPROXY", "https://goproxy.cn,direct", "User")  # module pulls also go domestic
}
& "$GoBin\go.exe" version                                        # verify in current session
```

If the download fails, switch to the backup mirror (same file names):
`https://mirrors.aliyun.com/golang/`.
(USTC / Huawei Cloud mirrors have hotlink protection or campus-network restrictions
and proved unstable in practice — do not use them.)
macOS/Linux equivalents: download `*.darwin-arm64.tar.gz` / `*.linux-amd64.tar.gz`
from a mirror, extract to `~/.local/go`, add `~/.local/go/bin` to PATH (ask the user
for consent before modifying `~/.profile` / `~/.zshrc`).

### Direct CN mirror sources for common runtimes (no proxy needed)

| Software | Mirror download | Notes |
|---|---|---|
| Go | https://golang.google.cn/dl/ | Official China mirror; backup mirrors.aliyun.com/golang/ |
| Node.js | https://npmmirror.com/mirrors/node/ | Pick zip by version/arch, extract and use |
| Python | https://mirrors.huaweicloud.com/python/ | Backup npmmirror.com/mirrors/python/ |
| JDK (Temurin) | https://mirrors.tuna.tsinghua.edu.cn/Adoptium/ | After unzip, put `JAVA_HOME` into env.vars |
| Go modules | `GOPROXY=https://goproxy.cn,direct` | Configure once, effective permanently |
| npm packages | `npm config set registry https://registry.npmmirror.com` | Or pass `--registry` each time |
| pip packages | `-i https://pypi.tuna.tsinghua.edu.cn/simple` | Or `PIP_INDEX_URL` in env.vars |

Install constraints (both 2A and 2B must follow):

- **Idempotent**: detect before installing (e.g. `brew list X || brew install X`),
  never reinstall what exists;
- **Install only the toolchain the task explicitly needs**; do not opportunistically
  upgrade/install unrelated software; use only official package names and the mirror
  sources in the table above, never download executables from other sites;
- Installation may take 10–30 minutes; when a large download times out, retry the
  **same command with a longer timeout** — do not run a second installer concurrently;
- If all download paths fail (mirrors unreachable too) → finish with action=blocked,
  write the tried mirrors and software versions in notes, and ask the user to configure
  a proxy (`HTTP_PROXY` in env.vars) or install manually, then rerun.

## Stage 3: In-session repair (still not found after install)

If installation succeeded but the bare-name command is still unavailable, try in order:

1. **Retry the bare name directly** — run_command re-reads the latest user PATH from
   the registry each time and resolves common install dirs (Program Files / WinGet
   Links / scoop shims / %LOCALAPPDATA%\Programs etc.); after install it usually works
   immediately, no dashboard restart needed;
2. **Call by absolute path**: e.g. `"%LOCALAPPDATA%\Programs\go\bin\go.exe" build ./...`
   (the allowlist matches by file name, absolute paths are permitted);
3. **Toolchain convention variables**: when sdkmanager/gradle etc. locate dependent
   toolchains via `JAVA_HOME`/`ANDROID_HOME`, add these variables in the dashboard
   Settings → "Agent subprocess environment variables" (i.e. `env.vars` in
   config.yaml, e.g. `JAVA_HOME=C:\Program Files\Eclipse Adoptium\jdk-17`), save and retry;
4. If nothing works: finish with action=blocked, and in notes state clearly the
   **installations already completed**, the **actions suggested for the user**
   (specific PATH / env.vars key-values to add), and that **rerunning this task resumes**.

## Verify and wrap up

After any repair action, verify before returning to the task:

1. `<cmd> version` or the project's own minimal verification command (e.g. `go build ./...`) passes;
2. Pass → resume the original task; fail → back to Stage 1 and re-preflight (at most
   one more round, do not loop forever);
3. Leave a trail in the task's "execution progress" throughout (what was installed,
   version, verification result), so a rerun after interruption does not re-diagnose.

## Dependency fetch failures (network problems)

When `go mod download` / `npm install` / `pip install` shows `unexpected EOF`,
`i/o timeout`, `TLS handshake timeout`, `connection reset`, etc., it is usually an
unstable overseas source — **not a code problem**:

- First confirm the official source is unreachable with the Stage 2B 3-second probe,
  then **configure a mirror and retry once** (dashboard Settings → "Agent subprocess
  environment variables" or `env.vars` in config.yaml):
  - Go: `GOPROXY=https://goproxy.cn,direct`
  - Node: `HTTP_PROXY` pointing at the local proxy, or `npm config set registry https://registry.npmmirror.com`
  - Python: `PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple`
- These are global settings; when you cannot change them yourself, finish with
  action=blocked and spell out the suggested `env.vars` key-values so the user can
  adjust and rerun;
- Do not retry the same download command more than twice — retries only burn turns and time.
