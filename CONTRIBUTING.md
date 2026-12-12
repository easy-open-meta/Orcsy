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

Requirements: Python 3.11+, [uv](https://docs.astral.sh/uv/), Git, and Node.js 20+ for the dashboard.

```bash
git clone https://github.com/easy-open-meta/Orcsy.git
cd Orcsy
uv sync

# Fast feedback: unit and subsystem tests only
uv run python tests/run_all.py --unit-only

# Full suite (slower; some e2e tests need a browser/desktop)
uv run python tests/run_all.py

# Strict syntax gate: unbound/undefined variables and bad self/cls parameters
# (uses pyrightconfig.json; type-inference noise is disabled intentionally)
npx --yes pyright@1.1.390
```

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
cd ..
uv run python tools/gen_page.py
```

`orcsy/dashboard_html.py` is tracked: commit the regenerated file together with dashboard changes.

## Code layout

| Path | Contents |
|---|---|
| `orcsy/` | Core: scheduler, executor, LLM client, web API, config, security |
| `dashboard/` | Vue 3 dashboard (single-file build) |
| `tests/` | Unit tests (`test_*.py`) and standalone e2e scripts (`e2e_*.py`) |
| `docs/` | User guides (Chinese/English) and design documents |
| `build/` | Packaging and release helpers |
| `tools/` | Page generators, demo seed script |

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
