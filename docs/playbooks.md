# Playbooks

A playbook is a reusable decision framework: criteria, weights, level labels, direction and search hints. List them with `parallax playbooks`.

| Playbook | Criteria |
|---|---|
| `indication_selection` | unmet need · disease biology & genetic validation · competitive whitespace · delivery & clinical feasibility · differentiated advantage |
| `target_prioritization` | human genetic support · mechanistic plausibility · tractability · on-target safety liability (↓) · novelty |
| `safety_liability` | mechanistic plausibility of harm · clinical severity · human relevance · class precedent |
| `clinical_strategy` | biological rationale · measurability · addressable prevalence · clinical & regulatory precedent |
| `due_diligence` | quality of core evidence · translational risk (↓) · differentiation · safety signal (↓) |
| `portfolio_strategy` | probability of technical success · unmet need · commercial value · time & cost to PoC (↓) · strategic fit |

(↓ = `higher_is_worse`: a high score is a bigger problem, and ranking inverts it.)

## Customising

```yaml
playbook: indication_selection
criteria_overrides:
  landscape: {weight: 0.5, description: "We are happy to be second-in-class"}
drop_criteria: [differentiation]
```

Or skip playbooks and define criteria inline:

```yaml
playbook: custom
criteria:
  - id: payer
    name: Payer acceptance
    weight: 1.0
    levels: [Unlikely, Uncertain, Likely, Strong]
    search_hints: [health technology assessment, reimbursement]
```

`search_hints` steer query planning (and the offline provider), and help tag evidence to criteria.

## Contributing a playbook

Add `src/parallax/playbooks/<name>.yaml` with `name`, `title`, `summary`, `audience` and `criteria`. The test suite loads every playbook automatically.
