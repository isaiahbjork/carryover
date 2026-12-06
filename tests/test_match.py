from __future__ import annotations

import datetime as dt

from carryover.config import Matching, Survivorship
from carryover.match.cluster import Decision, Decisions, cluster
from carryover.match.keys import company_key, email_key, is_role
from carryover.match.names import compare_first, compare_last
from carryover.match.score import build_index, candidate_pairs, score, score_all
from carryover.stage import Record
from carryover.survive import survive

CFG = Matching()


def rec(
    key: str,
    first: str = "",
    last: str = "",
    email: str | None = None,
    mobile: str | None = None,
    company: str | None = None,
    **more: object,
) -> Record:
    values = {"first_name": first, "last_name": last, "email": email, "mobile": mobile, "company": company, **more}
    updated = more.get("updated_at")
    return Record(
        key, key.split(":")[0], "contacts", values, {}, {}, updated if isinstance(updated, dt.datetime) else None
    )


def test_keys() -> None:
    assert email_key("Jane.Doe+webinar@GMail.com") == "janedoe@gmail.com"
    assert email_key("jane.doe+x@harbor.com") == "jane.doe@harbor.com"  # dots matter outside Gmail
    assert is_role("purchasing@harbor.com") and not is_role("pat@harbor.com")
    assert company_key("Romero Salon & Spa, Inc.") == company_key("romero salon and spa") == "romero salon and spa"


def test_names() -> None:
    assert compare_first("Bill", "William") == "nickname"
    assert compare_first("Jhon", "John") == "typo"
    assert compare_first("Mary", "Mark") == "different"  # two real names a letter apart are two people
    assert compare_first("José", "jose") == "same"
    assert compare_first("J", "John") == "initial"
    assert compare_last("Armstrogn", "Armstrong") == "typo"
    assert compare_last("Johnson", "Johansson") == "typo"


def pair(a: Record, b: Record):  # type: ignore[no-untyped-def]
    idx = build_index([a, b])
    return score(idx.views[a.key], idx.views[b.key], idx, CFG)


def test_same_email_and_nickname_merges_with_reasons() -> None:
    s = pair(
        rec("hs:1", "Robert", "Fisher", "bob@harbor.com", company="Harbor Foods"),
        rec("pd:1", "Bob", "Fisher", "Bob+promo@harbor.com", company="Harbor Foods LLC"),
    )
    assert s.decision == "merge"
    assert s.reasons == [
        "same email once normalized (bob@harbor.com / Bob+promo@harbor.com) (+6)",
        "same name, nickname (Robert / Bob) (+4)",
        "same company (+3)",
    ]


def test_shared_mailbox_alone_is_not_one_person() -> None:
    s = pair(
        rec("hs:1", "Ana", "Ruiz", "orders@harbor.com", company="Harbor"),
        rec("hs:2", "Luis", "Ortiz", "orders@harbor.com", company="Harbor"),
    )
    assert s.decision == "apart" and s.conflict


def test_name_and_company_merge_but_name_alone_does_not() -> None:
    assert (
        pair(
            rec("a:1", "Grace", "Okafor", company="Cedar Dental"),
            rec("b:1", "Grace", "Okafor", company="Cedar Dental Group"),
        ).decision
        == "merge"
    )
    assert (
        pair(
            rec("a:1", "Grace", "Okafor", company="Cedar Dental"),
            rec("b:1", "Grace", "Okafor", company="Ironwood Hotels"),
        ).decision
        == "apart"
    )


def test_swapped_names_are_one_person() -> None:
    s = pair(rec("a:1", "Elizabeth", "Davis", "ed@pine.com"), rec("b:1", "Davis", "Liz", "ed@pine.com"))
    assert not s.conflict and s.decision == "merge"


def test_switchboard_numbers_count_for_little() -> None:
    line = "+13035550100"
    people = [rec(f"pd:{i}", f, "Kim", mobile=line) for i, f in enumerate(["Ana", "Ben", "Cal"])]
    a, b = rec("hs:1", "Dana", "Ward", mobile=line), rec("pd:9", "Dana", "Ward", mobile=line)
    idx = build_index([*people, a, b])
    s = score(idx.views["hs:1"], idx.views["pd:9"], idx, CFG)
    assert "shared line +13035550100 (4 people use it) (+1)" in s.reasons
    assert (s.points, s.decision) == (5, "review")  # a name plus a switchboard: a person looks


