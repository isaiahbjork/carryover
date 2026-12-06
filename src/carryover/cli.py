"""carryover: plan a migration, review the doubtful matches, apply it, and prove nothing was lost or doubled."""

from __future__ import annotations

import datetime as dt
import json
import secrets
from pathlib import Path
from typing import Annotated, Any

import typer

from carryover import pipeline
from carryover.config import ConfigError
from carryover.plan import Plan
from carryover.targets.base import TargetError

app = typer.Typer(add_completion=False, no_args_is_help=True, help=__doc__)

MappingOpt = Annotated[Path, typer.Option("--mapping", "-m", help="mapping.yml to use.")]
TargetOpt = Annotated[str | None, typer.Option("--target", help="Override the mapping's target URL.")]


def _ws(mapping: Path) -> pipeline.Workspace:
    try:
        return pipeline.Workspace.open(mapping)
    except ConfigError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(2) from None


def _rel(p: Path) -> str:
    """A path as the user would type it from here: relative when it's under the current folder."""
    try:
        return str(p.resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return str(p)


def _n(x: int) -> str:
    return f"{x:,}"


def _show(v: Any) -> str:
    if isinstance(v, list):
        return ", ".join(map(str, v)) or "(none)"
    if isinstance(v, dt.datetime):
        return v.strftime("%Y-%m-%d %H:%M")
    return "(empty)" if v in (None, "") else str(v)


@app.command()
def check(mapping: MappingOpt = Path("mapping.yml")) -> None:
    """Validate mapping.yml against the export files without staging anything."""
    from carryover import readers

    ws = _ws(mapping)
    try:
        for name, src in ws.mapping.sources.items():
            for entity, spec in src.entities():
                t = readers.read(ws.mapping.data_dir, spec, f"sources.{name}.{entity}")
                typer.echo(f"  ok  {name}.{entity:<9} {spec.file:<28} {_n(len(t.rows)):>7} rows")
    except ConfigError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(2) from None
    typer.echo("mapping.yml is valid.")


@app.command("plan")
def plan_cmd(
    mapping: MappingOpt = Path("mapping.yml"),
    delta: Annotated[
        Path | None, typer.Option(help="Folder of incremental exports: stage only rows updated since the last run.")
    ] = None,
    target: TargetOpt = None,
    show: Annotated[int, typer.Option(help="Print this many record diffs.")] = 5,
) -> None:
    """Stage the exports, match and merge, and write the plan: what apply would change, record by record."""
    ws = _ws(mapping)
    st = ws.state()
    try:
        staged = pipeline.stage_into(ws, st, delta)
        m = pipeline.match(ws, st)
        tg = ws.target(target)
        p = pipeline.plan(ws, m, tg)
    except ConfigError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(2) from None
    p.save(ws.dir / "plan.json")
    pipeline.write_review(ws, m)
    tg.close()
    st.close()

    kind = f"delta {delta}" if delta else "full export"
    typer.echo(f"Plan {p.plan_id} for {p.target}")
    typer.echo(
        f"  staged {_n(staged['rows_read'])} rows from the {kind}: {_n(staged['new'])} new, "
        f"{_n(staged['changed'])} changed, {_n(staged['rejected'])} rejected"
        + (f", {_n(staged['older'])} older than what's staged (kept the newer)" if staged["older"] else "")
    )
    if staged["already_staged"]:
        typer.echo(f"  skipped {_n(staged['already_staged'])} rows already staged (at or below the watermark)")
    typer.echo("")
    typer.echo(f"  {'':<10}{'create':>8}{'update':>8}{'merge':>8}{'unchanged':>11}")
    for entity, c in p.counts().items():
        typer.echo(f"  {entity:<10}{_n(c['create']):>8}{_n(c['update']):>8}{_n(c['merge']):>8}{_n(c['unchanged']):>11}")
    shown = [o for o in p.ops if o.action != "create"][:show]
    if shown:
        typer.echo("")
    for o in shown:
        if o.action == "merge":
            typer.echo(f"  merge  {o.id} into {o.into}  {o.label}")
            continue
        typer.echo(f"  update {o.entity[:-1]} {o.id}  {o.label}" + (f"  (+ {', '.join(o.keys)})" if o.keys else ""))
        for f, new in o.values.items():
            typer.echo(f"           {f}: {_show(o.before.get(f))} -> {_show(new)}")
    typer.echo("")
    if m.review:
        typer.echo(f"  {len(m.review)} pairs wait for a person: carryover review")
    if p.orphans:
        typer.echo(f"  {len(p.orphans)} deals or notes point at a record no export has (listed in the report)")
    typer.echo(f"  Saved {_rel(ws.dir / 'plan.json')}. Apply it with: carryover apply")


@app.command()
def apply(
    mapping: MappingOpt = Path("mapping.yml"),
    plan_file: Annotated[Path | None, typer.Option("--plan", help="Plan to apply (default: the last one).")] = None,
    target: TargetOpt = None,
) -> None:
    """Apply a saved plan. Refuses if the target changed since the plan; re-running a plan skips what's applied."""
    ws = _ws(mapping)
    path = plan_file or ws.dir / "plan.json"
    if not path.exists():
        typer.echo(f"No plan at {path}. Run: carryover plan", err=True)
        raise typer.Exit(2)
    p = Plan.load(path)
    tg = ws.target(target or p.target)
    if tg.url != p.target:
        typer.echo(f"This plan was made for {p.target}, not {tg.url}.", err=True)
        raise typer.Exit(2)
    run_id = "run-" + dt.datetime.now(dt.UTC).strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)
    try:
        r = tg.apply(p, run_id)
    except TargetError as e:
        typer.echo(f"Not applied: {e}", err=True)
        raise typer.Exit(1) from None
    finally:
        tg.close()
    if r.applied == 0 and r.skipped:
        typer.echo(f"Plan {p.plan_id} was already applied; nothing to do ({_n(r.skipped)} operations in the ledger).")
    else:
        typer.echo(
            f"Applied {_n(r.applied)} operations as {run_id}"
            + (f" ({_n(r.skipped)} already done)" if r.skipped else "")
            + "."
        )
    typer.echo("Check it with: carryover report")


