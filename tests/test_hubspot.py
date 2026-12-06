"""The HubSpot adapter against the test double: setup, upserts by carryover_id, associations, merges, retries and
the one-contact-per-email rule. No portal is involved."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import httpx
import pytest

from carryover import pipeline
from carryover import report as rep
from carryover.match.cluster import Decision, Decisions
from carryover.pipeline import Workspace
from carryover.targets.hubspot import HubSpotError, HubSpotTarget
from tests.hubspot_double import HubSpotDouble

FIXTURES = Path(__file__).parent / "fixtures" / "hubspot"
STAGES = {"Qualified": "qualifiedtobuy", "Closed": "closedwon"}


@pytest.fixture
def hs() -> HubSpotDouble:
    return HubSpotDouble()


def target(ws: Workspace, hs: HubSpotDouble) -> HubSpotTarget:
    return HubSpotTarget("pat-test", ws.dir, STAGES, transport=hs.transport(), base_url="https://hubspot.test", pause=0)


def plan(ws: Workspace, tg: HubSpotTarget):  # type: ignore[no-untyped-def]
    st = ws.state()
    pipeline.stage_into(ws, st)
    m = pipeline.match(ws, st)
    return m, pipeline.plan(ws, m, tg)


def same(ws: Workspace, a: str, b: str) -> None:
    Decisions([Decision(a=a, b=b, decision="same", by="test", at=dt.datetime(2026, 12, 6))]).save(ws.decisions_path)


def test_setup_creates_the_properties_once(small: Workspace, hs: HubSpotDouble) -> None:
    tg = target(small, hs)
    made = tg.setup()
    assert "contacts.carryover_id" in made and "deals.carryover_contact" in made
    assert hs.properties["contacts"]["carryover_id"]["hasUniqueValue"] is True
    assert tg.setup() == []


def test_shared_email_stops_before_anything_is_written(small: Workspace, hs: HubSpotDouble) -> None:
    tg = target(small, hs)
    tg.setup()
    _, p = plan(small, tg)
    with pytest.raises(HubSpotError, match="anne.park@gmail.com"):
        tg.apply(p, "run-1")
    assert hs.objects["contacts"] == {}


def test_upsert_associate_and_rerun(small: Workspace, hs: HubSpotDouble) -> None:
    tg = target(small, hs)
    tg.setup()
    same(small, "crm_a:3", "crm_b:b3")
    m, p = plan(small, tg)
    r = tg.apply(p, "run-1")
    assert r.applied == len(p.ops)
    assert len(hs.objects["contacts"]) == 4 and len(hs.objects["deals"]) == 3

    for req in hs.requests:
        if req.url.path.endswith("/batch/upsert"):
            assert all(i["idProperty"] == "carryover_id" for i in json.loads(req.content)["inputs"])

    bob = next(o for o in hs.objects["contacts"].values() if o.get("email") == "bob.fisher@harborfoods.com")
    assert (bob["firstname"], bob["carryover_keys"]) == ("Robert", "crm_a:1;crm_b:b1")
    won = next(o for o in hs.objects["deals"].values() if o["dealname"] == "Harbor Foods - annual supply")
    assert (won["amount"], won["dealstage"]) == ("12400.00", "closedwon")
    bob_id = next(k for k, o in hs.objects["contacts"].items() if o is bob)
    won_id = next(k for k, o in hs.objects["deals"].items() if o is won)
    assert (won_id, bob_id) in hs.associations

    # Read back, nothing to do; the same plan again is skipped from the ledger.
    assert pipeline.plan(small, m, tg).ops == []
    assert tg.apply(p, "run-2").skipped == len(p.ops)
    # The report checks only what HubSpot holds (no notes, owners or created dates), and passes.
    report = rep.build(small, small.state(), m, tg)
    assert report.ok, rep.text(report)


def test_an_email_already_in_the_portal_stops_before_anything_is_written(small: Workspace, hs: HubSpotDouble) -> None:
    tg = target(small, hs)
    tg.setup()
    hs.objects["contacts"]["400"] = {"email": "maria@quarrybakery.com", "firstname": "Maria"}  # made by hand in HubSpot
    same(small, "crm_a:3", "crm_b:b3")
    _, p = plan(small, tg)
    with pytest.raises(HubSpotError, match=r"maria@quarrybakery.com: HubSpot contact 400"):
        tg.apply(p, "run-1")
    assert list(hs.objects["contacts"]) == ["400"]
    assert not any(r.url.path.endswith("/batch/upsert") for r in hs.requests)


def test_a_partly_failed_batch_logs_only_what_hubspot_wrote(small: Workspace, hs: HubSpotDouble) -> None:
    tg = target(small, hs)
    tg.setup()
    same(small, "crm_a:3", "crm_b:b3")
    _, p = plan(small, tg)
    hs.reject = lambda i: "Property values were not valid" if i["properties"].get("lastname") == "Lindqvist" else None
    with pytest.raises(
        HubSpotError, match=r"HubSpot wrote 3 of 4 contacts in a batch \(Property values were not valid\)"
    ):
        tg.apply(p, "run-1")
    assert len(hs.objects["contacts"]) == 3 and hs.objects["deals"] == {}
    multi = next(r for r in hs.responses if r.status_code == 207).json()
    assert set(multi) == set(json.loads((FIXTURES / "batch_upsert_multistatus.json").read_text()))
    hs.reject = None
    r = tg.apply(p, "run-2")  # retries Theo and the deals, nothing twice
    assert (r.applied, r.skipped) == (4, 3)
    assert (len(hs.objects["contacts"]), len(hs.objects["deals"])) == (4, 3)


def test_a_merge_uses_hubspots_merge_endpoint(small: Workspace, hs: HubSpotDouble) -> None:
    data = small.mapping.data_dir
    rows = (data / "a_contacts.csv").read_text()
    # Theo is in crm_a under a personal address and no shared company yet: two records at first.
    (data / "a_contacts.csv").write_text(
        rows + "5,Theo,Lindqvist,theo.lindqvist@gmail.com,,Freelance,2026-03-05 10:00\n"
    )
    tg = target(small, hs)
    tg.setup()
    same(small, "crm_a:3", "crm_b:b3")
    _, p = plan(small, tg)
    tg.apply(p, "run-1")
    assert len(hs.objects["contacts"]) == 5

    # The next export has his studio as the company: now the two records are one person.
    (data / "a_contacts.csv").write_text(
        rows + "5,Theo,Lindqvist,theo.lindqvist@gmail.com,,Lindqvist Studio,2026-06-01 10:00\n"
    )
    _, p = plan(small, tg)
    assert [o.action for o in p.ops if o.entity == "contacts"] == ["merge", "update"]
    tg.apply(p, "run-2")
    assert len(hs.merges) == 1 and len(hs.objects["contacts"]) == 4
    theo = next(o for o in hs.objects["contacts"].values() if o.get("lastname") == "Lindqvist")
    assert theo["carryover_keys"] == "crm_a:5;crm_b:b4"
    assert "theo" in theo["carryover_additional_emails"]
    assert plan(small, tg)[1].ops == []


def test_rate_limits_and_a_retried_batch_never_duplicate(small: Workspace, hs: HubSpotDouble) -> None:
    tg = target(small, hs)
    tg.setup()
    same(small, "crm_a:3", "crm_b:b3")
    _, p = plan(small, tg)
    limited = json.loads((FIXTURES / "rate_limited.json").read_text())
    calls = {"n": 0}

    def flaky(req: httpx.Request) -> httpx.Response | None:
        if req.url.path.endswith("/batch/upsert"):
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(429, json=limited)
            if calls["n"] == 3:  # the deals batch: the connection drops after contacts went in
                raise httpx.ConnectError("connection reset")
        return None

    hs.fail = flaky
    with pytest.raises(httpx.ConnectError):
        tg.apply(p, "run-1")
    assert len(hs.objects["contacts"]) == 4 and hs.objects["deals"] == {}
    hs.fail = None
    r = tg.apply(p, "run-2")  # resumes: contacts are in the ledger, only the deals go
    assert (r.applied, len(hs.objects["contacts"]), len(hs.objects["deals"])) == (3, 4, 3)


def test_list_paging_follows_the_documented_shape(small: Workspace) -> None:
    page = json.loads((FIXTURES / "list_page.json").read_text())
    last = {"results": [], "paging": {}}

    def handler(req: httpx.Request) -> httpx.Response:
        first_contacts_page = req.url.path.endswith("/contacts") and "after=" not in str(req.url)
        return httpx.Response(200, json=page if first_contacts_page else last)

    tg = HubSpotTarget("t", small.dir, transport=httpx.MockTransport(handler), base_url="https://hubspot.test")
    st = tg.snapshot()
    rid = "ct_0a1b2c3d4e5f"
    assert st.records["contacts"][rid]["lifecycle_stage"] == "Sales Qualified Lead"
    assert st.keys["crm_b:b1"] == ("contacts", rid)
    assert len(st.records["contacts"]) == 1  # contact 513 wasn't created by carryover
