# Release checklist

Maintainer-facing checklist for a public release. Keep it short; the goal is to avoid version drift between the package, dashboard, docs and website.

## Before tagging

- [ ] Version is identical in: `orcsy/__init__.py`, `pyproject.toml`, `dashboard/package.json`, `dashboard/package-lock.json`, README badges, `docs/用户指南.md`, `docs/user-guide.md`, `website/index.html`, `website/guide.html`, `website/guide-en.html`.
- [ ] `CHANGELOG.md` has a `## [x.y.z] — YYYY-MM-DD` section and the top `[Unreleased]` section is empty or intentional.
- [ ] Tests: `uv run python tests/run_all.py` passes, or `--unit-only` plus the e2e tests affected by the change.
- [ ] Dashboard rebuilt: `cd dashboard && npm run build`, then `uv run python tools/gen_page.py`; commit `orcsy/web/dashboard_html.py` if it changed.
- [ ] Bilingual guides updated, then website pages regenerated from `docs/` (pandoc + `uv run python tools/gen_guide_toc.py`).
- [ ] Prompt audit done if triggered: the default/recommended model tier or a harness preset's default model changed in this release, or role prompts in `orcsy/agent/prompts.py` gained ≥3 new rules since the last release. Audit for rules written for older models that may be stale, conflicting/duplicated rules (Frankenprompt), output-contract and `finish` semantics consistency, and `guide_max_chars` fit; record the verdict in CHANGELOG or `docs/design-agent-loop-assessment.md` §5. See `docs/design-agent-loop-assessment.md`.
- [ ] Windows and Linux artifacts built; `uv run python build/verify_packages.py <dist-dir> <version>` passes.

## Tag and publish

- [ ] Push `main`; the `Release` workflow creates tag `Vx.y.z` and the GitHub Release when the tag does not exist (or trigger it manually from Actions).
- [ ] Verify the release has all expected assets and `.sha256` files (currently 18 assets).
- [ ] Smoke-test the Windows installer and the Linux tarball/CLI on clean machines.
- [ ] Publish the Gitee release separately with `uv run python build/release.py` when Gitee packages are required.
- [ ] Deploy the updated website static files and Docker image through the usual deployment path.

## After release

- [ ] Close the milestone and update `docs/roadmap.md` if priorities changed.
- [ ] Post the release notes to the communities that follow the project; write one short demo clip if the release has a visible feature.
- [ ] Watch issues/Discussions for regressions for the first 48 hours.
