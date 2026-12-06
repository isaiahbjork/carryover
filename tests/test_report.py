"""The reconciliation checks fail when they should: the target is tampered with after a clean apply, one way per case,
and the check that guards against that tampering has to catch it. Also `report --check` exits 1, and `eval` scores
the matcher alone."""

from __future__ import annotations

import csv
import datetime as dt
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from carryover import pipeline
from carryover import report as rep
from carryover.cli import app
from carryover.match.cluster import Decision, Decisions
from carryover.pipeline import Workspace
from carryover.targets.sql import SqlTarget
from tests.conftest import A_DEALS, write


def applied(ws: Workspace) -> SqlTarget:
    st = ws.state()
    pipeline.stage_into(ws, st)
    m = pipeline.match(ws, st)
    tg = ws.target()
    assert isinstance(tg, SqlTarget)
    tg.apply(pipeline.plan(ws, m, tg), "run-1")
    assert rep.build(ws, st, m, tg).ok
    return tg


def failing(ws: Workspace, tg: SqlTarget) -> set[str]:
    st = ws.state()
    return {c.name for c in rep.build(ws, st, pipeline.match(ws, st), tg).checks if not c.ok}


def rid(tg: SqlTarget, key: str) -> str:
    return tg.snapshot().keys[key][1]


AGAIN = "A second run changes nothing"  # a fresh plan would put the sources' values back
TAMPERS = {
    "a contact deleted": (
        "DELETE FROM contacts WHERE id = '{theo}'",
        {"Every source row is accounted for", "Record counts match", AGAIN},
    ),
    "a contact added": (
        "INSERT INTO contacts (id, first_name, email) VALUES ('ct_extra', 'Extra', 'extra@x.co')",
        {"Record counts match"},  # nothing is ever deleted, so a fresh plan leaves the extra record alone
    ),
    "an amount off by a cent": (
        "UPDATE deals SET amount = amount + 0.01 WHERE id = '{won}'",
        {"Deal totals tie out", AGAIN},
    ),
    "a currency changed": ("UPDATE deals SET currency = 'CAD' WHERE id = '{won}'", {"Deal totals tie out", AGAIN}),
    "a merged field blanked": (
        "UPDATE contacts SET company = NULL WHERE id = '{bob}'",
        {"No value lost in a merge", AGAIN},
    ),
    "an additional email dropped": (
        "UPDATE contacts SET additional_emails = '[]' WHERE id = '{bob}'",
        {"No value lost in a merge", AGAIN},
    ),
    "an email on two contacts": (
        # Theo's own address moves to his additional emails, so only the double is wrong.
        "UPDATE contacts SET email = 'bob.fisher@harborfoods.com', additional_emails = '[\"theo@lindqvist.studio\"]'"
        " WHERE id = '{theo}'",
        {"No unexplained doubles", AGAIN},
    ),
    "a third contact on a shared email": (
        # Anne and Mark share anne.park@gmail.com and wait in the review queue; a third record on it is not explained.
        "INSERT INTO contacts (id, first_name, email) VALUES ('ct_third', 'Ann', 'anne.park@gmail.com')",
        {"No unexplained doubles", "Record counts match"},
    ),
    "a deal unlinked": ("UPDATE deals SET contact_id = NULL WHERE id = '{won}'", {"Links survive the move", AGAIN}),
}


@pytest.mark.parametrize("case", TAMPERS)
def test_each_check_fails_on_the_tampering_it_guards_against(small: Workspace, case: str) -> None:
    tg = applied(small)
    sql, expected = TAMPERS[case]
    ids = {"theo": rid(tg, "crm_b:b4"), "bob": rid(tg, "crm_a:1"), "won": rid(tg, "crm_a:deal:10")}
    tg.q(sql.format(**ids))
    assert failing(small, tg) == expected


@pytest.mark.parametrize("raw", ["12.400,00", "12.400"])
def test_an_amount_that_cant_be_read_fails_the_tie_out(small: Workspace, raw: str) -> None:
    # A European-format amount read as 12.40 would tie out (both sides would sum 12.40). It's refused instead, and the
    # tie-out fails because that money is in neither total.
    write(small.mapping.data_dir, "a_deals.csv", A_DEALS.replace('"$12,400.00"', f'"{raw}"'))
    st = small.state()
    pipeline.stage_into(small, st)
    m = pipeline.match(small, st)
    tg = small.target()
    tg.apply(pipeline.plan(small, m, tg), "run-1")
    tie = next(c for c in rep.build(small, st, m, tg).checks if c.name == "Deal totals tie out")
    assert not tie.ok
    assert tie.failures[:2] == [
        "1 deal amounts could not be read, so they are in neither total",
        f"crm_a:deal:10: '{raw}' could not be read",
    ]


def test_report_check_exits_1_when_a_check_fails(small: Workspace) -> None:
    runner, m = CliRunner(), str(small.root / "mapping.yml")
    assert runner.invoke(app, ["plan", "-m", m]).exit_code == 0
    first, second = runner.invoke(app, ["apply", "-m", m]), runner.invoke(app, ["apply", "-m", m])
    assert (first.exit_code, second.exit_code) == (0, 0), second.output  # two applies in the same second
    assert "already applied" in second.output
    assert runner.invoke(app, ["report", "-m", m, "--check"]).exit_code == 0

    tg = small.target()
    assert isinstance(tg, SqlTarget)
    tg.q("UPDATE deals SET amount = amount + 1")
    tg.close()
    r = runner.invoke(app, ["report", "-m", m, "--check"])
    assert r.exit_code == 1 and "FAIL  Deal totals tie out" in r.output


def test_eval_scores_the_matcher_without_the_review_decisions(small: Workspace, tmp_path: Path) -> None:
    truth = tmp_path / "truth.csv"
    people = {"crm_a:1": "p1", "crm_b:b1": "p1", "crm_a:2": "p2", "crm_b:b2": "p2", "crm_a:3": "p3", "crm_b:b3": "p4"}
    with truth.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["source", "source_id", "person_id", "planted"])
        for k, p in (people | {"crm_a:4": "p5", "crm_b:b4": "p6"}).items():
            w.writerow([*k.split(":"), p, ""])
    runner, m = CliRunner(), str(small.root / "mapping.yml")
    assert runner.invoke(app, ["plan", "-m", m]).exit_code == 0

    def auto() -> dict[str, float]:
        assert runner.invoke(app, ["eval", "-m", m, "--truth", str(truth)]).exit_code == 0
        return json.loads((small.dir / "eval.json").read_text())["auto"]

    before = auto()
    # A person says Anne and Mark are one person (truth says two). That's the reviewer's call, not the matcher's.
    Decisions([Decision(a="crm_a:3", b="crm_b:b3", decision="same", by="t", at=dt.datetime(2026, 12, 6))]).save(
        small.decisions_path
    )
    assert auto() == before == {**before, "precision": 1.0}
