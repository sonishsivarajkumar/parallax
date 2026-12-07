"""v0.2: connectors, knowledge base, auth & roles, threads, what-if, evaluation, MCP."""

from __future__ import annotations

import asyncio
import json
import sqlite3

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from parallax.cli import app as cli
from parallax.demo import seed_demo
from parallax.engine.orchestrator import Engine
from parallax.engine.whatif import as_new_version, rerank, reweighted_question
from parallax.evaluation import (
    Benchmark,
    Case,
    Variant,
    average_precision,
    brier,
    ndcg_at_k,
    precision_at_k,
    reciprocal_rank,
    run_benchmark,
    synthetic_benchmark,
)
from parallax.llm.offline import OfflineLLM
from parallax.models import Role, Run, RunConfig
from parallax.server.app import create_app
from parallax.sources import ChEMBL, GTEx, OpenFDA, TargetProfile, UniProt, build_sources
from parallax.sources.knowledge import KnowledgeBase
from parallax.store import Store


@pytest.fixture
def store(tmp_path) -> Store:
    return Store(tmp_path / "ws.db")


@pytest.fixture
def demo(store):
    return seed_demo(store)


def _fast(src):
    src.min_interval = 0
    return src


# ------------------------------------------------------------------- connectors


@respx.mock
def test_targetprofile_builds_sectioned_dossier(tmp_path):
    target = {
        "id": "ENSG1",
        "approvedSymbol": "ABC1",
        "approvedName": "abc",
        "functionDescriptions": ["Regulates lipids. {ECO:0000269|PubMed:1}"],
        "isEssential": False,
        "tractability": [
            {"label": "Approved Drug", "value": True, "modality": "AB"},
            {"label": "x", "value": False, "modality": "SM"},
        ],
        "safetyLiabilities": [{"event": "hepatotoxicity", "datasource": "ToxCast"}],
        "mousePhenotypes": [{"modelPhenotypeLabel": "abnormal lipid level"}],
        "drugAndClinicalCandidates": {
            "count": 1,
            "rows": [
                {
                    "maxClinicalStage": "PHASE_3",
                    "drug": {
                        "id": "CHEMBL9",
                        "name": "DRUGMAB",
                        "mechanismsOfAction": {"rows": [{"mechanismOfAction": "ABC1 inhibitor"}]},
                    },
                    "diseases": [{"disease": {"name": "hyperlipidemia"}}, {"disease": None}],
                }
            ],
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read().decode()
        if "search(" in body:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "search": {
                            "hits": [
                                {
                                    "id": "ENSG1",
                                    "entity": "target",
                                    "name": "ABC1",
                                    "description": "",
                                }
                            ]
                        }
                    }
                },
            )
        return httpx.Response(200, json={"data": {"target": target}})

    respx.post("https://api.platform.opentargets.org/api/v4/graphql").mock(side_effect=handler)
    src = _fast(TargetProfile(cache_dir=tmp_path))
    docs = {d.identifier.split("#")[1]: d for d in src.search("ABC1 safety", 10)}
    assert set(docs) == {
        "function",
        "tractability",
        "safety",
        "essentiality",
        "mouse phenotypes",
        "clinical candidates",
    }
    assert "ECO:" not in docs["function"].text
    assert "hepatotoxicity" in docs["safety"].text
    assert (
        "DRUGMAB" in docs["clinical candidates"].text
        and "hyperlipidemia" in docs["clinical candidates"].text
    )
    assert src.drugs_for_target("ABC1") == [
        {"name": "Drugmab", "description": "phase 3 drug acting on ABC1", "id": "CHEMBL9"}
    ]


@respx.mock
def test_gtex_summarises_tissue_specificity(tmp_path):
    respx.get("https://gtexportal.org/api/v2/reference/gene").mock(
        return_value=httpx.Response(200, json={"data": [{"gencodeId": "ENSG2.1"}]})
    )
    respx.get("https://gtexportal.org/api/v2/expression/medianGeneExpression").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {"median": 50.0, "tissueSiteDetailId": "Liver"},
                    {"median": 0.1, "tissueSiteDetailId": "Brain_Cortex"},
                    {"median": 0.2, "tissueSiteDetailId": "Lung"},
                ]
            },
        )
    )
    (doc,) = _fast(GTEx(cache_dir=tmp_path)).search("GENE2 expression")
    assert (
        "tissue-restricted" in doc.text and "Liver 50.0" in doc.text and "Brain Cortex" in doc.text
    )


