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
from parallax.models import Run, RunConfig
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
        build_sources(config.sources),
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
) -> None:
    """Serve the shared workspace UI and REST API."""
    _serve(Store(db), host, port, llm, allow_runs)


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


def _serve(store: Store, host: str, port: int, llm: str | None, allow_runs: bool) -> None:
    import uvicorn

    from parallax.server.app import create_app

    console.print(f"workspace at [bold]http://{host}:{port}[/]")
    uvicorn.run(
        create_app(store, default_llm=llm, allow_runs=allow_runs),
        host=host,
        port=port,
        log_level="warning",
    )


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
