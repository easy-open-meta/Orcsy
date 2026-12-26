# Contributing to Orcsy

Thanks for helping. Issues and pull requests are welcome in **Chinese or English**.

By participating, you agree to follow our [Code of Conduct](CODE_OF_CONDUCT.md).

## Ways to help

- Report bugs and request features with the issue templates.
- Reproduce reports on Windows / Linux / Docker and add details.
- Improve docs and translations (README, `docs/`, dashboard i18n).
- Test local models (Ollama / vLLM) and share working configurations.
- Build task-source adapters — ZenTao and Azure DevOps are designed but not implemented yet; read `docs/design-task-sources.md` first.

## Development setup

Requirements: Python 3.11+, [uv](https://docs.astral.sh/uv/), Git, and Node.js 22.18+ for the dashboard (the i18n check imports the TypeScript language packs directly).

```bash
git clone https://github.com/easy-open-meta/Orcsy.git
cd Orcsy
uv sync

# Fast feedback: unit/subsystem tests in parallel, with JUnit/JSON reports
uv run python tests/run_all.py --unit-only --jobs 4 \
  --junit-xml reports/unit.xml --json-report reports/unit.json --log-dir reports/logs

# Full suite (slower; some e2e tests need a browser/desktop)
uv run python tests/run_all.py

# List discovered tests / run one e2e tier / run a shard
uv run python tests/run_all.py --list
uv run python tests/run_all.py --e2e-only
uv run python tests/run_all.py --unit-only --shard 1/2

# Strict syntax gate: unbound/undefined variables and bad self/cls parameters
# (uses pyrightconfig.json; type-inference noise is disabled intentionally)
npx --yes pyright@1.1.390

# Lint budget: the repo carries pre-existing ruff findings (tools/lint_baseline.json);
# the check only fails on findings that are not in the baseline. Keep the ruff version in
# sync with ci.yml and the baseline.
uvx ruff@0.17.8 check . --output-format json --output-file ruff-report.json || true
uv run python tools/lint_budget.py ruff-report.json
```

After clearing findings, refresh the baseline with
`uv run python tools/lint_budget.py ruff-report.json --update` and commit it.

Tests never write to your real OS credential store. A data directory under the system temp directory
gets the 0600 `secrets.json` directly instead of auto-detecting the keyring, and the runner pins
`ORCSY_SECRET_BACKEND=file` as well. On a machine with a working credential store (any Windows
desktop) a test that saved a key would otherwise write test keys into your real store — under the
old fixed entry names, on top of the real instance's key. Keep tests on temp directories, and do
not point them at the installed instance (`%APPDATA%\Orcsy`).

The demo script creates a tiny project and a matching config without touching your real data:

```bash
uv run python tools/seed_demo.py
```

### Dashboard

The dashboard is Vue 3 + Vite and is embedded into `orcsy/dashboard_html.py` as a single file.

```bash
cd dashboard
npm ci
npm run build
# Every UI string must have an entry in both language packs (exit code 1 otherwise).
# Needs Node 22.18+ (the script imports the .ts packs directly).
node ../tools/i18n_missing.mjs
cd ..
uv run python tools/gen_page.py
# Fails when orcsy/dashboard_html.py no longer matches dashboard/src.
uv run python tools/check_page_sync.py
```

`orcsy/dashboard_html.py` is tracked: commit the regenerated file together with dashboard changes.
UI text goes through `t()` / `it()` / `tFmt()` from `dashboard/src/lang.ts` — including dialog
confirmations and toasts, not only templates. Keys are the Simplified Chinese source text with
`{p0}`-style placeholders; add new keys to both `src/locales/en.ts` and `src/locales/zhTW.ts`.

### Continuous integration

`.github/workflows/ci.yml` runs on every push and pull request: the static checks above
(pyright, ruff budget, i18n keys, dashboard build + page sync) on Linux, and the unit/subsystem
suite in parallel on Windows and Linux. Both unit jobs upload JUnit/JSON reports and per-test
logs (`reports/`). The workflow is not yet a required status check — set it under
Settings → Branches when you are ready to make it a merge gate.

Test layout, isolation rules, tiers and runner flags are documented in
[`tests/README.md`](tests/README.md).

## Code layout

| Path | Contents |
|---|---|
| `orcsy/` | Core: scheduler, executor, LLM client, web API, config, security |
| `dashboard/` | Vue 3 dashboard (single-file build) |
| `tests/` | Unit tests (`test_*.py`) and standalone e2e scripts (`e2e_*.py`) |
| `docs/` | User guides (Chinese/English) and design documents |
| `build/` | Packaging and release helpers |
| `tools/` | Page generators, CI check scripts (ruff budget, page sync, i18n), demo seed script |

## Pull requests

- Keep one logical change per PR and describe the user-visible effect.
- Add or update tests; run `uv run python tests/run_all.py --unit-only` before opening.
- Update README/docs when behavior or configuration changes. The website guides are generated from `docs/` (pandoc + `tools/gen_guide_toc.py`).
- UI changes: include before/after screenshots, and check both light/dark themes plus a narrow viewport.
- Use conventional commit subjects: `feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`.
- Never commit API keys, tokens, private repository paths, or personal `config.yaml`.

## Adding a task source

Task sources map remote issues (ZenTao, Azure DevOps, …) into the Markdown task format. Read `docs/design-task-sources.md` and open an issue before starting a large PR so the adapter interface stays consistent.

## Security

Please do not open public issues for vulnerabilities. See [SECURITY.md](SECURITY.md).
