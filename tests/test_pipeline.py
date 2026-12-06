"""Plan, apply, review decisions and incremental sync, on the small two-CRM fixture (conftest.py)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest

from carryover import pipeline
from carryover import report as rep
from carryover.match.cluster import Decision, Decisions
from carryover.pipeline import Workspace
from carryover.targets.base import TargetError
from carryover.targets.sql import StalePlan
from tests.conftest import B_CONTACTS, write


def run(ws: Workspace, delta: Path | None = None):  # type: ignore[no-untyped-def]
    st = ws.state()
    pipeline.stage_into(ws, st, delta)
    m = pipeline.match(ws, st)
    tg = ws.target()
    return st, m, tg, pipeline.plan(ws, m, tg)


def contact_of(tg, key: str) -> dict:  # type: ignore[no-untyped-def]
    snap = tg.snapshot()
    return snap.records["contacts"][snap.keys[key][1]]


def test_first_plan_creates_one_record_per_person(small: Workspace) -> None:
    st, m, tg, p = run(small)
    assert p.counts()["contacts"]["create"] == 5  # 8 rows, 1 rejected, 2 pairs merged
    assert p.counts()["deals"]["create"] == 3  # one deal rejected for its unmapped stage
    assert {r.key for r in m.rejects} == {"crm_a:4", "crm_a:deal:12"}
    assert sorted(sorted(c) for c in m.clusters if len(c) > 1) == [["crm_a:1", "crm_b:b1"], ["crm_a:2", "crm_b:b2"]]
    # Anne and Mark share an email but not a first name: a person decides.
    assert [(i.score.a, i.score.b) for i in m.review] == [("crm_a:3", "crm_b:b3")]
    assert [o.key for o in p.orphans] == ["crm_a:deal:13"]
    assert p.orphans[0].reason == "crm_a has no person 99 in its export"


def test_apply_then_report_passes_and_a_second_plan_is_empty(small: Workspace) -> None:
    st, m, tg, p = run(small)
    r = tg.apply(p, "run-1")
    assert (r.applied, r.skipped) == (len(p.ops), 0)

    bob = contact_of(tg, "crm_b:b1")
    assert (bob["first_name"], bob["email"]) == ("Robert", "bob.fisher@harborfoods.com")  # crm_a ranks first
    assert bob["additional_emails"] == ["bob.fisher+promo@harborfoods.com"]
    assert contact_of(tg, "crm_b:b2")["last_name"] == "González"  # the accented spelling wins
    assert contact_of(tg, "crm_a:3")["first_name"] == "Anne"  # name_case fixed ANNE

    again = pipeline.plan(small, m, tg)
    assert again.ops == []
    report = rep.build(small, st, m, tg)
    assert report.ok, rep.text(report)
    usd = next(t for t in report.totals if t["currency"] == "USD")
    assert Decimal(usd["source_total"]) == Decimal("13850.00")
    assert Decimal(usd["target_total"]) == Decimal("13750.00")
    assert Decimal(usd["rejected_total"]) == Decimal("100.00")


def test_applying_the_same_plan_twice_does_nothing(small: Workspace) -> None:
    _, _, tg, p = run(small)
    tg.apply(p, "run-1")
    r = tg.apply(p, "run-2")
    assert (r.applied, r.skipped) == (0, len(p.ops))
    assert len(tg.snapshot().records["contacts"]) == 5


def test_a_write_the_database_refuses_rolls_back_and_says_so(small: Workspace) -> None:
    _, _, tg, p = run(small)
    tg.apply(p, "run-1")
    before = tg.snapshot().fingerprint()
    with pytest.raises(TargetError, match="nothing was applied"):
        tg.apply(p, "run-1")  # the run id is taken: the database refuses, and the error says what happened
    assert tg.snapshot().fingerprint() == before


def test_a_plan_made_before_the_target_changed_is_refused(small: Workspace) -> None:
    _, _, tg, p1 = run(small)
    write(
        small.mapping.data_dir,
        "b_contacts.csv",
        "id,name,email,mobile,org,modified\nb9,Ida Moss,ida@moss.co,,Moss,2026-05-01\n",
    )
    _, _, _, p2 = run(small)
    tg.apply(p2, "run-1")
    with pytest.raises(StalePlan):
        tg.apply(p1, "run-2")


def test_review_decisions_merge_and_split_records_already_in_the_target(small: Workspace) -> None:
    _, _, tg, p = run(small)
    tg.apply(p, "run-1")
    anne, mark = contact_of(tg, "crm_a:3"), contact_of(tg, "crm_b:b3")
    assert anne is not mark

    now = dt.datetime(2026, 12, 6, 9, 30)
    Decisions([Decision(a="crm_a:3", b="crm_b:b3", decision="same", by="maya", at=now)]).save(small.decisions_path)
    _, m, tg, p = run(small)
    assert [o.action for o in p.ops if o.entity == "contacts"] == ["merge", "update"]
    tg.apply(p, "run-2")
    snap = tg.snapshot()
    assert snap.keys["crm_a:3"][1] == snap.keys["crm_b:b3"][1]
    assert len(snap.records["contacts"]) == 4
    assert pipeline.plan(small, m, tg).ops == []

    # Changing your mind: "different" splits them again, and the split-off row gets a record of its own.
    Decisions([Decision(a="crm_a:3", b="crm_b:b3", decision="different", by="maya", at=now)]).save(small.decisions_path)
    _, m, tg, p = run(small)
    assert [o.action for o in p.ops if o.entity == "contacts"] == ["create", "update"]
    tg.apply(p, "run-3")
    snap = tg.snapshot()
    assert snap.keys["crm_a:3"][1] != snap.keys["crm_b:b3"][1]
    assert m.review == []  # decided pairs don't come back
    assert rep.build(small, small.state(), m, tg).ok

    # And back again. The target is now as it was before the first merge, but this is a new plan, not that one: it
    # merges, and the split-off record's id (merged away before) is never handed out twice.
    Decisions([Decision(a="crm_a:3", b="crm_b:b3", decision="same", by="maya", at=now)]).save(small.decisions_path)
    _, m, tg, p = run(small)
    assert [o.action for o in p.ops if o.entity == "contacts"] == ["merge", "update"]
    assert tg.apply(p, "run-4").applied == len(p.ops)
    assert len(tg.snapshot().records["contacts"]) == 4
    assert rep.build(small, small.state(), m, tg).ok


def test_a_shared_email_with_different_first_names_waits_for_a_person(small: Workspace) -> None:
    # Without the shared company, Anne and Mark score 6 - 4 = 2: below the review band. They still share a personal
    # email, which can't be on two records, so the pair is queued rather than moved as two people.
    write(
        small.mapping.data_dir,
        "b_contacts.csv",
        B_CONTACTS.replace("anne.park@gmail.com,,Park Dental", "anne.park@gmail.com,,"),
    )
    _, m, _, _ = run(small)
    assert [(i.score.a, i.score.b, i.score.points) for i in m.review] == [("crm_a:3", "crm_b:b3", 2)]


def test_incremental_sync_reads_only_rows_past_the_watermark(small: Workspace, tmp_path: Path) -> None:
    _, _, tg, p = run(small)
    tg.apply(p, "run-1")
    delta = tmp_path / "delta"
    delta.mkdir()
    write(
        delta,
        "b_contacts.csv",
        """
        id,name,email,mobile,org,modified
        b3,Mark Park,anne.park@gmail.com,,Park Dental,2026-02-10 08:00
        b4,Theo Lindqvist,theo@lindqvist.studio,(720) 555-0199,Lindqvist Studio,2026-06-01 08:00
        b5,Ida Moss,ida@moss.co,,Moss Floral,2026-06-02 08:00
        b6,Ida Moss,ida@moss.co,,Moss Floral,2026-06-02 08:00
        """,
    )
    st, m, tg, p = run(small, delta)
    assert st.stagings()[-1]["rows_read"] == {"crm_b.contacts": 3}  # b3 is not newer than the watermark
    assert [(o.action, o.values.get("mobile")) for o in p.ops if o.action == "update"] == [("update", "+17205550199")]
    # b5 and b6 are one sign-up delivered twice: one create.
    assert [o.keys for o in p.ops if o.action == "create"] == [["crm_b:b5", "crm_b:b6"]]
    tg.apply(p, "run-2")
    _, _, tg, p = run(small, delta)
    assert p.ops == []
    # Re-staging the older full export must not undo the newer rows.
    st, _, tg, p = run(small)
    assert p.ops == []
    assert st.stagings()[-1]["kind"] == "full"


def test_the_watermark_never_drops_a_new_row_or_freezes(small: Workspace, tmp_path: Path) -> None:
    _, _, tg, p = run(small)
    tg.apply(p, "run-1")
    delta = tmp_path / "delta"
    delta.mkdir()
    # crm_b's watermark is 2026-04-01 08:00 (b1). b7 has the same minute, b8 is older: both are new rows. b9's date is
    # a typo far in the future.
    write(
        delta,
        "b_contacts.csv",
        """
        id,name,email,mobile,org,modified
        b7,Lena Ortiz,lena@ortiz.co,,Ortiz Tile,2026-04-01 08:00
        b8,Sam Reyes,sam@reyesbuild.com,,Reyes Build,2026-03-20 08:00
        b9,Noor Haddad,noor@haddad.io,,Haddad,2099-01-01 08:00
        """,
    )
    st, _, tg, p = run(small, delta)
    assert st.stagings()[-1]["rows_read"] == {"crm_b.contacts": 3}
    assert sorted(k for o in p.ops if o.action == "create" for k in o.keys) == ["crm_b:b7", "crm_b:b8", "crm_b:b9"]
    assert st.watermarks()["crm_b.contacts"] == dt.datetime(2026, 4, 1, 8, 0)  # 2099 is listed, not used
    assert any(i.key == "crm_b:b9" and "future" in i.reason for i in st.issues())
    tg.apply(p, "run-2")

    # The next delta has a new row, and b9 again with its date (and company) corrected: the correction replaces it.
    write(
        delta,
        "b_contacts.csv",
        """
        id,name,email,mobile,org,modified
        b9,Noor Haddad,noor@haddad.io,,Haddad Design,2026-07-01 08:30
        b10,Ada Kim,ada@kim.dev,,Kim Labs,2026-07-01 09:00
        """,
    )
    st, _, _, p = run(small, delta)
    assert [o.keys for o in p.ops if o.action == "create"] == [["crm_b:b10"]]
    assert [o.values.get("company") for o in p.ops if o.action == "update"] == ["Haddad Design"]
    assert not any(i.key == "crm_b:b9" for i in st.issues())  # issues follow the stored version of the row
