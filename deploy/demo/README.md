# Orcsy public demo site

Deployed at <https://orcsy-demo.oscode.top>. This is an isolated, read-only
showcase instance — **it contains no real LLM API key and never calls a paid
provider**.

## Security model

- **Mock LLM only.** `orcsy-demo-llm` runs `mock_llm.py` on a private Compose
  network with no published port. The app config uses a fake demo key and
  `base_url: http://orcsy-demo-llm:8000/v1`; the mock returns deterministic
  tool calls to finish the two demo tasks and passes the review gate.
  Visitor-created tasks are recognized as guest tasks: the mock writes a
  `DEMO_NOTE.md` summary and runs the existing tests, clearly reporting that
  the mock does not implement arbitrary requirements or call a real model.
- **Separate from production.** Containers (`orcsy-demo`, `orcsy-demo-llm`),
  network (`orcsy-demo-net`), bind mounts (`./data`, `./projects`) and port
  (`127.0.0.1:5117`) are independent from the production stack. No production
  key, session, config or repository is mounted.
- **Shareable demo login password.** The public password is intentionally
  simple (`demo`), documented in the root README for visitors, and also written
  to `deploy/DEMO_ACCESS.txt` (gitignored). It is never the production password
  and `web.api_keys` is empty; login rate limits are enforced by OpenResty.
- **Nginx read-only method allowlist.** Besides `GET`/`HEAD`, only these POST
  routes are allowed: `/api/login`, `/api/logout`, `/api/scan`, `/api/task`
  (quick-add / create demo task), `/api/project/diff`, `/api/commit-message`,
  `/api/project/commit`. Everything else (`/api/config`, task delete/batch,
  project mutation, skills, updater, restart, ...) returns 403 from OpenResty.
  Login/scan/task/commit-message/commit have per-IP rate limits. Demo responses
  are `noindex`.
- **Disposable state + auto reset.** `reset-demo.sh` (cron every 10 minutes)
  restores the snapshot once the pristine state diverges (the open
  `P2-add-subtract` task is consumed, a guest task was added, or `DEMO_NOTE.md`
  exists). Visitors can click **Scan now** to watch the mock Agent fix the
  built-in task or a newly created guest task, then review the diff, generate a
  mock commit message and approve a local commit; no remote push exists.
- **Resource caps.** Mock `read_only` + `tmpfs /tmp`, 128 MB / 0.5 CPU;
  app 512 MB / 1 CPU; both with `no-new-privileges`.

## Layout

- `mock_llm.py` — deterministic OpenAI-compatible mock (chat completions,
  model list, commit-message generation; no external calls).
- `make_config.py` — generates `data/config.yaml` from `config.example.yaml`
  with mock endpoints, isolated settings, dashboard password hash and review
  mock model (`orcsy-demo-review`).
- `docker-compose.yml` — two-service demo stack (`orcsy-demo-llm`,
  `orcsy-demo`).
- `nginx-orcsy-demo.conf` — OpenResty vhost template (TLS wildcard cert is
  reused from `/www/sites/orcsy-live./ssl/` during deploy, with its own site
  directory/cert copy).

## Deploy / update

From the repository root (Git Bash):

```bash
bash deploy/deploy-demo-server.sh
```

The script builds a fresh demo project (`tools/demo_project`), seeds P1 once
against the mock LLM to produce an archived task + pending diff + run log,
snapshots that state, installs the nginx vhost, reloads OpenResty, starts the
stack and prints the access file path. The password defaults to the public
`demo` value (override with `DEMO_PASSWORD=...` if needed).

Manual reset after consumer testing:

```bash
ssh -i ~/.ssh/orcsy_deploy -p 50804 root@38.76.193.44 \
  '/root/orcsy-demo/reset-demo.sh'
```

(The script is a no-op while `projects/demo-calc/tasks/P2-add-subtract.md`
still exists.)