"""Command-line interface: ``parallax --help``."""

from __future__ import annotations

import logging
from pathlib import Path

import typer
import yaml
from rich.console import Console
from rich.table import Table

from parallax import __version__
from parallax.engine.orchestrator import Engine
from parallax.llm import get_llm
from parallax.models import Role, Run, RunConfig
from parallax.playbooks import list_playbooks, load_playbook, load_question
from parallax.report import to_markdown
from parallax.sources import available, build_sources
from parallax.store import Store

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Parallax: open-source scientific reasoning for high-stakes R&D decisions.",
)
console = Console()

DB = typer.Option("parallax.db", "--db", help="Workspace database file.")


@app.callback()
def _main(verbose: bool = typer.Option(False, "-v", "--verbose")) -> None:
    logging.basicConfig(
        level=logging.INFO if verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )


@app.command()
def version() -> None:
    """Print the version."""
    console.print(__version__)


@app.command()
def playbooks() -> None:
    """List built-in decision playbooks."""
    t = Table("name", "title", "criteria", "for")
    for name, b in list_playbooks().items():
        t.add_row(
            name, b["title"], ", ".join(c["id"] for c in b["criteria"]), b.get("audience", "")
        )
    console.print(t)


@app.command()
def sources() -> None:
    """List available evidence connectors."""
    for name in available():
        console.print(f"- {name}")


@app.command()
def init(
    playbook: str = typer.Argument("indication_selection"),
    out: Path = typer.Option(Path("question.yaml"), "--out", "-o"),
) -> None:
    """Write a starter question file for a playbook."""
    book = load_playbook(playbook)
    template = {
        "playbook": playbook,
        "title": book["summary"],
        "prompt": "Describe the decision, the asset or platform, and what a good answer looks like.",
        "context": "",
        "constraints": ["e.g. modality, delivery route, budget, timelines"],
        "prior_hypotheses": [],
        "seed_candidates": [],
        "generators": [],
        "internal_data": [],
        "criteria_overrides": {c["id"]: {"weight": c.get("weight", 1.0)} for c in book["criteria"]},
        "run": {
            "depth_budget": 20,
            "shortlist_size": 6,
            "sources": ["europepmc", "clinicaltrials", "opentargets"],
        },
    }
    if out.exists():
        raise typer.BadParameter(f"{out} already exists")
    out.write_text(yaml.safe_dump(template, sort_keys=False))
    console.print(f"[green]wrote[/] {out}")


@app.command()
def run(
    question_file: Path = typer.Argument(..., exists=True, readable=True),
    llm: str | None = typer.Option(
        None,
        help="offline | claude[:model] | bedrock[:model] | vertex[:model]. Default: $PARALLAX_LLM or offline.",
    ),
    project: str | None = typer.Option(None, help="Project name (defaults to the question title)."),
    source: list[str] | None = typer.Option(
        None, "--source", "-s", help="Override sources (repeatable)."
    ),
    depth: int | None = typer.Option(None, help="Override depth budget."),
    report: Path | None = typer.Option(None, help="Also write a Markdown memo here."),
    workers: int = typer.Option(8, help="Parallel candidates."),
    db: str = DB,
) -> None:
    """Run a question end to end and store it as a new version."""
    question, run_cfg = load_question(question_file)
    if source:
        run_cfg["sources"] = list(source)
    if depth is not None:
        run_cfg["depth_budget"] = depth
    config = RunConfig(**run_cfg)
    store = Store(db)
    proj = store.get_or_create_project(project or question.title)
    run_obj = Run(
        project_id=proj.id, version=store.next_version(proj.id), question=question, config=config
    )
    provider = get_llm(llm)
    engine = Engine(
        provider,
        build_sources(config.sources, store),
        on_event=lambda m: console.print(f"[dim]·[/] {m}"),
        max_workers=workers,
        base_dir=question_file.parent.resolve(),
    )
    console.print(
        f"[bold]{question.title}[/]  (v{run_obj.version}, {provider.name}, sources: {', '.join(config.sources)})"
    )
    with console.status("reasoning..."):
        engine.run(run_obj)
    store.save_run(run_obj)
    if run_obj.error:
        console.print(f"[red]failed:[/] {run_obj.error}")
        raise typer.Exit(1)
    _print_ranking(run_obj)
    if report:
        report.write_text(to_markdown(run_obj))
        console.print(f"[green]memo written to[/] {report}")
    console.print(f"run id [bold]{run_obj.id}[/] - open with: parallax serve --db {db}")


