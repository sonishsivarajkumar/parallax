"""Target-centric connectors: Open Targets target profile, UniProt, GTEx expression.

``targetprofile`` turns one gene symbol into several focused documents (function,
tractability, safety liabilities, essentiality incl. DepMap, mouse phenotypes, clinical
candidates) so each can be extracted as separate, citable evidence.
"""

from __future__ import annotations

import re
from typing import Any

from parallax.models import Document
from parallax.sources.base import HttpSource
from parallax.sources.genetics import OpenTargets

_GENE_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,9}(?:-[A-Z0-9]+)?)\b")
_STOP = {
    "AND",
    "OR",
    "NOT",
    "THE",
    "FOR",
    "WITH",
    "DNA",
    "RNA",
    "LOF",
    "GWAS",
    "CNS",
    "IV",
    "SM",
    "AB",
}


def gene_symbols(text: str, limit: int = 3) -> list[str]:
    return [g for g in dict.fromkeys(_GENE_RE.findall(text)) if g not in _STOP][:limit]


class TargetProfile(OpenTargets):
    name = "targetprofile"
    description = (
        "Per-target dossier from Open Targets: UniProt function, tractability, safety "
        "liabilities, essentiality (DepMap), mouse phenotypes and clinical-stage drugs."
    )

    QUERY = """query($id:String!){target(ensemblId:$id){
      id approvedSymbol approvedName functionDescriptions isEssential
      tractability{label value modality}
      safetyLiabilities{event datasource}
      mousePhenotypes{modelPhenotypeLabel}
      drugAndClinicalCandidates{count rows{maxClinicalStage
        drug{id name mechanismsOfAction{rows{mechanismOfAction actionType}}}
        diseases{disease{name}}}}}}"""

    def profile(self, symbol: str) -> dict[str, Any] | None:
        hit = self.lookup(symbol, "target")
        if not hit:
            return None
        return self._gql(self.QUERY, {"id": hit["id"]}).get("target")

    def search(self, query: str, limit: int = 5) -> list[Document]:
        docs: list[Document] = []
        for sym in gene_symbols(query):
            try:
                t = self.profile(sym)
            except RuntimeError:
                continue
            if t:
                docs.extend(self._docs(t))
            if len(docs) >= limit:
                break
        return docs[: max(limit, 6)]

    def _docs(self, t: dict[str, Any]) -> list[Document]:
        sym, tid = t["approvedSymbol"], t["id"]
        url = f"https://platform.opentargets.org/target/{tid}"
        out: list[Document] = []

        def add(section: str, text: str) -> None:
            if text:
                out.append(
                    Document(
                        source=self.name,
                        identifier=f"{tid}#{section}",
                        title=f"{sym}: {section}",
                        text=text,
                        url=url,
                    )
                )

        funcs = t.get("functionDescriptions") or []
        if funcs:
            add("function", re.sub(r"\s*\{ECO:[^}]*\}", "", funcs[0])[:1500])

        tract = [x for x in t.get("tractability") or [] if x.get("value")]
        if tract:
            by_mod: dict[str, list[str]] = {}
            for x in tract:
                by_mod.setdefault(x["modality"], []).append(x["label"])
            names = {
                "SM": "small molecule",
                "AB": "antibody",
                "PR": "PROTAC",
                "OC": "other modalities",
            }
            add(
                "tractability",
                " ".join(f"{names.get(m, m)}: {', '.join(v)}." for m, v in by_mod.items())
                + " Tractable target.",
            )

        liab = t.get("safetyLiabilities") or []
        if liab:
            events = sorted({x["event"] for x in liab if x.get("event")})
            add(
                "safety",
                f"Known safety liabilities ({len(liab)} records): {', '.join(events[:15])}. Adverse safety concern for modulation.",
            )

        if t.get("isEssential") is not None:
            add(
                "essentiality",
                "Core essential gene in DepMap CRISPR screens: toxicity risk for inhibition."
                if t["isEssential"]
                else "Not a core essential gene in DepMap CRISPR screens, favorable for inhibition.",
            )

        mice = [m["modelPhenotypeLabel"] for m in t.get("mousePhenotypes") or []]
        if mice:
            add(
                "mouse phenotypes",
                f"Mouse models ({len(mice)} phenotypes): {', '.join(sorted(set(mice))[:20])}.",
            )

        cands = (t.get("drugAndClinicalCandidates") or {}).get("rows") or []
        if cands:
            parts = []
            for r in cands[:12]:
                d = r.get("drug") or {}
                moa = ((d.get("mechanismsOfAction") or {}).get("rows") or [{}])[0].get(
                    "mechanismOfAction", ""
                )
                dis = sorted(
                    {x["disease"]["name"] for x in r.get("diseases") or [] if x.get("disease")}
                )[:4]
                parts.append(
                    f"{d.get('name')} ({(r.get('maxClinicalStage') or '').replace('_', ' ').lower()}; {moa}; {', '.join(dis)})"
                )
            add(
                "clinical candidates",
                f"{len(cands)} drugs or clinical candidates: " + "; ".join(parts) + ".",
            )
        return out

    def drugs_for_target(self, symbol: str, limit: int = 30) -> list[dict[str, Any]]:
        t = self.profile(symbol)
        rows = ((t or {}).get("drugAndClinicalCandidates") or {}).get("rows") or []
        out = []
        for r in rows[:limit]:
            d = r.get("drug") or {}
            if d.get("name"):
                out.append(
                    {
                        "name": d["name"].title(),
                        "description": f"{(r.get('maxClinicalStage') or '').replace('_', ' ').lower()} drug acting on {symbol}",
                        "id": d.get("id"),
                    }
                )
        return out


