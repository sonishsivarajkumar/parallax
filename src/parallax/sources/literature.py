"""Literature connectors: Europe PMC (default) and PubMed (NCBI E-utilities)."""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from typing import Any

from parallax.models import Document
from parallax.sources.base import HttpSource


class EuropePMC(HttpSource):
    """Europe PMC REST search - abstracts, preprints and full-text metadata in one call."""

    name = "europepmc"
    description = "Biomedical literature and preprints (Europe PMC)."
    base_url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"

    def search(self, query: str, limit: int = 5) -> list[Document]:
        data = self.request_json(
            self.base_url,
            params={
                "query": query,
                "format": "json",
                "pageSize": limit,
                "resultType": "core",
                "sort": "RELEVANCE",
            },
        )
        docs: list[Document] = []
        for r in data.get("resultList", {}).get("result", [])[:limit]:
            pmid = r.get("pmid") or ""
            ident = f"PMID:{pmid}" if pmid else (r.get("doi") or r.get("id", ""))
            url = (
                f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
                if pmid
                else f"https://europepmc.org/article/{r.get('source', 'MED')}/{r.get('id', '')}"
            )
            year = r.get("pubYear")
            docs.append(
                Document(
                    source=self.name,
                    identifier=ident,
                    title=r.get("title", "").strip(),
                    text=(r.get("abstractText") or "").replace("<h4>", " ").replace("</h4>", " "),
                    url=url,
                    year=int(year) if year and str(year).isdigit() else None,
                    metadata={"journal": r.get("journalTitle"), "cited_by": r.get("citedByCount")},
                )
            )
        return docs


class PubMed(HttpSource):
    """NCBI PubMed via E-utilities (esearch + efetch). Set NCBI_API_KEY for 10 req/s."""

    name = "pubmed"
    description = "PubMed abstracts (NCBI E-utilities)."
    base_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.api_key = os.environ.get("NCBI_API_KEY")
        if self.api_key:
            self.min_interval = 0.11

    def _params(self, **kw: Any) -> dict[str, Any]:
        if self.api_key:
            kw["api_key"] = self.api_key
        return kw

    def search(self, query: str, limit: int = 5) -> list[Document]:
        ids = (
            self.request_json(
                f"{self.base_url}/esearch.fcgi",
                params=self._params(
                    db="pubmed", term=query, retmax=limit, retmode="json", sort="relevance"
                ),
            )
            .get("esearchresult", {})
            .get("idlist", [])
        )
        if not ids:
            return []
        xml = self.request_text(
            f"{self.base_url}/efetch.fcgi",
            params=self._params(db="pubmed", id=",".join(ids), retmode="xml"),
        )
        return self._parse(xml)

    def _parse(self, xml: str) -> list[Document]:
        docs = []
        root = ET.fromstring(xml)
        for art in root.iter("PubmedArticle"):
            pmid = art.findtext(".//PMID", default="")
            title_el = art.find(".//ArticleTitle")
            title = "".join(title_el.itertext()) if title_el is not None else ""
            abstract = " ".join("".join(n.itertext()) for n in art.findall(".//AbstractText"))
            year = art.findtext(".//PubDate/Year")
            docs.append(
                Document(
                    source=self.name,
                    identifier=f"PMID:{pmid}",
                    title=title.strip(),
                    text=abstract.strip(),
                    url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                    year=int(year) if year and year.isdigit() else None,
                )
            )
        return docs