@respx.mock
def test_openfda_label_and_faers_and_no_match(tmp_path):
    def label(request: httpx.Request) -> httpx.Response:
        if "zzzz" in str(request.url):
            return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "set_id": "S1",
                        "openfda": {"brand_name": ["BRANDX"]},
                        "boxed_warning": ["Risk of liver injury."],
                        "indications_and_usage": ["For X."],
                    }
                ]
            },
        )

    respx.get("https://api.fda.gov/drug/label.json").mock(side_effect=label)
    respx.get("https://api.fda.gov/drug/event.json").mock(
        return_value=httpx.Response(200, json={"results": [{"term": "NAUSEA", "count": 10}]})
    )
    src = _fast(OpenFDA(cache_dir=tmp_path))
    docs = src.search("drugx")
    assert (
        docs[0].title == "FDA label: BRANDX"
        and "Boxed warning: Risk of liver injury." in docs[0].text
    )
    assert "dailymed" in docs[0].url and docs[0].metadata["boxed_warning"]
    assert "nausea (10)" in docs[1].text
    assert src.search("zzzz") == []


@respx.mock
def test_chembl_mechanism(tmp_path):
    respx.get("https://www.ebi.ac.uk/chembl/api/data/molecule.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "molecules": [
                    {
                        "molecule_chembl_id": "CHEMBL1",
                        "pref_name": "DRUGX",
                        "molecule_type": "Antibody",
                        "max_phase": 4,
                        "atc_classifications": ["C10AX13"],
                    }
                ]
            },
        )
    )
    respx.get("https://www.ebi.ac.uk/chembl/api/data/mechanism.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "mechanisms": [
                    {
                        "mechanism_of_action": "X inhibitor",
                        "action_type": "INHIBITOR",
                        "target_chembl_id": "CHEMBL2",
                    }
                ]
            },
        )
    )
    (doc,) = _fast(ChEMBL(cache_dir=tmp_path)).search("drugx mechanism")
    assert "X inhibitor (inhibitor, target CHEMBL2)" in doc.text and "C10AX13" in doc.text


def test_uniprot_parsing():
    r = {
        "primaryAccession": "Q9NZC2",
        "proteinDescription": {"recommendedName": {"fullName": {"value": "Triggering receptor"}}},
        "comments": [
            {"commentType": "FUNCTION", "texts": [{"value": "Forms a receptor complex."}]},
            {
                "commentType": "DISEASE",
                "disease": {"diseaseId": "PLOSL2", "description": "A leukodystrophy."},
            },
        ],
    }
    doc = UniProt()._doc(r, "TREM2")
    assert (
        doc.identifier == "UniProt:Q9NZC2"
        and "Function: Forms" in doc.text
        and "PLOSL2" in doc.text
    )


# --------------------------------------------------------------- knowledge base


def test_runs_are_indexed_into_knowledge_base(store, demo):
    entities = store.kb_entities()
    assert {e.name for e in entities} >= {"Wilson disease", "Hemophilia B"}
    assert store.index_run(demo[-1]) == 0  # idempotent
    wilson = store.kb_evidence("wilson disease")
    assert wilson and all(r["illustrative"] for r in wilson)


def test_knowledge_source_reuses_real_but_not_synthetic_evidence(
    store, demo, question, fake_source
):
    kb = KnowledgeBase(store)
    assert kb.search("Wilson disease prognosis") == []  # demo data is illustrative
    real = Engine(OfflineLLM(), {"fake": fake_source}, max_workers=1).run(
        Run(
            project_id=store.create_project("p").id,
            question=question,
            config=RunConfig(sources=["fake"], monte_carlo_samples=100),
        )
    )
    store.save_run(real)
    docs = kb.search("alphaitis mechanism")
    assert docs and all(d.metadata["via"] == "knowledge" for d in docs)
    assert docs[0].identifier.startswith("F-Alphaitis")  # original citation preserved
    with pytest.raises(ValueError, match="store"):
        build_sources(["knowledge"])
    assert "knowledge" in build_sources(["knowledge"], store)


