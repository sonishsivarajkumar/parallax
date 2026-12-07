"""Human-genetics connectors: Open Targets Platform and gnomAD constraint.

Open Targets doubles as a *candidate generator*: given a target it can enumerate
associated diseases (indication selection), and given a disease it can enumerate
associated targets (target prioritisation). gnomAD loss-of-function constraint is a
cheap, strong prior for on-target safety liabilities and genetic validation.
"""

from __future__ import annotations

import re
from typing import Any

from parallax.models import Document
from parallax.sources.base import HttpSource

_GENE_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,9}(?:-[A-Z0-9]+)?)\b")


class OpenTargets(HttpSource):
    name = "opentargets"
    description = "Target-disease associations, genetics and tractability (Open Targets Platform)."
    base_url = "https://api.platform.opentargets.org/api/v4/graphql"
    max_children = 12  # diseases with more ontology children are treated as umbrella terms

    def _gql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        out = self.request_json(self.base_url, json_body={"query": query, "variables": variables})
        if out.get("errors"):
            raise RuntimeError(f"opentargets: {out['errors'][0].get('message')}")
        return out.get("data") or {}

    def lookup(self, text: str, entity: str) -> dict[str, Any] | None:
        data = self._gql(
            "query($q:String!,$e:[String!]!){search(queryString:$q,entityNames:$e,page:{index:0,size:1})"
            "{hits{id entity name description}}}",
            {"q": text, "e": [entity]},
        )
        hits = data.get("search", {}).get("hits", [])
        return hits[0] if hits else None

    def search(self, query: str, limit: int = 5) -> list[Document]:
        data = self._gql(
            'query($q:String!,$n:Int!){search(queryString:$q,entityNames:["target","disease","drug"],'
            "page:{index:0,size:$n}){hits{id entity name description}}}",
            {"q": query, "n": limit},
        )
        docs = []
        for h in data.get("search", {}).get("hits", [])[:limit]:
            path = {"target": "target", "disease": "disease", "drug": "drug"}.get(
                h["entity"], "search"
            )
            docs.append(
                Document(
                    source=self.name,
                    identifier=h["id"],
                    title=f"{h['entity'].title()}: {h['name']}",
                    text=h.get("description") or "",
                    url=f"https://platform.opentargets.org/{path}/{h['id']}",
                    metadata={"entity": h["entity"]},
                )
            )
        return docs

    # -- candidate generators -----------------------------------------------------------
    def diseases_for_target(self, symbol: str, limit: int = 50) -> list[dict[str, Any]]:
        hit = self.lookup(symbol, "target")
        if not hit:
            return []
        # over-fetch, then drop umbrella terms ("hereditary disease") that are not actionable
        data = self._gql(
            "query($id:String!,$n:Int!){target(ensemblId:$id){associatedDiseases(page:{index:0,size:$n})"
            "{rows{score disease{id name description isTherapeuticArea children{id}}}}}}",
            {"id": hit["id"], "n": min(limit * 3, 500)},
        )
        rows = (data.get("target") or {}).get("associatedDiseases", {}).get("rows", [])
        rows = [
            r
            for r in rows
            if not r["disease"].get("isTherapeuticArea")
            and len(r["disease"].get("children") or []) <= self.max_children
        ][:limit]
        return [
            {
                "name": r["disease"]["name"],
                "description": (r["disease"].get("description") or "")[:400],
                "id": r["disease"]["id"],
                "score": r["score"],
            }
            for r in rows
        ]

    def targets_for_disease(self, disease: str, limit: int = 50) -> list[dict[str, Any]]:
        hit = self.lookup(disease, "disease")
        if not hit:
            return []
        data = self._gql(
            "query($id:String!,$n:Int!){disease(efoId:$id){associatedTargets(page:{index:0,size:$n})"
            "{rows{score target{id approvedSymbol approvedName}}}}}",
            {"id": hit["id"], "n": limit},
        )
        rows = (data.get("disease") or {}).get("associatedTargets", {}).get("rows", [])
        return [
            {
                "name": r["target"]["approvedSymbol"],
                "description": r["target"]["approvedName"],
                "id": r["target"]["id"],
                "score": r["score"],
            }
            for r in rows
        ]


class GnomADConstraint(HttpSource):
    """gnomAD gene constraint (pLI, LOEUF, missense Z) for any gene symbols in the query."""

    name = "gnomad"
    description = "Loss-of-function and missense constraint from gnomAD."
    base_url = "https://gnomad.broadinstitute.org/api"
    min_interval = 1.0

    QUERY = (
        "query($s:String!){gene(gene_symbol:$s,reference_genome:GRCh38){symbol gene_id "
        "gnomad_constraint{pLI oe_lof oe_lof_upper oe_mis mis_z}}}"
    )

    def search(self, query: str, limit: int = 5) -> list[Document]:
        docs: list[Document] = []
        for symbol in dict.fromkeys(_GENE_RE.findall(query)):
            if len(docs) >= limit:
                break
            try:
                data = self.request_json(
                    self.base_url, json_body={"query": self.QUERY, "variables": {"s": symbol}}
                )
            except RuntimeError:
                continue
            gene = (data.get("data") or {}).get("gene")
            if not gene or not gene.get("gnomad_constraint"):
                continue
            docs.append(self._doc(gene))
        return docs

    def _doc(self, gene: dict[str, Any]) -> Document:
        c = gene["gnomad_constraint"]
        loeuf = c.get("oe_lof_upper")
        pli = c.get("pLI")
        if loeuf is not None and loeuf < 0.35:
            verdict = (
                "Highly loss-of-function intolerant: strong selection against heterozygous LoF, "
                "a safety concern for inhibition but strong genetic validation of dosage sensitivity."
            )
        elif loeuf is not None and loeuf > 1.0:
            verdict = (
                "Loss-of-function tolerant in humans: LoF carriers appear healthy, which is "
                "favorable evidence that inhibition is well tolerated."
            )
        else:
            verdict = "Intermediate constraint against loss-of-function."
        text = (
            f"gnomAD constraint for {gene['symbol']}: pLI={pli:.3g}, LOEUF={loeuf:.3g}, "
            f"missense o/e={c.get('oe_mis', float('nan')):.3g}, missense Z={c.get('mis_z', float('nan')):.3g}. "
            f"{verdict}"
            if pli is not None and loeuf is not None
            else f"gnomAD constraint for {gene['symbol']} is incomplete."
        )
        return Document(
            source=self.name,
            identifier=gene["gene_id"],
            title=f"gnomAD constraint: {gene['symbol']}",
            text=text,
            url=f"https://gnomad.broadinstitute.org/gene/{gene['gene_id']}?dataset=gnomad_r4",
            metadata=c,
        )
