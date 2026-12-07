# Deployment (including inside an enterprise)

Parallax is a single Python package with a SQLite workspace file, so it can run on a laptop, a VM or a container.

```bash
docker compose up --build      # http://localhost:8765, data in ./data
```

## Choosing where reasoning runs

| Requirement | Configuration |
|---|---|
| Nothing may leave the machine (air-gapped evaluation) | `PARALLAX_LLM=offline`, internal sources only, plus mirrored public data |
| Data must stay inside our AWS account | `PARALLAX_LLM=bedrock`, `PARALLAX_REGION=<region>`, IAM role on the host |
| Data must stay inside our GCP project | `PARALLAX_LLM=vertex`, `PARALLAX_REGION=global`, `PARALLAX_GCP_PROJECT=<id>`, ADC credentials |
| Fastest path | `PARALLAX_LLM=claude`, `ANTHROPIC_API_KEY` (or `ant auth login`) |

`PARALLAX_EFFORT` (`low` … `max`, default `high`) trades depth of model reasoning against cost and latency.

## What leaves your boundary

- **Public connectors** send *search queries* (candidate names plus criterion keywords) to public APIs. If candidate names are confidential, restrict `run.sources` to `internal` and mirrored datasets.
- **The LLM provider** receives the framed question, candidate descriptions and the snippets selected for each extraction or scoring call, including snippets from internal data.
- **Internal files** are never uploaded wholesale. Citations reference them as `dataset#row` and never include local paths.

## Users, roles and tokens

```bash
parallax users add alice --role admin      # prints an API token once; store it in your secret manager
parallax users add bob --role editor
parallax users add carol                   # viewer by default
parallax serve --auth --host 0.0.0.0
```

| Role | Can |
|---|---|
| `viewer` | Read everything, explore what-ifs, search the knowledge base |
| `editor` | + post notes and replies, launch runs, save what-if versions |
| `admin` | + manage users (`/api/users`) |

Tokens are stored only as SHA-256 hashes. The UI asks for a token and keeps it in the browser's local storage; API clients send `Authorization: Bearer <token>`. With `--auth`, note authors are always the authenticated user.

## Hardening checklist

- Use `--auth`, and terminate TLS at your reverse proxy. For single sign-on, put the workspace behind your SSO proxy (OAuth2 Proxy, Azure App Proxy, …) and issue per-team tokens.
- Run with `--no-allow-runs` for review-only deployments, and `parallax mcp --read-only` for agent access.
- Back up the `.db` file; runs are immutable JSON documents and versions are append-only.
- Mirror public sources (Europe PMC, Open Targets releases) for reproducibility, and pin `PARALLAX_CACHE` per project.
- Log provider usage with your cloud provider's native tooling.
