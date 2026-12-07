# Changelog

## 0.2.0 - 2026-12-07

Everything from the 0.1 roadmap.

- **Connectors**: `targetprofile` (Open Targets dossier: UniProt function, tractability, safety liabilities, DepMap essentiality, mouse phenotypes, clinical-stage drugs), `gtex`, `openfda` (labels + FAERS), `chembl`, `uniprot`, plus the `opentargets.drugs_for_target` candidate generator.
- **Knowledge base**: completed runs are indexed per entity; the new `knowledge` source feeds prior evidence (with original citations) into new runs. `parallax kb`, `/api/knowledge`, and a Knowledge tab.
- **What-if**: re-rank under new criterion weights without new searches; save as a new version. API, UI sliders and MCP tool.
- **Auth and roles**: `parallax users add/list/remove`, `serve --auth`, viewer/editor/admin, hashed tokens, a sign-in UI.
- **Discussion**: threaded notes attached to a candidate and optionally to one criterion score; reply in the UI.
- **Evaluation**: `parallax eval` with P@k, R@k, AP, nDCG@k, MRR and Brier; a retrospective benchmark format; a synthetic hidden-truth benchmark (runs in CI).
- **Search**: `allocation: round_robin` baseline alongside the default UCB allocation.
- **MCP server**: `parallax mcp` (12 tools; `--read-only` exposes 9).
- **Store migration** for v0.1 workspaces (adds `notes.parent_id`).

## 0.1.0 - 2026-12-07

First public release.

- Reasoning engine: expansion, breadth pass, UCB depth allocation with pruning, red-team challenge, Monte-Carlo ranking with P(shortlist), rank intervals and pursue/validate/set-aside decisions.
- LLM providers: Claude via the Anthropic API, Amazon Bedrock and Google Vertex AI (structured outputs), plus a deterministic offline provider.
- Connectors: Europe PMC, PubMed, ClinicalTrials.gov, Open Targets (including candidate generators), gnomAD constraint, and local internal data.
- Six decision playbooks.
- SQLite workspace with versioned runs and notes; FastAPI REST API; zero-build web UI; Markdown memos.
- CLI: `init`, `run`, `serve`, `demo`, `report`, `playbooks`, `sources`.
