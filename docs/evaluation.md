# Evaluation

A reasoning engine for high-stakes decisions has to earn trust with numbers. `parallax eval` scores configurations against benchmarks whose answers are known.

```bash
parallax eval --synthetic                                   # built-in, offline, deterministic
parallax eval my_benchmark.yaml --out results.json          # your retrospective benchmark
```

## Metrics

| Metric | Meaning |
|---|---|
| **P@k / R@k** | Share of the shortlist that is correct, and share of correct answers that made the shortlist |
| **AP** | Average precision over the whole ranking |
| **nDCG@k** | Rank-discounted gain in the shortlist |
| **MRR** | Reciprocal rank of the first correct answer |
| **Brier** | Calibration of P(shortlist) against the truth (lower is better) |
| **evidence** | Evidence items gathered (a cost proxy) |

## The synthetic benchmark

Candidates have a *hidden* ground-truth quality, and a synthetic corpus returns noisy for/against records whose balance depends on it. It tests the search allocation and the ranking logic, not biology. It is the regression test for the engine itself and runs in CI.

Results for v0.2 (6 cases, 16 candidates, k = 4, offline provider):

| Variant | P@4 | AP | nDCG@4 | MRR | Brier ↓ | Evidence |
|---|---|---|---|---|---|---|
| depth 0 (breadth only) | 0.667 | 0.741 | 0.691 | 0.917 | 0.115 | 357 |
| depth 8 | 0.708 | 0.799 | 0.732 | 0.917 | 0.096 | 416 |
| **depth 32 (UCB)** | **0.875** | **0.910** | **0.890** | **1.000** | **0.073** | 514 |
| depth 32 (round-robin) | 0.833 | 0.901 | 0.862 | 1.000 | 0.079 | 545 |

What this shows:

- A depth budget on top of the breadth pass improves both accuracy and calibration.
- At the **same** budget, uncertainty-directed (UCB) allocation beats spreading the budget evenly, while gathering **less** evidence. The effect is real but modest on this benchmark.

## Retrospective benchmarks

Start from [`examples/benchmarks/retrospective_template.yaml`](../examples/benchmarks/retrospective_template.yaml). Each case pairs a historical question with the candidates that later proved right (reached Phase 3 or approval, or were validated in your lab). Compare variants (LLM, depth budget, sources) on identical cases.

> **Avoid leakage.** Public sources contain the outcomes you are testing for. For honest numbers, restrict evidence to what was knowable at the time: mirror dated snapshots, or supply them as `internal_data`.

From Python:

```python
from parallax.evaluation import load_benchmark, run_benchmark
bench, base = load_benchmark("my_benchmark.yaml")
results = run_benchmark(bench, base_dir=base)
```

`run_benchmark` also accepts a `source_factory` for custom or frozen corpora.
