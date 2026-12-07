# Architecture

```
src/parallax/
├── models.py            # pydantic domain model: Question, Candidate, Evidence, CriterionScore, TraceStep, Run
├── engine/
│   ├── orchestrator.py  # Engine: frame → expand → breadth → depth (UCB) → challenge → rank
│   ├── scoring.py       # evidence aggregation, utilities, Monte-Carlo ranking under uncertainty
│   ├── whatif.py        # re-rank under new weights (no new searches); save as a version
│   ├── prompts.py       # every prompt in one reviewable place
│   └── schemas.py       # structured-output schemas the LLM fills
├── llm/                 # provider-agnostic interface; Claude (API/Bedrock/Vertex) + offline heuristics
├── sources/             # evidence connectors with disk cache + polite rate limiting
├── playbooks/           # YAML decision frameworks
├── store.py             # SQLite workspace: projects, versioned runs, threaded notes, users, knowledge base
├── evaluation.py        # benchmark harness + metrics + synthetic hidden-truth benchmark
├── mcp_server.py        # Model Context Protocol server for AI agents
├── report.py            # Markdown memo + version comparison
├── server/              # FastAPI REST API + zero-build static UI
├── demo.py              # synthetic illustrative workspace
└── cli.py               # `parallax ...`
```

## Design principles

1. **Models propose, code decides.** The LLM plans searches, extracts cited claims and proposes scores with rationales. Aggregation, pruning, allocation and ranking are deterministic code, so results are reproducible and auditable.
2. **Every number is traceable.** A score references evidence ids; evidence references the trace step (query + source) that produced it; steps form a tree rooted at the framed question.
3. **Uncertainty is first-class.** Scores are ranges. Ranking samples from them, so a candidate that *might* be best is flagged `validate` rather than silently ranked 7th.
4. **Distrust the model at the boundary.** Claims pointing at documents the model was not shown, unknown criterion ids, unknown evidence ids and out-of-range numbers are dropped or clamped. A failed scoring call falls back to the transparent evidence-balance score.
5. **Data locality.** Internal datasets are read and searched locally. With the offline provider, or Claude on Bedrock or Vertex in your own account, no data leaves your boundary except the public queries sent to public APIs.

## The search loop

```
for candidate in candidates:                    # breadth (parallel)
    investigate(candidate, all criteria)
    score(candidate)

repeat depth_budget times:                      # depth
    prune candidates whose best case < shortlist's worst case
    pick c = argmax  utility(c) + λ·uncertainty(c) / (1 + 0.5·extra_depth(c))
    investigate(c, its 2 widest, highest-weight criteria)
    if nothing new was found: mark c exhausted
    score(c)

for leader in top-k:                            # challenge
    counter-arguments → disconfirming searches → re-score

rank: Monte-Carlo over triangular(low, estimate, high) per score
      → P(top-k), 90% rank interval, decision, value-of-information criterion
```

`investigate` = LLM plans queries → connector search → de-duplicate per candidate → LLM extracts cited claims.

## Scoring maths

- **Evidence aggregation** (`evidence_score`): favourability = 5 + 4.5 · Σ(sign·strength) / (Σ strength + 2). The +2 acts as a neutral prior, so thin evidence stays modest. Range half-width = 4 / √(1 + mass) + 1.5 · disagreement + 0.3. Criteria marked `higher_is_worse` are inverted.
- **Utility**: weighted mean of direction-corrected criterion scores.
- **Decision thresholds**: P(shortlist) ≥ 0.6 → *pursue*; ≥ 0.15 → *validate*; otherwise *set aside*.

## Knowledge base

Every completed run is indexed into `kb_evidence` (entity → cited claim, stance, strength, source), de-duplicated on (entity, source, identifier, claim). Adding `knowledge` to a run's sources feeds that accumulated evidence back to the extractor, with original citations, so knowledge compounds across questions. Synthetic demo evidence is never reused.

## What-if

`engine/whatif.py` re-runs only the deterministic ranking step with new criterion weights. Evidence and score ranges stay fixed, so a what-if is instant and reproducible, and can be saved as a new version whose trace records the weight change.

## Extending

- **Connector**: subclass `HttpSource`, implement `search(query, limit) -> list[Document]`, then `register("name", Factory)`. See [connectors.md](connectors.md).
- **LLM**: implement `generate(task, system, prompt, schema, context) -> schema`.
- **Playbook**: add a YAML file under `src/parallax/playbooks/`. See [playbooks.md](playbooks.md).
