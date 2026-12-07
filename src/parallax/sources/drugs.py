"""Drug-centric connectors: openFDA labels + adverse events (FAERS), and ChEMBL mechanisms.

Both resolve drug names appearing in the query (case-insensitive word or phrase match
against the API), so they work for repositioning, safety triage and due diligence.
"""

from __future__ import annotations

import os
import re
from typing import Any

from parallax.models import Document
from parallax.sources.base import HttpSource

_WORD = re.compile(r"[A-Za-z][A-Za-z0-9\-]{3,}")
_COMMON = {
    "with",
    "from",
    "trial",
    "phase",
    "toxicity",
    "adverse",
    "events",
    "safety",
    "efficacy",
    "disease",
    "mechanism",
    "inhibitor",
    "agonist",
    "antagonist",
    "treatment",
    "patients",
    "terminated",
    "approved",
    "study",
    "clinical",
    "cancer",
    "syndrome",
    "deficiency",
}


def drug_terms(query: str, limit: int = 3) -> list[str]:
    words = [w for w in _WORD.findall(query) if w.lower() not in _COMMON]
    return list(dict.fromkeys(w.lower() for w in words))[:limit]


class OpenFDA(HttpSource):
    name = "openfda"
    description = "FDA drug labels (boxed warnings, indications) and FAERS adverse-event counts."
    base_url = "https://api.fda.gov/drug"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.api_key = os.environ.get("OPENFDA_API_KEY")

    def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any] | None:
        if self.api_key:
            params["api_key"] = self.api_key
        try:
            return self.request_json(f"{self.base_url}/{path}", params=params)
        except RuntimeError:
            return None  # openFDA answers 404 when nothing matches

    def search(self, query: str, limit: int = 5) -> list[Document]:
        docs: list[Document] = []
        for term in drug_terms(query):
            q = f'openfda.generic_name:"{term}" openfda.brand_name:"{term}"'
            label = self._get("label.json", {"search": q, "limit": 1})
            if not label or not label.get("results"):
                continue
            docs.append(self._label_doc(term, label["results"][0]))
            events = self._get(
                "event.json",
                {
                    "search": f'patient.drug.openfda.generic_name:"{term}"',
                    "count": "patient.reaction.reactionmeddrapt.exact",
                    "limit": 15,
                },
            )
            if events and events.get("results"):
                docs.append(self._faers_doc(term, events["results"]))
            if len(docs) >= limit:
                break
        return docs[:limit]

    @staticmethod
    def _first(r: dict[str, Any], key: str, n: int = 700) -> str:
        v = r.get(key) or [""]
        return re.sub(r"\s+", " ", v[0])[:n]

    def _label_doc(self, term: str, r: dict[str, Any]) -> Document:
        of = r.get("openfda", {})
        name = (of.get("brand_name") or of.get("generic_name") or [term])[0]
        boxed = self._first(r, "boxed_warning", 600)
        text = " ".join(
            x
            for x in [
                f"Boxed warning: {boxed}" if boxed else "No boxed warning.",
                f"Indications: {self._first(r, 'indications_and_usage')}",
                f"Warnings: {self._first(r, 'warnings_and_cautions') or self._first(r, 'warnings')}",
            ]
            if x
        )
        set_id = r.get("set_id", "")
        return Document(
            source=self.name,
            identifier=f"label:{set_id}",
            title=f"FDA label: {name}",
            text=text,
            url=f"https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid={set_id}"
            if set_id
            else "",
            metadata={"boxed_warning": bool(boxed)},
        )

    def _faers_doc(self, term: str, rows: list[dict[str, Any]]) -> Document:
        top = ", ".join(f"{r['term'].lower()} ({r['count']})" for r in rows[:15])
        return Document(
            source=self.name,
            identifier=f"faers:{term}",
            title=f"FAERS adverse events: {term}",
            text=(
                f"Most frequently reported adverse event terms for {term} in FAERS: {top}. "
                "Spontaneous reports; counts are not incidence and do not establish causality."
            ),
            url=f"https://open.fda.gov/apis/drug/event/?drug={term}",
        )


class ChEMBL(HttpSource):
    name = "chembl"
    description = "Drug mechanisms of action, targets and max clinical phase (ChEMBL)."
    base_url = "https://www.ebi.ac.uk/chembl/api/data"
    min_interval = 0.5

    def search(self, query: str, limit: int = 5) -> list[Document]:
        docs = []
        for term in drug_terms(query):
            try:
                mols = self.request_json(
                    f"{self.base_url}/molecule.json",
                    params={"pref_name__iexact": term, "format": "json", "limit": 1},
                ).get("molecules", [])
            except RuntimeError:
                continue
            if not mols:
                continue
            m = mols[0]
            cid = m["molecule_chembl_id"]
            try:
                mechs = self.request_json(
                    f"{self.base_url}/mechanism.json",
                    params={"molecule_chembl_id": cid, "format": "json", "limit": 10},
                ).get("mechanisms", [])
            except RuntimeError:
                mechs = []
            moa = (
                "; ".join(
                    f"{x.get('mechanism_of_action')} ({(x.get('action_type') or '').lower()}, target {x.get('target_chembl_id')})"
                    for x in mechs
                )
                or "no curated mechanism"
            )
            atc = ", ".join(m.get("atc_classifications") or [])
            docs.append(
                Document(
                    source=self.name,
                    identifier=cid,
                    title=f"ChEMBL: {m.get('pref_name') or cid}",
                    text=(
                        f"{m.get('pref_name')}: {m.get('molecule_type', '')}, max phase {m.get('max_phase')}. "
                        f"Mechanism: {moa}." + (f" ATC: {atc}." if atc else "")
                    ),
                    url=f"https://www.ebi.ac.uk/chembl/compound_report_card/{cid}/",
                )
            )
            if len(docs) >= limit:
                break
        return docs
