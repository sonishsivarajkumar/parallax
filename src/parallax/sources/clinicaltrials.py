"""ClinicalTrials.gov API v2 - competitive landscape, precedent, and failure signals."""

from __future__ import annotations

from typing import Any

from parallax.models import Document
from parallax.sources.base import HttpSource


class ClinicalTrials(HttpSource):
    name = "clinicaltrials"
    description = "Registered clinical studies, phases, status and why they stopped."
    base_url = "https://clinicaltrials.gov/api/v2/studies"

    def search(self, query: str, limit: int = 5) -> list[Document]:
        data = self.request_json(
            self.base_url,
            params={"query.term": query, "pageSize": limit, "format": "json"},
        )
        return [self._doc(s) for s in data.get("studies", [])[:limit]]

    def _doc(self, study: dict[str, Any]) -> Document:
        p = study.get("protocolSection", {})
        ident = p.get("identificationModule", {})
        status = p.get("statusModule", {})
        design = p.get("designModule", {})
        desc = p.get("descriptionModule", {})
        conds = p.get("conditionsModule", {}).get("conditions", [])
        interventions = [
            i.get("name", "") for i in p.get("armsInterventionsModule", {}).get("interventions", [])
        ]
        nct = ident.get("nctId", "")
        overall = status.get("overallStatus", "")
        why = status.get("whyStopped", "")
        phases = ", ".join(design.get("phases", []) or [])
        start = (status.get("startDateStruct") or {}).get("date", "")
        parts = [
            f"Status: {overall.replace('_', ' ').lower()}." if overall else "",
            f"Why stopped: {why}." if why else "",
            f"Phase: {phases}." if phases else "",
            f"Conditions: {', '.join(conds)}." if conds else "",
            f"Interventions: {', '.join(interventions)}." if interventions else "",
            desc.get("briefSummary", ""),
        ]
        return Document(
            source=self.name,
            identifier=nct,
            title=ident.get("briefTitle", nct),
            text=" ".join(x for x in parts if x),
            url=f"https://clinicaltrials.gov/study/{nct}",
            year=int(start[:4]) if start[:4].isdigit() else None,
            metadata={"status": overall, "phases": phases, "conditions": conds},
        )
