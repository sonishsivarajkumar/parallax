# Contributing to Parallax

Thanks for helping. Good first contributions are **connectors**, **playbooks**, UI improvements and **evaluation benchmarks**.

## Setup

```bash
git clone https://github.com/sonishsivarajkumar/parallax && cd parallax
python -m venv .venv && source .venv/bin/activate
make dev          # editable install with dev + anthropic extras, pre-commit hooks
make lint typecheck test
parallax demo     # sanity-check the UI
```

## Ground rules

- **No live network calls in tests.** Mock HTTP with `respx`; use the offline provider or a fake `LLM`.
- **Ranking logic stays in code.** Prompts can change freely; scoring, pruning and ranking are deterministic and tested.
- **Every claim must be traceable.** New pipeline stages must emit `TraceStep`s and keep evidence → step → root links intact (see `tests/test_engine.py`).
- **Escape untrusted text in the UI.** Abstracts and trial records are third-party content.
- Keep PRs focused; include tests and docs. Run `make fmt` before pushing.

## Commit style

Conventional-ish prefixes help the changelog: `feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`.

## Code of conduct

Participation is governed by our [Code of Conduct](CODE_OF_CONDUCT.md).
