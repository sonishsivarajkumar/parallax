from __future__ import annotations

import httpx
import pytest
import respx

from parallax.models import InternalDataset
from parallax.sources import (
    ClinicalTrials,
    EuropePMC,
    GnomADConstraint,
    InternalData,
    OpenTargets,
    PubMed,
    build_sources,
)


@pytest.fixture
def cache(tmp_path):
    return tmp_path / "cache"


@respx.mock
def test_europepmc_parses_and_caches(cache):
    route = respx.get("https://www.ebi.ac.uk/europepmc/webservices/rest/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "resultList": {
                    "result": [
                        {
                            "pmid": "123",
                            "title": "T",
                            "abstractText": "A",
                            "pubYear": "2021",
                            "id": "123",
                            "source": "MED",
                        }
                    ]
                }
            },
        )
    )
    src = EuropePMC(cache_dir=cache)
    src.min_interval = 0
    docs = src.search("x", 3)
    assert docs[0].identifier == "PMID:123" and docs[0].year == 2021
    assert docs[0].url.endswith("/123/")
    src.search("x", 3)
    assert route.call_count == 1  # second call served from disk cache


@respx.mock
def test_clinicaltrials_surfaces_why_stopped(cache):
    respx.get("https://clinicaltrials.gov/api/v2/studies").mock(
        return_value=httpx.Response(
            200,
            json={
                "studies": [
                    {
                        "protocolSection": {
                            "identificationModule": {"nctId": "NCT01", "briefTitle": "Trial"},
                            "statusModule": {
                                "overallStatus": "TERMINATED",
                                "whyStopped": "Lack of efficacy",
                                "startDateStruct": {"date": "2019-03"},
                            },
                            "designModule": {"phases": ["PHASE2"]},
                            "conditionsModule": {"conditions": ["X"]},
                        }
                    }
                ]
            },
        )
    )
    doc = ClinicalTrials(cache_dir=cache).search("x")[0]
    assert "terminated" in doc.text and "Lack of efficacy" in doc.text
    assert doc.year == 2019 and doc.url.endswith("NCT01")


@respx.mock
def test_opentargets_drops_umbrella_terms(cache):
    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read().decode()
        if "search(" in body:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "search": {
                            "hits": [
                                {"id": "ENSG1", "entity": "target", "name": "G", "description": ""}
                            ]
                        }
                    }
                },
            )
        rows = [
            {
                "score": 0.9,
                "disease": {
                    "id": "A",
                    "name": "nervous system disease",
                    "description": "",
                    "isTherapeuticArea": True,
                    "children": [],
                },
            },
            {
                "score": 0.8,
                "disease": {
                    "id": "B",
                    "name": "hereditary disease",
                    "description": "",
                    "isTherapeuticArea": False,
                    "children": [{"id": str(i)} for i in range(50)],
                },
            },
            {
                "score": 0.7,
                "disease": {
                    "id": "C",
                    "name": "specific disease",
                    "description": "d",
                    "isTherapeuticArea": False,
                    "children": [],
                },
            },
        ]
        return httpx.Response(
            200, json={"data": {"target": {"associatedDiseases": {"rows": rows}}}}
        )

    respx.post("https://api.platform.opentargets.org/api/v4/graphql").mock(side_effect=handler)
    ot = OpenTargets(cache_dir=cache)
    ot.min_interval = 0
    assert [d["name"] for d in ot.diseases_for_target("G")] == ["specific disease"]


@respx.mock
def test_gnomad_interprets_constraint(cache):
    respx.post("https://gnomad.broadinstitute.org/api").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": {
                    "gene": {
                        "symbol": "ABC1",
                        "gene_id": "ENSG9",
                        "gnomad_constraint": {
                            "pLI": 0.0,
                            "oe_lof": 0.9,
                            "oe_lof_upper": 1.2,
                            "oe_mis": 1.0,
                            "mis_z": 0.1,
                        },
                    }
                }
            },
        )
    )
    src = GnomADConstraint(cache_dir=cache)
    src.min_interval = 0
    docs = src.search("ABC1 toxicity")
    assert len(docs) == 1 and "tolerant" in docs[0].text


def test_pubmed_xml_parsing():
    xml = """<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>42</PMID><Article>
      <ArticleTitle>Title <i>x</i></ArticleTitle><Abstract><AbstractText>Part one.</AbstractText>
      <AbstractText>Part two.</AbstractText></Abstract><Journal><JournalIssue><PubDate><Year>2020</Year></PubDate></JournalIssue></Journal>
      </Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"""
    (doc,) = PubMed()._parse(xml)
    assert doc.identifier == "PMID:42" and doc.title == "Title x" and doc.year == 2020
    assert doc.text == "Part one. Part two."


def test_internal_bm25(tmp_path):
    (tmp_path / "t.tsv").write_text(
        "gene\tnote\nPMP22\tupregulated in disease model\nMPZ\tunchanged\n"
    )
    (tmp_path / "n.md").write_text(
        "First paragraph about PMP22 dosage.\n\nSecond about something else."
    )
    src = InternalData(
        [InternalDataset(name="de", path="t.tsv"), InternalDataset(name="notes", path="n.md")],
        base_dir=tmp_path,
    )
    hits = src.search("PMP22 upregulated")
    assert hits[0].identifier == "de#1"
    assert any(h.identifier == "notes#p1" for h in hits)
    assert src.search("zzz") == []


def test_internal_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        InternalData([InternalDataset(name="x", path="missing.csv")], base_dir=tmp_path)


def test_registry_rejects_unknown():
    with pytest.raises(ValueError, match="unknown sources"):
        build_sources(["nope"])