@app.command()
def report(
    mapping: MappingOpt = Path("mapping.yml"),
    target: TargetOpt = None,
    check_: Annotated[bool, typer.Option("--check", help="Exit 1 if any check fails.")] = False,
) -> None:
    """Read the target back and reconcile it with the source rows: counts, doubles, lost values, totals, links."""
    from carryover import report as rep

    ws = _ws(mapping)
    st = ws.state()
    tg = ws.target(target)
    m = pipeline.match(ws, st)
    r = rep.build(ws, st, m, tg)
    (ws.dir / "report.json").write_text(json.dumps(r.to_json(), indent=1, default=str) + "\n")
    tg.close()
    st.close()
    typer.echo(rep.text(r))
    if check_ and not r.ok:
        raise typer.Exit(1)


@app.command("eval")
def eval_cmd(
    truth: Annotated[Path, typer.Option(help="CSV of source, source_id, person_id, planted.")] = Path(
        "data/sample/truth.csv"
    ),
    mapping: MappingOpt = Path("mapping.yml"),
    min_precision: Annotated[float, typer.Option(help="Exit 1 below this automatic-merge precision.")] = 0.0,
    min_recall: Annotated[float, typer.Option(help="Exit 1 below this automatic-merge recall.")] = 0.0,
) -> None:
    """Score the matcher against labeled truth: pairwise precision and recall, and recall per planted difference.
    decisions.yml is left out, so "merged automatically" is the matcher's own work."""
    from dataclasses import asdict

    from carryover.evaluate import evaluate
    from carryover.match.cluster import Decisions

    ws = _ws(mapping)
    st = ws.state()
    m = pipeline.match(ws, st, decisions=Decisions())  # the matcher alone: decisions.yml would count people's answers
    st.close()
    ev = evaluate(m.clusters, m.review, truth)
    out = asdict(ev) | {"auto_f1": ev.auto.f1, "reviewed_f1": ev.reviewed.f1}
    (ws.dir / "eval.json").write_text(json.dumps(out, indent=1) + "\n")
    typer.echo(
        f"{_n(ev.records)} contact rows, {_n(ev.people)} people, {_n(ev.people_with_dupes)} with more than one row"
    )
    typer.echo("")
    typer.echo(f"  {'':<26}{'precision':>10}{'recall':>9}{'F1':>8}")
    for label, x in (("merged automatically", ev.auto), ("after the review queue", ev.reviewed)):
        typer.echo(f"  {label:<26}{x.precision:>10.2%}{x.recall:>9.2%}{x.f1:>8.3f}")
    typer.echo(f"\n  review queue: {ev.review_items} pairs, {ev.review_true} of them the same person")
    typer.echo("\n  recall by planted difference (rows whose person ended up in one record):")
    for t, n, j in ev.by_tag:
        typer.echo(f"    {t:<24}{j:>6,} / {n:<6,}{j / n:>8.1%}")
    if ev.false_merges:
        typer.echo(f"\n  {len(ev.false_merges)} records merge different people:")
        for g in ev.false_merges[:10]:
            typer.echo(f"    {', '.join(g)}")
    if ev.auto.precision < min_precision or ev.auto.recall < min_recall:
        typer.echo(f"\nBelow the gate (precision >= {min_precision}, recall >= {min_recall}).", err=True)
        raise typer.Exit(1)


@app.command()
def review(
    mapping: MappingOpt = Path("mapping.yml"),
    port: Annotated[int, typer.Option(help="Local port for the review page.")] = 8642,
) -> None:
    """Open the review queue in a local page. Each decision is saved to decisions.yml as you make it."""
    from carryover.review import serve

    ws = _ws(mapping)
    serve(ws, port)


@app.command()
def site(
    mapping: MappingOpt = Path("mapping.yml"),
    out: Annotated[Path, typer.Option(help="Folder to write the static site to.")] = Path("_site"),
    base_url: Annotated[str, typer.Option(help="Absolute URL the site is served from (for link previews).")] = "",
) -> None:
    """Build the static report and review pages from the last plan, report and eval."""
    from carryover.site import build

    ws = _ws(mapping)
    build(ws, out, base_url)
    typer.echo(f"Wrote {out}/index.html")


@app.command("hubspot-setup")
def hubspot_setup(mapping: MappingOpt = Path("mapping.yml")) -> None:
    """Create carryover's custom properties in HubSpot (needs HUBSPOT_TOKEN). Safe to run twice."""
    from carryover.targets.hubspot import HubSpotError, HubSpotTarget

    ws = _ws(mapping)
    try:
        tg = HubSpotTarget.from_env("hubspot://", ws.dir)
        made = tg.setup()
    except HubSpotError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from None
    typer.echo("Created: " + ", ".join(made) if made else "All carryover properties already exist.")


@app.command()
def sample(
    out: Annotated[Path, typer.Option(help="Where to write the sample exports.")] = Path("data/sample"),
    seed: Annotated[int | None, typer.Option(help="Random seed (default: the committed sample's).")] = None,
) -> None:
    """Generate the Larkspur Supply sample exports, with labeled truth for eval."""
    from carryover.sample.generate import SEED, generate

    counts = generate(out, seed if seed is not None else SEED)
    for k, v in counts.items():
        typer.echo(f"  {k:<24}{v:>7,}")


if __name__ == "__main__":  # pragma: no cover
    app()
