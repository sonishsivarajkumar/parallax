"""Store, playbooks, report, REST API and CLI."""

from __future__ import annotations

import time

import pytest
import yaml
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from parallax import sources as source_registry
from parallax.cli import app as cli
from parallax.demo import seed_demo
from parallax.models import Note
from parallax.playbooks import list_playbooks, question_from_dict
from parallax.report import compare_runs, to_markdown
from parallax.server.app import create_app
from parallax.store import Store


@pytest.fixture
def store(tmp_path) -> Store:
    return Store(tmp_path / "ws.db")


@pytest.fixture
def demo(store):
    return seed_demo(store)


def test_all_playbooks_build_questions():
    books = list_playbooks()
    assert len(books) >= 6
    for name in books:
        q = question_from_dict({"playbook": name, "title": "t", "prompt": "p"})
        assert q.criteria


def test_playbook_overrides_and_drops():
    q = question_from_dict(
        {
            "playbook": "indication_selection",
            "title": "t",
            "prompt": "p",
            "criteria_overrides": {"landscape": {"weight": 0.25}},
            "drop_criteria": ["differentiation"],
        }
    )
    assert q.criterion("landscape").weight == 0.25
    assert "differentiation" not in {c.id for c in q.criteria}


def test_demo_creates_two_versions(store, demo):
    (project,) = store.list_projects()
    assert project["run_count"] == 2
    v1, v2 = demo
    assert v2.version == v1.version + 1 and v2.illustrative
    rows = compare_runs(v1, v2)
    assert any(r["change"] == "new" for r in rows)


def test_demo_is_deterministic(tmp_path):
    a = seed_demo(Store(tmp_path / "a.db"))[-1]
    b = seed_demo(Store(tmp_path / "b.db"))[-1]
    names = lambda run: [run.candidate(r.candidate_id).name for r in run.ranking]  # noqa: E731
    assert names(a) == names(b)
    assert len(a.evidence) == len(b.evidence)


def test_markdown_report(demo):
    md = to_markdown(demo[-1])
    assert md.startswith("# ") and "Illustrative data" in md and "| # | Candidate" in md


def test_notes_roundtrip(store, demo):
    run = demo[0]
    store.add_note(Note(run_id=run.id, candidate_id=run.candidates[0].id, author="a", body="hello"))
    assert [n.body for n in store.list_notes(run.id)] == ["hello"]


def test_api_read_endpoints(store, demo):
    client = TestClient(create_app(store, allow_runs=False))
    assert client.get("/api/health").json()["ok"]
    projects = client.get("/api/projects").json()
    runs = client.get(f"/api/projects/{projects[0]['id']}/runs").json()
    assert [r["version"] for r in runs] == [2, 1]
    run = client.get(f"/api/runs/{runs[0]['id']}").json()
    assert run["ranking"] and "trace" not in run
    cid = run["ranking"][0]["candidate_id"]
    detail = client.get(f"/api/runs/{run['id']}/candidates/{cid}").json()
    assert detail["evidence"] and detail["trace"]
    assert client.get(f"/api/runs/{run['id']}/report.md").text.startswith("# ")
    assert client.get(f"/api/compare?old={runs[1]['id']}&new={runs[0]['id']}").status_code == 200
    note = client.post(
        f"/api/runs/{run['id']}/notes", json={"body": "<b>hi</b>", "candidate_id": cid}
    )
    assert note.status_code == 201
    assert client.post(f"/api/runs/{run['id']}/notes", json={"body": "  "}).status_code == 422
    assert client.get("/api/runs/nope").status_code == 404
    assert client.get("/").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    assert (
        client.post(f"/api/projects/{projects[0]['id']}/runs", json={"question": {}}).status_code
        == 403
    )


def test_api_launches_offline_run(store, fake_source, question):
    source_registry.register("fake", lambda: fake_source)
    client = TestClient(create_app(store, default_llm="offline"))
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    resp = client.post(
        f"/api/projects/{pid}/runs",
        json={
            "question": question.model_dump(mode="json"),
            "config": {"sources": ["fake"], "depth_budget": 2, "monte_carlo_samples": 200},
        },
    )
    assert resp.status_code == 202
    rid = resp.json()["id"]
    for _ in range(100):
        status = client.get(f"/api/runs/{rid}/status").json()
        if status["status"] in ("complete", "failed"):
            break
        time.sleep(0.05)
    assert status["status"] == "complete", status
    bad = client.post(f"/api/projects/{pid}/runs", json={"question": {"title": "x"}, "config": {}})
    assert bad.status_code == 422


def test_cli_end_to_end(tmp_path, fake_source):
    source_registry.register("fake", lambda: fake_source)
    runner = CliRunner()
    assert runner.invoke(cli, ["playbooks"]).exit_code == 0
    qfile = tmp_path / "q.yaml"
    res = runner.invoke(cli, ["init", "indication_selection", "--out", str(qfile)])
    assert res.exit_code == 0, res.output
    data = yaml.safe_load(qfile.read_text())
    data["seed_candidates"] = ["Alphaitis", "Betaosis"]
    data["run"]["sources"] = ["fake"]
    data["run"]["depth_budget"] = 2
    qfile.write_text(yaml.safe_dump(data))
    db, memo = tmp_path / "w.db", tmp_path / "memo.md"
    res = runner.invoke(
        cli, ["run", str(qfile), "--db", str(db), "--report", str(memo), "--llm", "offline"]
    )
    assert res.exit_code == 0, res.output
    assert "Alphaitis" in memo.read_text()
    assert runner.invoke(cli, ["init", "--out", str(qfile)]).exit_code != 0  # refuses to overwrite
