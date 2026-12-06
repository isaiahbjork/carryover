"""The whole sample migration, as the README describes it: a full load, the day-2 sync, the report and the eval."""

from __future__ import annotations

import filecmp
import shutil
from pathlib import Path

import pytest

from carryover import pipeline
from carryover import report as rep
from carryover.evaluate import evaluate
from carryover.pipeline import Workspace
from carryover.sample.generate import generate

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def ws(tmp_path_factory: pytest.TempPathFactory) -> Workspace:
    root = tmp_path_factory.mktemp("sample")
    shutil.copy(ROOT / "mapping.yml", root / "mapping.yml")
    shutil.copytree(ROOT / "data", root / "data")
    return Workspace.open(root / "mapping.yml")


def test_committed_sample_is_what_the_generator_makes(tmp_path: Path) -> None:
    generate(tmp_path)
    committed = ROOT / "data" / "sample"
    for f in committed.rglob("*.csv"):
        assert filecmp.cmp(f, tmp_path / f.relative_to(committed), shallow=False), f"{f} differs; run carryover sample"
    assert (committed / "PLANTED.md").read_text() == (tmp_path / "PLANTED.md").read_text()


def test_full_load_then_day2_sync(ws: Workspace) -> None:
    st = ws.state()
    pipeline.stage_into(ws, st)
    m = pipeline.match(ws, st)
    tg = ws.target()
    p = pipeline.plan(ws, m, tg)
    tg.apply(p, "day-1")

    ev = evaluate(m.clusters, m.review, ROOT / "data" / "sample" / "truth.csv")
    assert ev.auto.precision >= 0.995 and ev.auto.recall >= 0.96
    assert ev.reviewed.recall >= 0.985

    pipeline.stage_into(ws, st, ws.mapping.data_dir / "day2")
    m = pipeline.match(ws, st)
    p = pipeline.plan(ws, m, tg)
    counts = p.counts()
    assert counts["contacts"]["create"] == 30  # 40 sign-ups: 3 sent twice by a webhook, 10 already known to sales
    assert counts["deals"]["update"] == 30
    tg.apply(p, "day-2")

    r = rep.build(ws, st, m, tg)
    assert r.ok, rep.text(r)
    assert pipeline.plan(ws, m, tg).ops == []