def test_notes_table_migration(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE notes (id TEXT PRIMARY KEY, run_id TEXT NOT NULL, candidate_id TEXT, criterion_id TEXT, author TEXT, body TEXT NOT NULL, created_at TEXT NOT NULL)"
    )
    con.commit()
    con.close()
    Store(path)
    cols = {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(notes)")}
    assert "parent_id" in cols


# ---------------------------------------------------------------- auth & roles


def test_users_and_tokens(store):
    _user, token = store.add_user("ana", Role.editor)
    assert token.startswith("plx_") and store.user_for_token(token).name == "ana"
    assert store.user_for_token("plx_wrong") is None
    assert Role.admin.allows(Role.editor) and not Role.viewer.allows(Role.editor)
    assert store.remove_user("ana") and store.user_for_token(token) is None


def test_api_auth_roles_threads_and_whatif(store, demo):
    _, admin = store.add_user("ada", Role.admin)
    _, editor = store.add_user("ed", Role.editor)
    _, viewer = store.add_user("vi", Role.viewer)
    client = TestClient(create_app(store, auth=True, allow_runs=False))
    h = lambda t: {"authorization": f"Bearer {t}"}  # noqa: E731
    assert client.get("/api/health").json()["auth"] is True
    assert client.get("/api/projects").status_code == 401
    assert client.get("/api/projects", headers=h("plx_nope")).status_code == 401
    assert client.get("/api/me", headers=h(viewer)).json()["role"] == "viewer"
    run = demo[-1]
    cid = run.ranking[0].candidate_id

    # viewers read, editors write, admins manage users
    assert (
        client.post(f"/api/runs/{run.id}/notes", json={"body": "x"}, headers=h(viewer)).status_code
        == 403
    )
    root = client.post(
        f"/api/runs/{run.id}/notes",
        json={"body": "why?", "author": "spoofed", "candidate_id": cid, "criterion_id": "biology"},
        headers=h(editor),
    ).json()
    assert root["author"] == "ed"  # identity comes from the token
    reply = client.post(
        f"/api/runs/{run.id}/notes",
        json={"body": "because", "parent_id": root["id"]},
        headers=h(editor),
    )
    assert reply.status_code == 201 and reply.json()["parent_id"] == root["id"]
    assert (
        client.post(
            f"/api/runs/{run.id}/notes",
            json={"body": "x", "parent_id": "note_missing"},
            headers=h(editor),
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/runs/{run.id}/notes",
            json={"body": "x", "criterion_id": "nope"},
            headers=h(editor),
        ).status_code
        == 422
    )
    assert client.get("/api/users", headers=h(editor)).status_code == 403
    created = client.post(
        "/api/users", json={"name": "new", "role": "viewer"}, headers=h(admin)
    ).json()
    assert created["token"].startswith("plx_")
    assert client.delete("/api/users/new", headers=h(admin)).status_code == 204

    # what-if: viewers may explore, only editors may save
    body = {"weights": {"landscape": 0, "unmet_need": 3}}
    rows = client.post(f"/api/runs/{run.id}/whatif", json=body, headers=h(viewer)).json()["rows"]
    assert len(rows) == len(run.ranking) and {"change", "base_rank"} <= set(rows[0])
    assert (
        client.post(
            f"/api/runs/{run.id}/whatif", json={"weights": {"bogus": 1}}, headers=h(viewer)
        ).status_code
        == 422
    )
    assert (
        client.post(f"/api/runs/{run.id}/whatif/save", json=body, headers=h(viewer)).status_code
        == 403
    )
    saved = client.post(f"/api/runs/{run.id}/whatif/save", json=body, headers=h(editor)).json()
    assert saved["version"] == run.version + 1

    # knowledge endpoints
    ents = client.get("/api/knowledge?q=wilson", headers=h(viewer)).json()
    assert ents[0]["name"] == "Wilson disease"
    assert client.get(f"/api/knowledge/{ents[0]['key']}", headers=h(viewer)).status_code == 200
    assert client.get("/api/knowledge/unknown-thing", headers=h(viewer)).status_code == 404


# -------------------------------------------------------------------- what-if


def test_whatif_unchanged_weights_reproduce_ranking(demo):
    run = demo[-1]
    _, ranking = rerank(run, {})
    assert [r.candidate_id for r in ranking] == [r.candidate_id for r in run.ranking]


def test_whatif_changes_and_validates(demo):
    run = demo[-1]
    with pytest.raises(ValueError):
        reweighted_question(run.question, {"x": 1})
    with pytest.raises(ValueError):
        reweighted_question(run.question, dict.fromkeys((c.id for c in run.question.criteria), 0))
    new = as_new_version(run, {"landscape": 0}, version=99)
    assert new.id != run.id and new.version == 99
    assert new.question.criterion("landscape").weight == 0
    assert run.question.criterion("landscape").weight != 0  # original untouched
    assert new.trace[-1].title.startswith("What-if")


# ----------------------------------------------------------------- evaluation


def test_metrics():
    ranked = ["a", "b", "c", "d"]
    pos = {"a", "c"}
    assert precision_at_k(ranked, pos, 2) == 0.5
    assert average_precision(ranked, pos) == pytest.approx((1 + 2 / 3) / 2)
    assert reciprocal_rank(["x", "a"], pos) == 0.5
    assert ndcg_at_k(["a", "c"], pos, 2) == pytest.approx(1.0)
    assert brier({"a": 1.0, "b": 0.0}, {"a"}) == 0.0


def test_synthetic_benchmark_rewards_depth():
    bench, factory = synthetic_benchmark(n_cases=3, n_candidates=12, k=3, depths=(0, 24))
    res = run_benchmark(bench, source_factory=factory)["variants"]
    assert (
        res["depth-24"]["mean"]["average_precision"] >= res["depth-0"]["mean"]["average_precision"]
    )
    assert res["depth-24"]["mean"]["evidence"] > res["depth-0"]["mean"]["evidence"]


def test_yaml_style_benchmark_with_custom_sources(question, fake_source):
    bench = Benchmark(
        name="t",
        k=2,
        variants=[Variant(name="offline", run={"depth_budget": 2, "monte_carlo_samples": 200})],
        cases=[
            Case(
                name="c1",
                question=question.model_dump(mode="json"),
                positives=["Alphaitis", "Deltapathy"],
            )
        ],
    )
    res = run_benchmark(bench, source_factory=lambda case, cfg: {"fake": fake_source})
    m = res["variants"]["offline"]["mean"]
    assert m["precision_at_k"] == 1.0 and m["reciprocal_rank"] == 1.0


# ------------------------------------------------------------------------ MCP


def test_mcp_server_tools(store, demo):
    pytest.importorskip("mcp")
    from parallax.mcp_server import build_server

    run = demo[-1]
    srv = build_server(store)
    names = {t.name for t in asyncio.run(srv.list_tools())}
    assert {
        "get_ranking",
        "get_candidate",
        "search_knowledge",
        "what_if",
        "add_note",
        "run_question",
    } <= names
    ro_names = {t.name for t in asyncio.run(build_server(store, read_only=True).list_tools())}
    assert (
        "add_note" not in ro_names and "run_question" not in ro_names and "get_ranking" in ro_names
    )

    res = asyncio.run(srv.call_tool("get_ranking", {"run_id": run.id, "top": 2}))
    payload = json.loads(res.content[0].text)
    assert len(payload["ranking"]) == 2 and payload["illustrative"] is True
    res = asyncio.run(
        srv.call_tool("get_candidate", {"run_id": run.id, "candidate": "wilson disease"})
    )
    assert json.loads(res.content[0].text)["name"] == "Wilson disease"
    asyncio.run(
        srv.call_tool(
            "add_note", {"run_id": run.id, "body": "from agent", "candidate": "Wilson disease"}
        )
    )
    assert any(n.body == "from agent" for n in store.list_notes(run.id))


# ------------------------------------------------------------------------ CLI


def test_cli_users_kb_eval(tmp_path):
    runner = CliRunner()
    db = str(tmp_path / "w.db")
    seed_demo(Store(db))
    res = runner.invoke(cli, ["users", "add", "zoe", "--role", "editor", "--db", db])
    assert res.exit_code == 0 and "plx_" in res.output
    assert "zoe" in runner.invoke(cli, ["users", "list", "--db", db]).output
    assert "Wilson disease" in runner.invoke(cli, ["kb", "search", "wilson", "--db", db]).output
    assert runner.invoke(cli, ["kb", "show", "wilson disease", "--db", db]).exit_code == 0
    out = tmp_path / "eval.json"
    res = runner.invoke(cli, ["eval", "--synthetic", "--out", str(out)])
    assert res.exit_code == 0, res.output
    assert "depth-32" in json.loads(out.read_text())["variants"]


def test_local_sources_always_consulted(tmp_path, criteria, fake_source):
    from parallax.models import InternalDataset, Question

    (tmp_path / "d.csv").write_text("gene,note\nAlphaitis,significant improvement in our model\n")
    q = Question(
        title="t",
        prompt="p",
        criteria=criteria,
        seed_candidates=["Alphaitis"],
        internal_data=[InternalDataset(name="ours", path="d.csv")],
    )
    run = Run(
        project_id="p",
        question=q,
        config=RunConfig(sources=["fake"], depth_budget=0, monte_carlo_samples=100),
    )
    run = Engine(OfflineLLM(), {"fake": fake_source}, base_dir=tmp_path, max_workers=1).run(run)
    assert any(e.citation.source == "internal" for e in run.evidence)
