<div align="center">

# Parallax

**Open-source scientific reasoning for high-stakes R&D decisions.**

Parallax investigates *hundreds* of possibilities in breadth **and** depth, weighs evidence for and against each one with uncertainty made explicit, and delivers a ranked, fully traceable answer in a shared workspace your team can inspect, challenge and build on.

[![CI](https://github.com/sonishsivarajkumar/parallax/actions/workflows/ci.yml/badge.svg)](https://github.com/sonishsivarajkumar/parallax/actions/workflows/ci.yml)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12%20%7C%203.13-blue)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-261230.svg)](https://github.com/astral-sh/ruff)

[Quickstart](#quickstart) · [How it works](#how-it-works) · [Evaluation](docs/evaluation.md) · [Playbooks](docs/playbooks.md) · [Connectors](docs/connectors.md) · [Agents (MCP)](docs/mcp.md) · [Deployment](docs/deployment.md) · [Architecture](docs/architecture.md)

</div>

---

## Why

Every high-stakes scientific decision has blind spots:

- **Overlooked opportunities.** Promising indications, mechanisms and repositioning options never get serious consideration because expert time is finite.
- **Unrecognised risk.** Contradictory evidence, safety liabilities and translational gaps surface after time and capital are committed.

Human experts go **deep on a few** options. General-purpose chat assistants go **broad but shallow**. Parallax does **breadth and depth**: it systematically screens the whole option space, spends extra investigation where the evidence says it will change the decision, red-teams the leaders, and shows its working for every number.

## Highlights

| | |
|---|---|
| 🔭 **Breadth → depth search** | Every candidate gets a first pass on every criterion; a depth budget is then allocated by an uncertainty-aware (UCB) rule, and dominated options are set aside with a recorded reason. |
| ⚖️ **Evidence for *and* against** | Each claim is cited, tagged to criteria and marked supporting / conflicting with a strength. A sceptical red-team pass hunts for disconfirming evidence on the top candidates. |
| 📏 **Uncertainty you can see** | Every score is an estimate *with a range*. Ranking is Monte-Carlo over those ranges, so you get **P(shortlist)** and a rank interval, not false precision. |
| 🧭 **Your criteria, your weights** | Six built-in playbooks (indication selection, target prioritisation, safety triage, clinical strategy, due diligence, portfolio) or define your own in YAML. |
| 🔒 **Your data stays yours** | Bring internal tables, DE results and notes; they are searched locally. Run fully offline, or with Claude via the Anthropic API, Amazon Bedrock or Google Vertex AI inside your own cloud account. |
| 🧾 **Inspectable workspace** | A shared web workspace with versioned runs, side-by-side comparison, a reasoning trace for every score, threaded per-criterion discussion, and one-click Markdown decision memos. |
| 🎚️ **What-if analysis** | Move criterion weights and watch the shortlist re-rank instantly from the same evidence; save any scenario as a new version. |
| 🧠 **Knowledge that compounds** | Every run feeds a persistent knowledge base; later questions reuse what earlier ones established, with original citations. |
| 📊 **Measured, not asserted** | `parallax eval` scores configurations against benchmarks with known answers (P@k, AP, nDCG, calibration). |
| 🤖 **Agent-ready** | A Model Context Protocol server lets Claude and other agents query rankings, evidence and what-ifs. |
| 👥 **Team-ready** | Token auth with viewer / editor / admin roles. |
| 🧪 **Honest baselines** | A deterministic offline mode runs the full pipeline with no keys, which is useful for CI and air-gapped evaluation, and as a baseline to measure what the model adds. |

## Quickstart

```bash
pip install "parallax-reasoning[anthropic,mcp] @ git+https://github.com/sonishsivarajkumar/parallax"
parallax demo          # seeds an illustrative workspace and opens http://127.0.0.1:8765
```

The demo is **offline and synthetic**: it runs the real engine over a generated corpus so you can explore the workspace without keys or network.

Run a real question against public evidence (Europe PMC, ClinicalTrials.gov, Open Targets, gnomAD, GTEx, openFDA, ...):

```bash
parallax init indication_selection -o question.yaml   # edit it
export ANTHROPIC_API_KEY=...                         # or: ant auth login
parallax run question.yaml --llm claude --report memo.md
parallax serve                                        # browse the results
```

Without `--llm` the heuristic **offline** provider is used, so the pipeline still runs end to end; reasoning quality comes from a real model.

### A question file

```yaml
playbook: indication_selection
focus: TREM2
title: Where could a TREM2 agonist antibody have the strongest therapeutic potential?
prompt: >
  Beyond Alzheimer disease, which indications offer the strongest, most differentiated
  opportunity given disease biology, human genetics, competition and feasibility?
constraints: [Antibody modality, Must have a microglial engagement biomarker]
prior_hypotheses: [Alzheimer disease]
generators:                       # enumerate candidates from structured data...
  - {kind: opentargets.diseases_for_target, query: TREM2, limit: 40}
internal_data:                    # ...and bring your own evidence (stays local)
  - {name: our_rnaseq, path: data/deg.csv, description: Disease vs control DE}
criteria_overrides:
  landscape: {weight: 0.5}
run:
  depth_budget: 40
  shortlist_size: 6
  sources: [europepmc, clinicaltrials, opentargets, gnomad]
```

See [`examples/`](examples) for complete questions.

## How it works

```mermaid
flowchart LR
  subgraph Team
    Q[Frame the question<br/>criteria · constraints<br/>prior hypotheses · internal data]
  end
  subgraph Parallax
    E[Expand<br/>seeds · generators · LLM proposals] --> B[Breadth pass<br/>every candidate × criterion]
    B --> S[Score<br/>estimate + range<br/>cited evidence]
    S --> D{Depth budget<br/>UCB allocation<br/>prune dominated}
    D -->|most decision-relevant<br/>uncertainty| B2[Targeted search] --> S
    D --> C[Red-team leaders<br/>hunt disconfirming evidence] --> R[Rank under uncertainty<br/>Monte-Carlo · P shortlist]
  end
  subgraph Workspace
    W[Ranked findings · compare · trace<br/>versions · notes · memo]
  end
  Q --> E
  R --> W
  W -. next question / new version .-> Q
```

1. **Frame.** The team sets the question, the criteria and their weights (from a playbook or custom), constraints, prior hypotheses and any internal data.
2. **Investigate.** For each candidate the model plans targeted queries per criterion; connectors retrieve documents; the model extracts *cited* claims with stance and strength. Engine-side guards drop any claim that points at a document it was not shown, as well as unknown criteria and unknown evidence ids.
3. **Weigh.** Scores carry an estimate, a range and the evidence behind them. Depth goes where optimistic utility is highest; the leaders are challenged by a sceptical reviewer pass.
4. **Prioritise.** Ranking happens in code, not in the model: Monte-Carlo over every score range yields P(shortlist), a 90% rank interval, a **pursue / validate / set aside** call, and the criterion whose uncertainty matters most (what to test next).

Details: [docs/architecture.md](docs/architecture.md).

## The workspace

`parallax serve` opens a zero-build web app shipped inside the package:

- **Ranking**: every candidate × criterion with labelled levels, estimates and range bars, overall score range, P(shortlist), for/against tallies, decision.
- **Candidate drawer**: per-criterion scales, rationale, supporting and conflicting evidence with links, risks, suggested experiments, the full reasoning trace, and team notes.
- **Compare**: radar plot of selected candidates, with the pessimistic bound dashed.
- **What-if**: weight sliders re-rank the candidates live; save a scenario as a new version.
- **Versions**: re-run a question and see who moved and why.
- **Knowledge**: everything the workspace has learned, per entity, across all questions.
- **Discussion**: threaded comments on any candidate or individual score.
- **Export memo**: a Markdown decision memo with citations.

Multi-user: `parallax users add alice --role editor` and `parallax serve --auth` (see [deployment](docs/deployment.md)).

## Does the search strategy matter? (evaluation)

`parallax eval --synthetic` runs a hidden-ground-truth benchmark offline, and it runs in CI:

| Variant | P@4 | AP | Brier ↓ | Evidence |
|---|---|---|---|---|
| breadth only | 0.667 | 0.741 | 0.115 | 357 |
| + depth budget 32, round-robin | 0.833 | 0.901 | 0.079 | 545 |
| **+ depth budget 32, UCB (default)** | **0.875** | **0.910** | **0.073** | 514 |

Depth helps, and uncertainty-directed allocation beats even spreading while gathering less evidence. Bring your own retrospective benchmarks: [docs/evaluation.md](docs/evaluation.md).

## Agents (MCP)

```bash
parallax mcp --db parallax.db --read-only     # or: claude mcp add parallax -- parallax mcp --db parallax.db
```

Tools include `get_ranking`, `get_candidate`, `search_knowledge`, `what_if`, `add_note` and `run_question`. See [docs/mcp.md](docs/mcp.md).

## Use cases

| Playbook | The question it answers |
|---|---|
| `indication_selection` | Where does this asset or platform have the strongest therapeutic potential? |
| `target_prioritization` | Which targets or mechanisms are most worth pursuing? |
| `safety_liability` | Which predicted liabilities warrant experimental validation? |
| `clinical_strategy` | Which patient subgroups and biomarkers should anchor this trial? |
| `due_diligence` | Does the scientific case for this asset hold up under scrutiny? |
| `portfolio_strategy` | Which opportunities deserve additional investment? |

## LLM providers

| Spec | Where it runs |
|---|---|
| `offline` (default) | Deterministic heuristics, no network for reasoning. |
| `claude[:model]` | Anthropic API (default model `claude-opus-5-5`, structured outputs, server-side refusal fallback). |
| `bedrock[:model]` | Claude on Amazon Bedrock in your AWS account (`PARALLAX_REGION`). |
| `vertex[:model]` | Claude on Google Vertex AI in your GCP project (`PARALLAX_REGION`, `PARALLAX_GCP_PROJECT`). |

Any other backend can be added by implementing one method; see [`parallax/llm/base.py`](src/parallax/llm/base.py).

## Python API

```python
from parallax import Engine, Run, RunConfig, load_question
from parallax.llm import get_llm
from parallax.sources import build_sources

question, run_cfg = load_question("examples/trem2_indications.yaml")
config = RunConfig(**run_cfg)
run = Engine(get_llm("claude"), build_sources(config.sources)).run(
    Run(project_id="local", question=question, config=config)
)
for r in run.ranking[:5]:
    print(r.rank, run.candidate(r.candidate_id).name, f"{r.p_top_k:.0%}", r.decision)
```

## Roadmap

Done in v0.2:

- [x] More connectors: ChEMBL, UniProt, GTEx, openFDA labels + FAERS, Open Targets target dossier (incl. DepMap essentiality, safety, tractability)
- [x] Evaluation harness, retrospective-benchmark format and a synthetic hidden-truth benchmark
- [x] Persistent cross-question knowledge base, reusable as an evidence source
- [x] Token auth with viewer / editor / admin roles; threaded comments per score
- [x] Interactive what-if re-weighting, savable as versions
- [x] Model Context Protocol server

Next:

- [ ] Curated public retrospective benchmark (with leakage-controlled, dated evidence snapshots)
- [ ] Knowledge *graph* relations (target-disease-drug edges) on top of the evidence store
- [ ] OIDC single sign-on; per-project permissions
- [ ] HPA protein expression, patents (keyed APIs), DepMap dependency profiles per lineage
- [ ] Streaming run progress in the UI; launching runs from the UI
- [ ] Multi-model reviewer panel (independent challenge passes)

Contributions are very welcome; see [CONTRIBUTING.md](CONTRIBUTING.md).

## Responsible use

Parallax supports expert judgment; it does not replace it. Outputs can be wrong, incomplete or biased by what is published. Always review the cited evidence before acting. It is not intended for clinical decision-making about individual patients.

## License

[Apache 2.0](LICENSE). Parallax is an independent open-source project and is not affiliated with any company or product.
