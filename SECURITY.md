# Security Policy

## Supported versions

Security fixes target the latest 0.38.x release. Older releases may not receive patches; upgrade to the latest build before reporting.

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub:

**Security tab → Report a vulnerability** (GitHub Security Advisories)

Do not open a public issue for a security problem. Include:

- Orcsy version and install method (Windows installer / Linux package / Docker / source)
- Operating system
- A minimal reproduction and the impact you observed
- Relevant logs or configuration **with API keys, tokens and private paths removed**

We aim to acknowledge reports within 7 days and will credit reporters in the advisory unless you prefer otherwise.

## Threat model and scope

Orcsy executes commands and edits files by design. It assumes the managed project is trusted and that the operator reviews the final commit.

Relevant controls:

- Dashboard login is mandatory on any non-loopback bind (PBKDF2 password storage).
- Secrets are masked before model calls and restored only when written back to files.
- A unified egress allowlist covers application-initiated HTTP.
- File tools are confined to the project; commands go through a whitelist and three permission modes.
- Tasks run in isolated git worktrees; the final commit and push require human approval.
- An append-only audit log records write operations and settings changes.

Orcsy is **not** a sandbox for hostile code. Do not run untrusted repositories with permissive permission modes or with command restrictions disabled. Reports that require an already-compromised host, a malicious model provider, or running untrusted code with deny rules turned off are generally out of scope.