def test_a_chain_never_joins_two_different_first_names() -> None:
    # Mary = M. by email, M. = Mark by phone: merging both would put Mary and Mark in one record.
    recs = [
        rec("a:1", "Mary", "Stone", "m.stone@quarry.com", company="Quarry"),
        rec("b:1", "M", "Stone", "m.stone@quarry.com", "+13035550111", company="Quarry"),
        rec("c:1", "Mark", "Stone", None, "+13035550111", company="Quarry"),
    ]
    idx = build_index(recs)
    scores = score_all(idx, CFG, candidate_pairs(idx, CFG))
    clusters, review = cluster(idx, scores, Decisions())
    assert not any({"a:1", "c:1"} <= set(c) for c in clusters)
    assert any("first names differ" in i.why for i in review)


def test_decisions_override_scores() -> None:
    recs = [
        rec("a:1", "Grace", "Okafor", company="Cedar Dental"),
        rec("b:1", "Grace", "Okafor", company="Cedar Dental"),
    ]
    idx = build_index(recs)
    scores = score_all(idx, CFG, candidate_pairs(idx, CFG))
    at = dt.datetime(2026, 12, 6)
    apart, _ = cluster(idx, scores, Decisions([Decision(a="a:1", b="b:1", decision="different", by="t", at=at)]))
    assert len(apart) == 2
    recs = [rec("a:1", "Grace", "Okafor", "g@cedar.com"), rec("b:1", "Gee", "Okafor-Lee", "go@ironwood.com")]
    idx = build_index(recs)
    joined, _ = cluster(idx, [], Decisions([Decision(a="a:1", b="b:1", decision="same", by="t", at=at)]))
    assert joined == [["a:1", "b:1"]]


def test_survivorship_rules_and_nothing_lost() -> None:
    old, new = dt.datetime(2025, 1, 1), dt.datetime(2026, 1, 1)
    recs = [
        rec("pd:1", "Jose", "Ruiz", "jose@pine.com", "+13035550101", title="Buyer", updated_at=old, created_at=old),
        rec("hs:1", "José", "Ruiz", "jr@gmail.com", "+17205550102", title="Owner", updated_at=new, created_at=new),
    ]
    g = survive(
        recs,
        Survivorship(
            source_priority=["pd", "hs"], fields={"first_name": "priority", "email": "priority", "created_at": "oldest"}
        ),
    )
    assert g.values["first_name"] == "José"  # priority picks pd's Jose, and the accented spelling of it wins
    assert g.provenance["first_name"] == "hs:1"
    assert (g.values["email"], g.values["additional_emails"]) == ("jose@pine.com", ["jr@gmail.com"])
    assert (g.values["title"], g.values["mobile"]) == ("Owner", "+17205550102")  # newest
    assert g.values["additional_phones"] == ["+13035550101"]
    assert g.values["created_at"] == old


def test_lifecycle_only_moves_forward() -> None:
    from carryover.config import Furthest

    old, new = dt.datetime(2025, 1, 1), dt.datetime(2026, 1, 1)
    recs = [
        rec("pd:1", "Ann", "Lee", lifecycle_stage="Customer", updated_at=old),
        rec("hs:1", "Ann", "Lee", lifecycle_stage="Lead", updated_at=new),
    ]
    rules = Survivorship(
        source_priority=["pd", "hs"], fields={"lifecycle_stage": Furthest(furthest=["Lead", "Customer"])}
    )
    assert survive(recs, rules).values["lifecycle_stage"] == "Customer"


def test_a_same_decision_also_covers_the_rest_of_the_record() -> None:
    # Rebecca has two rows; a reviewer says one of them and "Beky" are one person. The other Rebecca row follows.
    recs = [
        rec("a:1", "Rebecca", "Smith", "rsmith@marigold.com", "+13035550140", company="Marigold"),
        rec("a:2", "Rebecca", "Smith", None, "+13035550140", company="Marigold"),
        rec("b:1", "Beky", "Smith", "rsmith@marigold.com", company="Marigold"),
    ]
    idx = build_index(recs)
    scores = score_all(idx, CFG, candidate_pairs(idx, CFG))
    decision = Decision(a="a:1", b="b:1", decision="same", by="t", at=dt.datetime(2026, 12, 6))
    clusters, review = cluster(idx, scores, Decisions([decision]))
    assert clusters == [["a:1", "a:2", "b:1"]] and review == []


def test_swapped_with_a_typo_is_still_one_person() -> None:
    s = pair(rec("a:1", "Jimmy", "Kapoor", "james@westfield.com"), rec("b:1", "Kapooor", "Jim", "james@westfield.com"))
    assert not s.conflict and s.decision == "merge"