@app.command()
def demo(
    db: str = typer.Option("parallax-demo.db", "--db"),
    serve: bool = typer.Option(True, help="Start the workspace after seeding."),
    port: int = 8765,
) -> None:
    """Seed an illustrative workspace (offline, synthetic data) and open it."""
    from parallax.demo import seed_demo

    store = Store(db)
    runs = seed_demo(store, on_event=lambda m: None)
    _print_ranking(runs[-1])
    console.print("[yellow]Illustrative synthetic data - not real findings.[/]")
    if serve:
        _serve(store, "127.0.0.1", port, None, allow_runs=False)


@app.command()
def serve(
    db: str = DB,
    host: str = "127.0.0.1",
    port: int = 8765,
    llm: str | None = typer.Option(None, help="Provider for runs launched from the API."),
    allow_runs: bool = typer.Option(True, help="Allow launching runs over HTTP."),
    auth: bool = typer.Option(
        False, help="Require API tokens (create them with `parallax users add`)."
    ),
) -> None:
    """Serve the shared workspace UI and REST API."""
    store = Store(db)
    if auth and not any(u.role is Role.admin for u in store.list_users()):
        console.print(
            "[yellow]--auth is on but no admin exists: run `parallax users add NAME --role admin`[/]"
        )
    _serve(store, host, port, llm, allow_runs, auth)


@app.command()
def report(run_id: str, db: str = DB, out: Path | None = None) -> None:
    """Export a stored run as a Markdown decision memo."""
    run_obj = Store(db).get_run(run_id)
    if run_obj is None:
        raise typer.BadParameter(f"no run {run_id}")
    md = to_markdown(run_obj)
    if out:
        out.write_text(md)
    else:
        console.print(md)


def _serve(
    store: Store, host: str, port: int, llm: str | None, allow_runs: bool, auth: bool = False
) -> None:
    import uvicorn

    from parallax.server.app import create_app

    console.print(f"workspace at [bold]http://{host}:{port}[/]")
    uvicorn.run(
        create_app(store, default_llm=llm, allow_runs=allow_runs, auth=auth),
        host=host,
        port=port,
        log_level="warning",
    )


# --------------------------------------------------------------------------- users
users_app = typer.Typer(help="Manage workspace users and API tokens (for `serve --auth`).")
app.add_typer(users_app, name="users")


@users_app.command("add")
def users_add(
    name: str, role: Role = typer.Option(Role.viewer, help="viewer | editor | admin"), db: str = DB
) -> None:
    """Create a user and print their API token (shown only once)."""
    user, token = Store(db).add_user(name, role)
    console.print(f"created [bold]{user.name}[/] ({user.role.value})")
    console.print(f"token: [bold]{token}[/]  - store it now, it cannot be shown again")


@users_app.command("list")
def users_list(db: str = DB) -> None:
    """List users."""
    t = Table("name", "role", "created")
    for u in Store(db).list_users():
        t.add_row(u.name, u.role.value, f"{u.created_at:%Y-%m-%d}")
    console.print(t)


@users_app.command("remove")
def users_remove(name: str, db: str = DB) -> None:
    """Delete a user (their token stops working immediately)."""
    if not Store(db).remove_user(name):
        raise typer.BadParameter(f"no user {name}")
    console.print(f"removed {name}")


# ------------------------------------------------------------------- knowledge base
kb_app = typer.Typer(help="Query the cross-run knowledge base.")
app.add_typer(kb_app, name="kb")


