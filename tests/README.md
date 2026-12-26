# Test suite

All tests are plain Python scripts with a `main()` entry point, executed in isolated
subprocesses by `tests/run_all.py` (module-level singletons such as config/log stores
never leak between test files).

## Tiers

| Tier | Files | Purpose |
|---|---|---|
| Unit / subsystem | `test_*.py` | Fast, deterministic checks of modules and workflows (no real browser needed). |
| E2E | `e2e_*.py` | Cross-module workflows; some need a local browser/desktop or fixed ports, so they are not part of the PR unit gate. |

## Runner

```bash
uv run python tests/run_all.py --unit-only              # PR gate (parallel by default)
uv run python tests/run_all.py --unit-only --jobs 1     # serial debugging
uv run python tests/run_all.py --unit-only --retries 1 # rerun failed cases once (CI flake)
uv run python tests/run_all.py --e2e-only               # run e2e suite
uv run python tests/run_all.py masking                  # filename filter
uv run python tests/run_all.py --list                   # show discovery/ports/serial flags
uv run python tests/run_all.py --shard 1/2              # CI sharding (INDEX/COUNT)
uv run python tests/run_all.py --unit-only \
  --junit-xml reports/unit.xml --json-report reports/unit.json --log-dir reports/logs
```

Options: `--timeout N` (per test, default 120s), `--jobs N` (default `min(4, CPU)`),
`--fail-fast`, `--retries N` (rerun failed cases up to N extra full rounds; default 0),
`--junit-xml`, `--json-report`, `--log-dir`.

Scheduling is resource-aware: tests that reference the same local port are never run
concurrently, and system-level tests marked `# orcsy-test: serial` (or listed in
`_SERIAL_TESTS` in `tests/run_all.py`) run exclusively. A test may be pinned to serial
by adding that marker near its top.

## Isolation rules

- Use `tempfile.mkdtemp()`/`TemporaryDirectory()` for data directories; never point tests
  at the real user profile, `%APPDATA%\Orcsy`, or a production instance.
- The runner pins `ORCSY_SECRET_BACKEND=file` and `ORCSY_SKIP_UPDATE_CHECK=1`, so tests
  never write into the real OS credential store or start update-check threads.
- Prefer explicit cleanup in `finally`; tests must be re-runnable without side effects.

## Adding a test

Add `tests/test_<area>.py` with `check_*()` functions called from `main()`. Keep it
standalone-runnable (`uv run python tests/test_<area>.py`) and run
`uv run python tests/run_all.py <area>` before committing.
