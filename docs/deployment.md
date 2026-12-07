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

## Hardening checklist

- Put the workspace behind your SSO reverse proxy (OAuth2 Proxy, Azure App Proxy, …); the built-in server has no authentication.
- Run with `--no-allow-runs` for read-only review deployments.
- Back up the `.db` file; runs are immutable JSON documents and versions are append-only.
- Mirror public sources (Europe PMC, Open Targets releases) for reproducibility, and pin `PARALLAX_CACHE` per project.
- Log provider usage with your cloud provider's native tooling.
