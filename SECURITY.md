# Security policy

Please **do not** open public issues for vulnerabilities. Report them privately through GitHub's **"Report a vulnerability"** (Security → Advisories) on this repository. We aim to acknowledge within 3 business days.

Scope notes:

- The built-in web server has **no authentication**; deploy it behind your SSO proxy (see `docs/deployment.md`).
- Third-party text (abstracts, trial records) is untrusted input to both the UI and the LLM; report any escaping or prompt-injection issue that affects outputs.