@kb_app.command("search")
def kb_search(query: str = typer.Argument(""), db: str = DB, limit: int = 30) -> None:
    """Entities the workspace has evidence about."""
    t = Table("entity", "evidence", "for", "against", "runs")
    for e in Store(db).kb_entities(query, limit):
        t.add_row(e.name, str(e.evidence_count), str(e.supporting), str(e.conflicting), str(e.runs))
    console.print(t)


@kb_app.command("show")
def kb_show(entity: str, db: str = DB, limit: int = 30) -> None:
    """Accumulated evidence about one entity, strongest first."""
    rows = Store(db).kb_evidence(entity, limit)
    if not rows:
        raise typer.BadParameter(f"nothing known about {entity!r}")
    for r in rows:
        mark = {"supports": "[green]+[/]", "conflicts": "[red]-[/]"}.get(r["stance"], "~")
        console.print(f"{mark} {r['claim']} [dim]({r['source']} {r['identifier']})[/]")


# ---------------------------------------------------------------------- evaluation
@app.command("eval")
def evaluate(
    benchmark: Path | None = typer.Argument(None, help="Benchmark YAML; omit with --synthetic."),
    synthetic: bool = typer.Option(
        False, help="Run the built-in hidden-truth synthetic benchmark."
    ),
    out: Path | None = typer.Option(None, help="Write full results as JSON."),
) -> None:
    """Score configurations against benchmarks with known answers."""
    import json

    from parallax.evaluation import load_benchmark, run_benchmark, synthetic_benchmark

    if synthetic:
        bench, factory = synthetic_benchmark()
        results = run_benchmark(bench, source_factory=factory)
    elif benchmark:
        bench, base = load_benchmark(benchmark)
        results = run_benchmark(
            bench, base_dir=base, on_event=lambda m: console.print(f"[dim]·[/] {m}")
        )
    else:
        raise typer.BadParameter("give a benchmark file or --synthetic")
    metrics = {
        "precision_at_k": "P@k",
        "recall_at_k": "R@k",
        "average_precision": "AP",
        "ndcg_at_k": "nDCG@k",
        "reciprocal_rank": "MRR",
        "brier": "Brier↓",
        "evidence": "evidence",
    }
    t = Table("variant", *metrics.values(), title=f"benchmark: {results['benchmark']}")
    for name, v in results["variants"].items():
        t.add_row(name, *(f"{v['mean'].get(m, float('nan')):.3f}" for m in metrics))
    console.print(t)
    if out:
        out.write_text(json.dumps(results, indent=2))
        console.print(f"results written to {out}")


# ----------------------------------------------------------------------------- MCP
@app.command()
def mcp(
    db: str = DB,
    read_only: bool = typer.Option(False, help="Expose only read tools."),
    llm: str | None = typer.Option(None, help="Provider for the run_question tool."),
) -> None:
    """Serve the workspace to AI agents over the Model Context Protocol (stdio)."""
    try:
        from parallax.mcp_server import build_server
    except ImportError as exc:  # pragma: no cover
        raise typer.BadParameter(
            "install the MCP extra: pip install 'parallax-reasoning[mcp]'"
        ) from exc
    build_server(Store(db), read_only=read_only, llm=llm).run("stdio")


def _print_ranking(run_obj: Run) -> None:
    t = Table(
        "#",
        "candidate",
        "score (range)",
        "P(shortlist)",
        "rank 90%",
        "decision",
        title=f"v{run_obj.version} ranking",
    )
    for r in run_obj.ranking[:15]:
        c = run_obj.candidate(r.candidate_id)
        colour = {"pursue": "green", "validate": "yellow", "set_aside": "dim"}[r.decision]
        t.add_row(
            str(r.rank),
            c.name,
            f"{r.score:.1f} ({r.score_low:.1f}-{r.score_high:.1f})",
            f"{r.p_top_k:.0%}",
            f"{r.rank_low}-{r.rank_high}",
            f"[{colour}]{r.decision.replace('_', ' ')}[/]",
        )
    console.print(t)


if __name__ == "__main__":  # pragma: no cover
    app()
