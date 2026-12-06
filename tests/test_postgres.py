"""The same migration against Postgres. Runs when CARRYOVER_TEST_POSTGRES is set (CI starts a Postgres service)."""

from __future__ import annotations

import os

import pytest

from carryover import pipeline
from carryover import report as rep
from carryover.pipeline import Workspace

URL = os.environ.get("CARRYOVER_TEST_POSTGRES")
pytestmark = pytest.mark.skipif(not URL, reason="set CARRYOVER_TEST_POSTGRES to a Postgres URL to run")


@pytest.fixture
def pg(small: Workspace) -> Workspace:
    import psycopg

    with psycopg.connect(str(URL), autocommit=True) as con:
        con.execute("DROP SCHEMA public CASCADE")
        con.execute("CREATE SCHEMA public")
    small.mapping.target = str(URL)
    return small


def test_plan_apply_report_on_postgres(pg: Workspace) -> None:
    st = pg.state()
    pipeline.stage_into(pg, st)
    m = pipeline.match(pg, st)
    tg = pg.target()
    p = pipeline.plan(pg, m, tg)
    r = tg.apply(p, "run-1")
    assert r.applied == len(p.ops)
    assert tg.apply(p, "run-2").skipped == len(p.ops)
    assert pipeline.plan(pg, m, tg).ops == []
    report = rep.build(pg, st, m, tg)
    assert report.ok, rep.text(report)
    snap = tg.snapshot()
    deal = snap.records["deals"][snap.keys["crm_a:deal:10"][1]]
    assert str(deal["amount"]) == "12400.00"
    assert deal["contact_id"] == snap.keys["crm_b:b1"][1]
    tg.close()
