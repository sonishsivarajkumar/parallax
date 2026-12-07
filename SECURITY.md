# Security policy

Please **do not** open public issues for vulnerabilities. Report them privately through GitHub's **"Report a vulnerability"** (Security → Advisories) on this repository. We aim to acknowledge within 3 business days.

Scope notes:

- The web server is open unless started with `--auth` (token auth with roles). Always use `--auth` and TLS for shared deployments (see `docs/deployment.md`).
- API tokens are stored as SHA-256 hashes; rotate them by removing and re-adding the user.
- Third-party text (abstracts, trial records) is untrusted input to both the UI and the LLM; report any escaping or prompt-injection issue that affects outputs.
