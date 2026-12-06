"""The plan: what applying would change in the target, record by record, before anything is written.

Target ids are stable. A record's id comes from the target's crosswalk (source key -> target id) when any of its
source rows has been moved before; otherwise it's derived from its first source key, so planning twice from the same
data gives the same ids. When one person's rows already sit in two target records, the plan merges them: the older
record survives and the other one's links move to it. The plan never deletes a record for a row that's missing from
an export: incremental exports leave rows out on purpose.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import secrets
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from carryover.schema import ID_PREFIX, Entity, decode, encode
from carryover.stage import Record
from carryover.survive import Golden
from carryover.targets.base import TargetState

Action = Literal["create", "update", "merge"]


@dataclass
class Op:
    action: Action
    entity: Entity
    id: str
    values: dict[str, Any] = field(default_factory=dict)  # create: every column; update: the changed columns
    before: dict[str, Any] = field(default_factory=dict)  # update: what those columns hold now
    keys: list[str] = field(default_factory=list)  # source keys this record gains
    provenance: dict[str, str] = field(default_factory=dict)  # contacts: field -> source key
    into: str | None = None  # merge: the record this one merges into
    label: str = ""  # who or what, for people reading the plan
    op_id: str = ""


@dataclass
class Orphan:
    entity: Entity
    id: str
    key: str
    reason: str


@dataclass
class Plan:
    plan_id: str
    base: str  # fingerprint of the target the plan was made against
    made_at: str
    target: str
    ops: list[Op]
    unchanged: dict[str, int]
    orphans: list[Orphan]

    def counts(self) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        c = Counter((o.entity, o.action) for o in self.ops)
        for e in ("contacts", "deals", "notes"):
            out[e] = {a: c[(e, a)] for a in ("create", "update", "merge")} | {"unchanged": self.unchanged.get(e, 0)}
        return out

    def save(self, path: Path) -> None:
        d = asdict(self)
        for o in d["ops"]:
            o["values"], o["before"] = encode(o["values"]), encode(o["before"])
        path.write_text(json.dumps(d, indent=1, default=str) + "\n")

    @classmethod
    def load(cls, path: Path) -> Plan:
        d = json.loads(path.read_text())
        ops = [Op(**(o | {"values": decode(o["values"]), "before": decode(o["before"])})) for o in d.pop("ops")]
        orphans = [Orphan(**o) for o in d.pop("orphans")]
        return cls(**d, ops=ops, orphans=orphans)


def label(entity: Entity, v: dict[str, Any]) -> str:
    if entity == "contacts":
        name = " ".join(x for x in (v.get("first_name"), v.get("last_name")) if x)
        return f"{name} · {v['company']}" if v.get("company") else name
    if entity == "deals":
        return str(v.get("title") or "")
    body = str(v.get("body") or "")
    return body if len(body) <= 60 else body[:57] + "..."


def new_id(entity: Entity, key: str, taken: set[str]) -> str:
    n = 0
    while True:
        h = hashlib.sha1(f"{key}#{n}".encode() if n else key.encode()).hexdigest()[:12]
        rid = ID_PREFIX[entity] + h
        if rid not in taken:
            taken.add(rid)
            return rid
        n += 1


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, list) or isinstance(b, list):
        return list(a or []) == list(b or [])
    return (a if a not in ("", None) else None) == (b if b not in ("", None) else None)


def diff(
    current: dict[str, Any], desired: dict[str, Any], held: tuple[str, ...] | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    after = {k: v for k, v in desired.items() if (held is None or k in held) and not _same(current.get(k), v)}
    return after, {k: current.get(k) for k in after}


def _op_id(plan_seed: str, op: Op) -> str:
    body = json.dumps([op.action, op.entity, op.id, encode(op.values), op.keys, op.into], sort_keys=True, default=str)
    return hashlib.sha256(f"{plan_seed}|{body}".encode()).hexdigest()[:16]


def make_plan(
    goldens: list[Golden],
    records: dict[Entity, list[Record]],
    rejected: dict[str, str],
    state: TargetState,
    target_url: str,
) -> Plan:
    # Ids merged away stay retired: a record split off later gets a new id, so the merge ledger stays true.
    taken = {rid for e in state.records.values() for rid in e} | set(state.merged)
    ops: list[Op] = []
    unchanged: Counter[str] = Counter()
    keymap: dict[str, str] = {}  # source key -> target id, as it will be after this plan

    # --- contacts: decide each cluster's id; merge clusters that span several target records
    claims: dict[str, list[Golden]] = {}
    for g in goldens:
        for rid in {state.keys[k][1] for k in g.members if k in state.keys}:
            claims.setdefault(rid, []).append(g)

    owner: dict[str, Golden] = {}  # target id -> the cluster that keeps it
    for rid, gs in claims.items():
        owner[rid] = max(
            gs, key=lambda g: (sum(state.keys.get(k, ("", ""))[1] == rid for k in g.members), g.members[0])
        )

    contact_ops: list[Op] = []
    merges: list[Op] = []
    for g in goldens:
        mine = sorted(rid for rid, og in owner.items() if og is g)
        if not mine:
            rid = new_id("contacts", g.members[0], taken)
            contact_ops.append(
                Op(
                    "create",
                    "contacts",
                    rid,
                    dict(g.values),
                    keys=list(g.members),
                    provenance=dict(g.provenance),
                    label=label("contacts", g.values),
                )
            )
        else:
            # The record created first survives; the others merge into it.
            mine.sort(key=lambda r: (state.records["contacts"].get(r, {}).get("created_at") or dt.datetime.max, r))
            rid = mine[0]
            for loser in mine[1:]:
                merges.append(
                    Op(
                        "merge",
                        "contacts",
                        loser,
                        into=rid,
                        keys=sorted(k for k, (_, t) in state.keys.items() if t == loser),
                        label=label("contacts", g.values),
                    )
                )
            if rid not in state.records["contacts"]:  # the crosswalk points at a record someone deleted
                contact_ops.append(
                    Op(
                        "create",
                        "contacts",
                        rid,
                        dict(g.values),
                        keys=list(g.members),
                        provenance=dict(g.provenance),
                        label=label("contacts", g.values),
                    )
                )
                for k in g.members:
                    keymap[k] = rid
                continue
            current = state.records["contacts"][rid]
            after, before = diff(current, g.values, state.holds["contacts"])
            new_keys = sorted(k for k in g.members if state.keys.get(k, ("", ""))[1] != rid)
            prov_changed = state.provenance.get(rid, {}) != g.provenance
            if after or new_keys or prov_changed:
                contact_ops.append(
                    Op(
                        "update",
                        "contacts",
                        rid,
                        after,
                        before,
                        new_keys,
                        dict(g.provenance),
                        label=label("contacts", g.values),
                    )
                )
            else:
                unchanged["contacts"] += 1
        for k in g.members:
            keymap[k] = rid

    # --- deals and notes: one target record per source row, links resolved through the new crosswalk
    orphans: list[Orphan] = []
    staged_keys = {r.key for rs in records.values() for r in rs}

    def resolve(link: str, entity: Entity, rid: str, rec: Record) -> str | None:
        if link in keymap:
            return keymap[link]
        if link in state.keys:
            return state.keys[link][1]
        if link in rejected:
            why = f"{link} was rejected ({rejected[link]})"
        elif link in staged_keys:
            why = f"{link} has no target record"
        else:
            src, _, sid = link.partition(":")
            why = f"{src} has no {'deal' if sid.startswith('deal:') else 'person'} {sid.removeprefix('deal:')} in its export"
        orphans.append(Orphan(entity, rid, rec.key, why))
        return None

    for entity in ("deals", "notes"):
        if entity not in state.holds:
            continue
        for rec in records[entity]:
            rid = state.keys[rec.key][1] if rec.key in state.keys else new_id(entity, rec.key, taken)
            keymap[rec.key] = rid
        for rec in records[entity]:
            rid = keymap[rec.key]
            desired = dict(rec.values)
            contacts = [c for link in rec.links.get("contact", []) if (c := resolve(link, entity, rid, rec))]
            contacts = list(dict.fromkeys(contacts))
            desired["contact_id"] = contacts[0] if contacts else None
            if entity == "deals":
                desired["other_contact_ids"] = contacts[1:]
            else:
                deals = [d for link in rec.links.get("deal", []) if (d := resolve(link, entity, rid, rec))]
                desired["deal_id"] = deals[0] if deals else None
            if rid not in state.records[entity]:
                ops.append(Op("create", entity, rid, desired, keys=[rec.key], label=label(entity, desired)))
                continue
            after, before = diff(state.records[entity][rid], desired, state.holds[entity])
            if after:
                ops.append(Op("update", entity, rid, after, before, label=label(entity, desired)))
            else:
                unchanged[entity] += 1

    all_ops = (
        [o for o in contact_ops if o.action == "create"]
        + merges
        + [o for o in contact_ops if o.action == "update"]
        + ops
    )
    base = state.fingerprint()
    made_at = dt.datetime.now(dt.UTC)
    # Unique per plan, even for the same ops against the same target state: if the target comes back to an earlier
    # state (merge, split, merge again), the new plan must not look applied because an old one with its ops was.
    seed = hashlib.sha256(
        (
            base
            + made_at.isoformat()
            + secrets.token_hex(8)
            + json.dumps([(o.action, o.entity, o.id) for o in all_ops])
        ).encode()
    ).hexdigest()[:12]
    for o in all_ops:
        o.op_id = _op_id(seed, o)
    return Plan(
        plan_id=seed,
        base=base,
        made_at=made_at.isoformat(timespec="seconds"),
        target=target_url,
        ops=all_ops,
        unchanged=dict(unchanged),
        orphans=orphans,
    )
