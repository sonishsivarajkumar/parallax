# Changelog

## 0.1.0 - 2026-12-07

First public release.

- Reasoning engine: expansion, breadth pass, UCB depth allocation with pruning, red-team challenge, Monte-Carlo ranking with P(shortlist), rank intervals and pursue/validate/set-aside decisions.
- LLM providers: Claude via the Anthropic API, Amazon Bedrock and Google Vertex AI (structured outputs), plus a deterministic offline provider.
- Connectors: Europe PMC, PubMed, ClinicalTrials.gov, Open Targets (including candidate generators), gnomAD constraint, and local internal data.
- Six decision playbooks.
- SQLite workspace with versioned runs and notes; FastAPI REST API; zero-build web UI; Markdown memos.
- CLI: `init`, `run`, `serve`, `demo`, `report`, `playbooks`, `sources`.
