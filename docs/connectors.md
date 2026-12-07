# Evidence connectors

| Name | Source | Good for | Auth |
|---|---|---|---|
| `europepmc` | Europe PMC REST | Literature + preprints (default literature source) | none |
| `pubmed` | NCBI E-utilities | PubMed abstracts | optional `NCBI_API_KEY` (10 req/s) |
| `clinicaltrials` | ClinicalTrials.gov API v2 | Competition, precedent, *why trials stopped* | none |
| `opentargets` | Open Targets Platform GraphQL | Target–disease associations, entity descriptions; **candidate generators** | none |
| `gnomad` | gnomAD GraphQL | LoF / missense constraint (pLI, LOEUF) for genes in the query | none |
| `targetprofile` | Open Targets target dossier | UniProt function, tractability, safety liabilities, DepMap essentiality, mouse phenotypes, clinical-stage drugs (one citable document per section) | none |
| `gtex` | GTEx API v2 | Normal-tissue expression (median TPM), tissue specificity | none |
| `openfda` | openFDA | FDA labels (boxed warnings, indications) and FAERS adverse-event counts | optional `OPENFDA_API_KEY` |
| `chembl` | ChEMBL REST | Drug mechanism of action, targets, max phase, ATC | none |
| `uniprot` | UniProtKB REST | Reviewed protein function, disease and tissue annotations | none |
| `internal` | Local CSV/TSV/Markdown/text | Your own data, BM25-searched locally | n/a |
| `knowledge` | This workspace | Evidence established by earlier runs, with original citations (synthetic demo data excluded) | n/a |

Gene-centric connectors (`targetprofile`, `gtex`, `gnomad`, `uniprot`) act on gene symbols in the query; drug-centric ones (`openfda`, `chembl`) on drug names.

> Availability note: ChEMBL's REST API has intermittent 5xx errors. The connector degrades gracefully (no documents, a trace note) and `targetprofile` covers drug mechanisms through Open Targets. Patent and DepMap-specific connectors are not included: there is no keyless public API for patents, and DepMap essentiality is surfaced through `targetprofile`.

All HTTP connectors share an on-disk cache (`$PARALLAX_CACHE`, default `~/.cache/parallax`), retry transient errors with backoff and throttle politely per source.

## Candidate generators

```yaml
generators:
  - {kind: opentargets.diseases_for_target, query: TREM2, limit: 40}   # indication selection
  - {kind: opentargets.targets_for_disease, query: "Alzheimer disease", limit: 40}  # target prioritisation
  - {kind: opentargets.drugs_for_target, query: PCSK9, limit: 30}                # repositioning / competitive set
```

Umbrella ontology terms (therapeutic areas, or terms with many children) are filtered out.

## Writing a connector

```python
from parallax.models import Document
from parallax.sources import HttpSource, register

class ChEMBL(HttpSource):
    name = "chembl"
    description = "Bioactivity and drug mechanisms (ChEMBL)."

    def search(self, query: str, limit: int = 5) -> list[Document]:
        data = self.request_json(
            "https://www.ebi.ac.uk/chembl/api/data/molecule/search.json",
            params={"q": query, "limit": limit},
        )
        return [
            Document(
                source=self.name,
                identifier=m["molecule_chembl_id"],
                title=m.get("pref_name") or m["molecule_chembl_id"],
                text=f"Max phase {m.get('max_phase')}. Type {m.get('molecule_type')}.",
                url=f"https://www.ebi.ac.uk/chembl/compound_report_card/{m['molecule_chembl_id']}/",
            )
            for m in data.get("molecules", [])
        ]

register("chembl", ChEMBL)
```

Guidelines:

- Put the decisive facts in `text`; the extractor only sees `title` and `text`.
- Use stable identifiers (PMID, NCT, ENSG, CHEMBL) and canonical URLs so citations are checkable.
- Test with `respx`-mocked HTTP; CI never calls live APIs.
