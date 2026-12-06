"""Survivorship: one record per cluster, field by field, with the source of every value kept.

Rules (mapping.yml, `survivorship`):
- newest:   the value from the most recently updated record that has one
- oldest:   the value from the earliest created record that has one (first touch, original create date)
- priority: the value from the highest-ranked source that has one; ties go to the newest
- furthest: the value furthest along a given order (a lifecycle stage only moves forward)

Two refinements apply to every rule. A name spelled with its accents beats the same name without them (José over
Jose), because exports drop accents but never add them. And nothing is thrown away: every other email address and
phone number the cluster's records carry is kept in additional_emails and additional_phones.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any

from carryover.config import Furthest, Survivorship
from carryover.match.keys import phone_key
from carryover.schema import CONTACT_FIELDS
from carryover.stage import Record
from carryover.transforms import blank, fold

EPOCH = dt.datetime(1900, 1, 1)
ACCENT_FIELDS = {"first_name", "last_name", "company", "city"}


@dataclass
class Golden:
    members: list[str]
    values: dict[str, Any]
    provenance: dict[str, str] = field(default_factory=dict)  # field -> key of the record the value came from


def _updated(r: Record) -> dt.datetime:
    return r.updated_at or r.values.get("created_at") or EPOCH


def _created(r: Record) -> dt.datetime:
    return r.values.get("created_at") or r.updated_at or EPOCH


def pick(recs: list[Record], f: str, rule: str | Furthest, rank: dict[str, int]) -> Record | None:
    have = [r for r in recs if not blank(r.values.get(f))]
    if not have:
        return None
    if isinstance(rule, Furthest):
        # Values not in the list count as the start of it; ties go to the newest record.
        order = {v: i for i, v in enumerate(rule.furthest)}
        return max(have, key=lambda r: (order.get(str(r.values[f]), -1), _updated(r), r.key))
    if rule == "newest":
        return max(have, key=lambda r: (_updated(r), -rank[r.source], r.key))
    if rule == "oldest":
        return min(have, key=lambda r: (_created(r), rank[r.source], r.key))
    # priority: best rank, then newest
    return min(have, key=lambda r: (rank[r.source], -_updated(r).timestamp(), r.key))


def survive(recs: list[Record], rules: Survivorship) -> Golden:
    rank = {s: i for i, s in enumerate(rules.source_priority)}
    g = Golden(members=sorted(r.key for r in recs), values={})
    for f in CONTACT_FIELDS:
        rule = rules.fields.get(f, rules.default)
        if f == "updated_at":
            rule = "newest"
        r = pick(recs, f, rule, rank)
        if r is None:
            g.values[f] = None
            continue
        value = r.values[f]
        if f in ACCENT_FIELDS and isinstance(value, str) and value.isascii():
            richer = [
                q
                for q in recs
                if isinstance(q.values.get(f), str) and not q.values[f].isascii() and fold(q.values[f]) == fold(value)
            ]
            if richer:
                r = pick(richer, f, rule, rank) or r
                value = r.values[f]
        g.values[f] = value
        g.provenance[f] = r.key

    primary = g.values.get("email")
    emails = {r.values["email"] for r in recs if r.values.get("email")} - {primary}
    g.values["additional_emails"] = sorted(emails)
    kept = {phone_key(g.values.get("phone")), phone_key(g.values.get("mobile"))}
    phones: dict[str, str] = {}
    for r in sorted(recs, key=lambda r: r.key):
        for f in ("phone", "mobile"):
            p = r.values.get(f)
            if p and phone_key(p) not in kept:
                phones.setdefault(phone_key(p) or p, p)
    g.values["additional_phones"] = sorted(phones.values())
    return g