class UniProt(HttpSource):
    name = "uniprot"
    description = "Reviewed human protein function and disease annotations (UniProtKB)."
    base_url = "https://rest.uniprot.org/uniprotkb/search"

    def search(self, query: str, limit: int = 5) -> list[Document]:
        docs = []
        for sym in gene_symbols(query):
            data = self.request_json(
                self.base_url,
                params={
                    "query": f"gene_exact:{sym} AND organism_id:9606 AND reviewed:true",
                    "fields": "accession,gene_names,protein_name,cc_function,cc_disease,cc_tissue_specificity",
                    "format": "json",
                    "size": 1,
                },
            )
            for r in data.get("results", [])[:1]:
                docs.append(self._doc(r, sym))
        return docs[:limit]

    def _doc(self, r: dict[str, Any], sym: str) -> Document:
        acc = r.get("primaryAccession", "")
        name = (
            ((r.get("proteinDescription") or {}).get("recommendedName") or {}).get("fullName") or {}
        ).get("value", sym)
        parts = []
        for c in r.get("comments", []):
            kind = c.get("commentType")
            if kind in ("FUNCTION", "TISSUE SPECIFICITY"):
                parts += [f"{kind.title()}: {t.get('value', '')}" for t in c.get("texts", [])]
            elif kind == "DISEASE" and c.get("disease"):
                d = c["disease"]
                parts.append(f"Disease: {d.get('diseaseId', '')} - {d.get('description', '')}")
        return Document(
            source=self.name,
            identifier=f"UniProt:{acc}",
            title=f"{sym} - {name}",
            text=" ".join(parts)[:2000],
            url=f"https://www.uniprot.org/uniprotkb/{acc}/entry",
        )


class GTEx(HttpSource):
    name = "gtex"
    description = "Normal human tissue expression (GTEx median TPM per tissue)."
    base_url = "https://gtexportal.org/api/v2"

    def search(self, query: str, limit: int = 5) -> list[Document]:
        docs = []
        for sym in gene_symbols(query):
            ref = (
                self.request_json(f"{self.base_url}/reference/gene", params={"geneId": sym}).get(
                    "data"
                )
                or []
            )
            if not ref:
                continue
            gencode = ref[0]["gencodeId"]
            rows = (
                self.request_json(
                    f"{self.base_url}/expression/medianGeneExpression",
                    params={"gencodeId": gencode, "datasetId": "gtex_v8"},
                ).get("data")
                or []
            )
            if rows:
                docs.append(self._doc(sym, gencode, rows))
        return docs[:limit]

    def _doc(self, sym: str, gencode: str, rows: list[dict[str, Any]]) -> Document:
        rows = sorted(rows, key=lambda r: -r["median"])
        top = ", ".join(
            f"{r['tissueSiteDetailId'].replace('_', ' ')} {r['median']:.1f}" for r in rows[:6]
        )
        low = ", ".join(r["tissueSiteDetailId"].replace("_", " ") for r in rows if r["median"] < 1)[
            :400
        ]
        breadth = sum(1 for r in rows if r["median"] >= 10)
        spec = "broadly expressed" if breadth > len(rows) / 2 else "tissue-restricted"
        return Document(
            source=self.name,
            identifier=gencode,
            title=f"GTEx expression: {sym}",
            text=(
                f"{sym} is {spec} ({breadth}/{len(rows)} tissues at >=10 TPM). Highest median TPM: {top}."
                + (f" Low or absent (<1 TPM): {low}." if low else "")
            ),
            url=f"https://gtexportal.org/home/gene/{sym}",
            metadata={"tissues": {r["tissueSiteDetailId"]: r["median"] for r in rows}},
        )
