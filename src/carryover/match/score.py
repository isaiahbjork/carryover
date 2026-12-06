"""Candidate pairs and their scores.

Blocking: two contact records are compared only if they share a key (an email, a phone number, a name, or a company
plus part of a name). Scoring: each kind of evidence adds or removes points, and each one adds a line to the
pair's reasons, so a reviewer sees exactly why two records were or weren't merged. The weights live in mapping.yml.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from itertools import combinations
from typing import Literal

from rapidfuzz import fuzz

from carryover.config import Matching
from carryover.match import keys as K
from carryover.match.names import canon, compare_first, compare_last, first_key, last_key
from carryover.stage import Record

Decision = Literal["merge", "review", "apart"]


@dataclass(slots=True)
class View:
    """A contact record with its match keys worked out once."""

    rec: Record
    first: str
    last: str
    email: str | None
    email_key: str | None
    role: bool
    phones: tuple[str, ...]
    company: str | None
    company_key: str | None


def view(r: Record) -> View:
    v = r.values
    email = v.get("email")
    phones = tuple(dict.fromkeys(p for p in (K.phone_key(v.get("phone")), K.phone_key(v.get("mobile"))) if p))
    return View(
        r,
        v.get("first_name") or "",
        v.get("last_name") or "",
        email,
        K.email_key(email),
        K.is_role(email),
        phones,
        v.get("company"),
        K.company_key(v.get("company")),
    )


@dataclass(slots=True)
class Score:
    a: str
    b: str
    points: float
    reasons: list[str] = field(default_factory=list)
    conflict: bool = False  # the names say these are two people: never merged without a person deciding
    decision: Decision = "apart"


@dataclass
class Index:
    """Everything scoring needs to know about the whole set: which phones are switchboards, and the blocks."""

    views: dict[str, View]
    line_names: dict[str, int]  # phone -> how many different names use it
    skipped_blocks: list[tuple[str, int]] = field(default_factory=list)


def block_keys(v: View) -> set[str]:
    ks: set[str] = set()
    if v.email_key:
        ks.add("e:" + v.email_key)
    for p in v.phones:
        ks.add("p:" + p)
    fk, lk = first_key(v.first), last_key(v.last)
    if fk and lk:
        for c in canon(fk):
            ks.add(f"n:{c}|{lk}")
        ks.add("s:" + "|".join(sorted((fk, lk))))  # finds first/last swapped
    if v.company_key:
        if lk:
            ks.add(f"c:{v.company_key}|{lk[:3]}")  # same company, first name typed differently
        if fk:
            for c in canon(fk):
                ks.add(f"c:{v.company_key}|{c}")  # same company, surname typed differently or changed
    return ks


def build_index(records: list[Record]) -> Index:
    views = {r.key: view(r) for r in records}
    names: dict[str, set[str]] = defaultdict(set)
    for v in views.values():
        for p in v.phones:
            names[p].add(f"{first_key(v.first)[:1]}|{last_key(v.last)}")
    return Index(views, {p: len(n) for p, n in names.items()})


def candidate_pairs(idx: Index, cfg: Matching, only: set[str] | None = None) -> set[tuple[str, str]]:
    """Pairs that share a block. With `only`, just the pairs that touch those keys (an incremental run)."""
    blocks: dict[str, list[str]] = defaultdict(list)
    for key, v in idx.views.items():
        for b in block_keys(v):
            blocks[b].append(key)
    pairs: set[tuple[str, str]] = set()
    idx.skipped_blocks = []
    for b, members in blocks.items():
        if len(members) < 2:
            continue
        if len(members) > cfg.max_block:
            idx.skipped_blocks.append((b, len(members)))
            continue
        if only is not None and not any(m in only for m in members):
            continue
        for x, y in combinations(sorted(members), 2):
            if only is None or x in only or y in only:
                pairs.add((x, y))
    return pairs


def _swapped(a: View, b: View) -> bool:
    """One of them typed last name first: 'Elizabeth Davis' and 'Davis Liz', or 'Jimmy Kapoor' and 'Kapooor Jim'."""
    return any(
        compare_first(x.first, y.last) in ("same", "nickname", "typo")
        and compare_last(x.last, y.first) in ("same", "typo")
        for x, y in ((a, b), (b, a))
    )


def names_conflict(a: View, b: View) -> bool:
    return compare_first(a.first, b.first) == "different" and not _swapped(a, b)


def score(a: View, b: View, idx: Index, cfg: Matching) -> Score:
    p = cfg.points
    s = Score(a.rec.key, b.rec.key, 0)

    def add(pts: float, why: str) -> None:
        s.points += pts
        s.reasons.append(f"{why} ({pts:+g})" if pts else why)

    if a.email_key and a.email_key == b.email_key:
        if a.role:
            add(p.shared_mailbox, f"shared mailbox {a.email}")
        else:
            add(p.email, "same email" if a.email == b.email else f"same email once normalized ({a.email} / {b.email})")

    shared = [ph for ph in a.phones if ph in b.phones]
    if shared:
        ph = shared[0]
        n = idx.line_names.get(ph, 0)
        if n >= cfg.shared_line_names:
            add(p.shared_line, f"shared line {ph} ({n} people use it)")
        else:
            add(p.phone, f"same phone {ph}")

    fm, lm = compare_first(a.first, b.first), compare_last(a.last, b.last)
    an, bn = f"{a.first} {a.last}".strip(), f"{b.first} {b.last}".strip()
    swapped = fm not in ("same", "nickname") and _swapped(a, b)
    if swapped:
        add(p.name_close, f"same name, first and last swapped ({an} / {bn})")
    elif fm == "missing" or lm == "missing":
        pass
    elif fm == "different":
        s.conflict = True
        add(p.name_conflict, f"different first names ({a.first} / {b.first})")
    elif lm == "different":
        add(p.surname_differs, f"surname differs ({an} / {bn})")
    elif fm == "same" and lm == "same":
        add(p.name, "same name")
    elif fm == "nickname" and lm == "same":
        add(p.name, f"same name, nickname ({a.first} / {b.first})")
    else:
        add(p.name_close, f"name nearly the same ({an} / {bn})")

    if a.company_key and b.company_key:
        if a.company_key == b.company_key:
            add(p.company, "same company")
        elif fuzz.token_set_ratio(a.company_key, b.company_key) >= 90:
            add(p.company_close, f"similar company ({a.company} / {b.company})")
        else:
            add(0, f"different company ({a.company} / {b.company})")

    # Two records with one personal email can't both move (the report counts it as a double, and HubSpot allows one
    # contact per email), so a pair that shares one goes to a person even when clashing first names sink its points.
    same_email = bool(a.email_key) and a.email_key == b.email_key and not a.role
    if s.points >= cfg.merge_at and not s.conflict:
        s.decision = "merge"
    elif s.points >= cfg.review_at or (s.conflict and same_email):
        s.decision = "review"
    return s


def score_all(idx: Index, cfg: Matching, pairs: set[tuple[str, str]]) -> list[Score]:
    return [score(idx.views[a], idx.views[b], idx, cfg) for a, b in sorted(pairs)]
