"""The reconciliation report: the target read back and checked against what came in.

Every number comes from the target or the workspace, never from the plan that was supposed to happen. Each check
passes or fails on its own; `carryover report --check` exits non-zero if any fails, so CI can gate a migration on it.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from itertools import combinations
from typing import Any

from carryover import readers
from carryover.match.cluster import Decisions
from carryover.match.keys import email_key, is_role, phone_key
from carryover.pipeline import Matched, Workspace, plan
from carryover.schema import CONTACT_FIELDS, ENTITIES
from carryover.state import State
from carryover.targets.base import Target
from carryover.transforms import blank


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    failures: list[str] = field(default_factory=list)


@dataclass
class Report:
    made_at: str
    target: str
    checks: list[Check]
    flow: list[dict[str, Any]]  # per entity: rows read, rejected, merged away, in target
    by_source: list[dict[str, Any]]
    clusters: dict[str, Any]
    rejects: list[dict[str, Any]]
    issues: list[dict[str, Any]]
    null_rates: dict[str, Any]
    totals: list[dict[str, Any]]
    orphans: list[dict[str, Any]]
    unmapped: list[dict[str, Any]]
    runs: list[dict[str, Any]]
    stagings: list[dict[str, Any]]
    review: dict[str, int]

    @property
    def ok(self) -> bool:
        return all(c.ok for c in self.checks)

    def to_json(self) -> dict[str, Any]:
        return asdict(self) | {"ok": self.ok}


def _money(d: Decimal) -> str:
    return f"{d:,.2f}"


def build(ws: Workspace, st: State, m: Matched, target: Target) -> Report:
    snap = target.snapshot()
    keys = snap.keys
    recs = m.records
    checks: list[Check] = []

    # 1. Every staged row is in the target (through the crosswalk) or was rejected with a reason.
    held = [e for e in ENTITIES if e in snap.holds]
    missing = [r.key for e in held for r in recs[e] if r.key not in keys]
    wrong = [
        f"{r.key} -> {keys[r.key][1]}, which is not in {e}"
        for e in held
        for r in recs[e]
        if r.key in keys and keys[r.key][1] not in snap.records[e]
    ]
    n_rows = sum(len(recs[e]) for e in held) + sum(x.entity in held for x in m.rejects)
    n_rej = sum(x.entity in held for x in m.rejects)
    not_held = [e for e in ENTITIES if e not in held]
    checks.append(
        Check(
            "Every source row is accounted for",
            not missing and not wrong,
            f"{n_rows:,} rows: {n_rows - n_rej:,} in the target, {n_rej:,} rejected with a reason"
            + (f" ({', '.join(not_held)} not held by this target)" if not_held else ""),
            [f"{k} is not in the target" for k in missing[:50]] + wrong[:50],
        )
    )

    # 2. One target record per person: as many contacts as clusters, deals and notes one to one.
    expected = {"contacts": len(m.clusters), "deals": len(recs["deals"]), "notes": len(recs["notes"])}
    got = {e: len(snap.records[e]) for e in held}
    checks.append(
        Check(
            "Record counts match",
            all(got[e] == expected[e] for e in held),
            ", ".join(f"{e}: {got[e]:,} in the target, {expected[e]:,} expected" for e in held),
        )
    )

    # 3. No contact shares an email address with another, unless a person is deciding or decided they differ.
    open_pairs = {frozenset((i.score.a, i.score.b)) for i in m.review}
    open_people = {frozenset((x, y)) for i in m.review for x in i.left for y in i.right}
    different = Decisions.load(ws.decisions_path).pairs("different")
    owners: dict[str, list[str]] = defaultdict(list)
    for rid, v in snap.records["contacts"].items():
        if v.get("email") and not is_role(v["email"]):
            owners[email_key(v["email"]) or ""].append(rid)
    members: dict[str, list[str]] = defaultdict(list)
    for k, (e, rid) in keys.items():
        if e == "contacts":
            members[rid].append(k)
    doubles = []
    explained, most = 0, 2
    settled = open_people | open_pairs | different
    for ek, rids in owners.items():
        if len(rids) < 2:
            continue
        # Every two records on the address must be a pair someone is deciding or decided, not just the first two.
        loose = [
            (r1, r2)
            for r1, r2 in combinations(sorted(rids), 2)
            if not {frozenset((x, y)) for x in members[r1] for y in members[r2]} & settled
        ]
        if loose:
            doubles.append(f"{ek}: {', '.join(sorted(rids))}")
        else:
            explained += 1
            most = max(most, len(rids))
    checks.append(
        Check(
            "No unexplained doubles",
            not doubles,
            f"{explained} email {'address is' if explained == 1 else 'addresses are'} on "
            f"{'two' if most == 2 else 'two or more'} contacts; each pair is in the "
            "review queue or was decided to be two people"
            if explained
            else "no email address is on two contacts",
            doubles[:50],
        )
    )

    # 4. A merged record keeps every value its rows had: a field filled in any row is filled in the target, and
    #    every email and phone number is kept (primary or additional).
    lost = []
    by_key = {r.key: r for r in recs["contacts"]}
    held_fields = [f for f in CONTACT_FIELDS if f in snap.holds.get("contacts", ())]  # an API target may hold fewer
    for rid, ks in members.items():
        target_row = snap.records["contacts"].get(rid)
        if target_row is None:
            continue
        v = target_row
        rows = [by_key[k] for k in ks if k in by_key]
        for f in held_fields:
            if blank(v.get(f)) and any(not blank(r.values.get(f)) for r in rows):
                lost.append(f"{rid}.{f}")
        kept_e = {v.get("email")} | set(v.get("additional_emails") or [])
        kept_p = {phone_key(v.get("phone")), phone_key(v.get("mobile"))} | {
            phone_key(p) for p in v.get("additional_phones") or []
        }
        for r in rows:
            if r.values.get("email") and r.values["email"] not in kept_e:
                lost.append(f"{rid}: email {r.values['email']} from {r.key}")
            for f in ("phone", "mobile"):
                if r.values.get(f) and phone_key(r.values[f]) not in kept_p:
                    lost.append(f"{rid}: {f} {r.values[f]} from {r.key}")
    checks.append(
        Check(
            "No value lost in a merge",
            not lost,
            f"{sum(len(c) > 1 for c in m.clusters):,} merged contacts keep every field, email and phone their rows had",
            lost[:50],
        )
    )

    # 5. Deal amounts tie out per currency: what came in = what's in the target + what was rejected.
    totals = []
    tie_fail = []
    src: dict[str, Decimal] = defaultdict(Decimal)
    rej: dict[str, Decimal] = defaultdict(Decimal)
    n_src: Counter[str] = Counter()
    for r in recs["deals"]:
        cur = r.values.get("currency") or "?"
        src[cur] += r.values.get("amount") or Decimal(0)
        n_src[cur] += 1
    for x in m.rejects:
        if x.entity == "deals":
            cur = x.values.get("currency") or "?"
            src[cur] += x.values.get("amount") or Decimal(0)
            rej[cur] += x.values.get("amount") or Decimal(0)
            n_src[cur] += 1
    tgt: dict[str, Decimal] = defaultdict(Decimal)
    n_tgt: Counter[str] = Counter()
    for v in snap.records["deals"].values():
        cur = v.get("currency") or "?"
        tgt[cur] += v.get("amount") or Decimal(0)
        n_tgt[cur] += 1
    # An amount a transform couldn't read is in neither total, so the sums alone would still agree: fail on it.
    amountless = {r.key for r in recs["deals"] if blank(r.values.get("amount"))} | {
        x.key for x in m.rejects if x.entity == "deals" and blank(x.values.get("amount"))
    }
    unreadable = [
        f"{i.key}: '{i.value}' could not be read" for i in st.issues() if i.field == "amount" and i.key in amountless
    ]
    if unreadable:
        tie_fail += [f"{len(unreadable):,} deal amounts could not be read, so they are in neither total"]
        tie_fail += unreadable[:20]
    for cur in sorted(set(src) | set(tgt)):
        diff = src[cur] - tgt[cur] - rej[cur]
        totals.append(
            {
                "currency": cur,
                "source_deals": n_src[cur],
                "source_total": str(src[cur]),
                "target_deals": n_tgt[cur],
                "target_total": str(tgt[cur]),
                "rejected_total": str(rej[cur]),
                "difference": str(diff),
            }
        )
        if diff:
            tie_fail.append(f"{cur}: off by {_money(diff)}")
    checks.append(
        Check(
            "Deal totals tie out",
            not tie_fail,
            "; ".join(
                f"{t['currency']} {_money(Decimal(str(t['source_total'])))} in = {_money(Decimal(str(t['target_total'])))} moved"
                + (
                    f" + {_money(Decimal(str(t['rejected_total'])))} rejected"
                    if Decimal(str(t["rejected_total"]))
                    else ""
                )
                for t in totals
            )
            + (f"; {len(unreadable):,} amounts could not be read" if unreadable else ""),
            tie_fail,
        )
    )

    # 6. Orphans: a deal or note with no contact must be one whose source link was already broken.
    staged = {r.key for e in ENTITIES for r in recs[e]}
    rid_to_key = {rid: k for k, (e, rid) in keys.items() if e != "contacts"}
    rec_by_key = {r.key: r for e in ("deals", "notes") for r in recs[e]}
    rejected = {x.key: x.reason for x in m.rejects}
    orphans, lost_links = [], []
    for e in ("deals", "notes"):
        if e not in snap.holds:
            continue
        for rid, v in snap.records[e].items():
            src_key = rid_to_key.get(rid)
            row = rec_by_key.get(src_key or "")
            if row is None:
                continue
            for link, col in (("contact", "contact_id"), ("deal", "deal_id")):
                wanted = row.links.get(link, [])
                if not wanted or v.get(col):
                    continue
                gone = [w for w in wanted if w in staged]
                if gone:
                    lost_links.append(f"{src_key}: {link} {gone[0]} was moved but isn't linked")
                why = "; ".join(
                    f"{w} was rejected: {rejected[w]}" if w in rejected else f"{w} is not in its export" for w in wanted
                )
                orphans.append({"entity": e, "id": rid, "key": src_key, "link": link, "why": why})
    checks.append(
        Check(
            "Links survive the move",
            not lost_links,
            f"{len(orphans)} deals and notes point at a person or deal that isn't in any export; "
            "every link that could be kept was kept",
            lost_links[:50],
        )
    )

    # 7. Applying again would change nothing.
    again = plan(ws, m, target)
    checks.append(
        Check(
            "A second run changes nothing",
            not again.ops,
            "a fresh plan against the target has no operations"
            if not again.ops
            else f"a fresh plan still has {len(again.ops)} operations",
            [f"{o.action} {o.entity} {o.id}" for o in again.ops[:50]],
        )
    )

    # Flow and per-source counts.
    counts = st.counts()
    merged_away = sum(len(c) - 1 for c in m.clusters)
    flow = []
    for e in ENTITIES:
        read = sum(n for (s, ent, _), n in counts.items() if ent == e)
        rj = sum(n for (s, ent, kind), n in counts.items() if ent == e and kind == "rejects")
        flow.append(
            {
                "entity": e,
                "read": read,
                "rejected": rj,
                "merged_away": merged_away if e == "contacts" else 0,
                "in_target": len(snap.records[e]),
            }
        )
    by_source = [
        {"source": s, "entity": e, "records": counts[(s, e, "records")], "rejected": counts[(s, e, "rejects")]}
        for s in ws.mapping.sources
        for e in ENTITIES
        if counts[(s, e, "records")] or counts[(s, e, "rejects")]
    ]

    sizes = Counter(len(c) for c in m.clusters)
    biggest = sorted((c for c in m.clusters if len(c) > 1), key=lambda c: (-len(c), c[0]))[:12]
    clusters = {
        "people": len(m.clusters),
        "records": sum(sizes[k] * k for k in sizes),
        "by_size": {str(k): sizes[k] for k in sorted(sizes)},
        "largest": [[{"key": k, **_brief(by_key[k].values)} for k in c] for c in biggest],
    }

    reasons = Counter((x.entity, x.reason) for x in m.rejects)
    examples: dict[tuple[str, str], list[str]] = defaultdict(list)
    for x in m.rejects:
        if len(examples[(x.entity, x.reason)]) < 5:
            examples[(x.entity, x.reason)].append(x.key)
    reject_rows = [
        {"entity": e, "reason": why, "rows": n, "examples": examples[(e, why)]}
        for (e, why), n in sorted(reasons.items(), key=lambda kv: -kv[1])
    ]

    issue_groups: Counter[tuple[str, str]] = Counter()
    issue_ex: dict[tuple[str, str], list[str]] = defaultdict(list)
    for i in st.issues():
        kind = i.reason.split("'")[-1].strip() if "'" in i.reason else i.reason
        issue_groups[(i.field, kind)] += 1
        if len(issue_ex[(i.field, kind)]) < 3:
            issue_ex[(i.field, kind)].append(f"{i.key}: {i.value}")
    issues = [
        {"field": f, "reason": why, "values": n, "examples": issue_ex[(f, why)]}
        for (f, why), n in issue_groups.most_common()
    ]

    before = st.null_rates("contacts", CONTACT_FIELDS)
    after: dict[str, float] = {}
    n_c = max(len(snap.records["contacts"]), 1)
    for f in CONTACT_FIELDS:
        after[f] = sum(blank(v.get(f)) for v in snap.records["contacts"].values()) / n_c
    null_rates = {"fields": list(CONTACT_FIELDS), "before": before, "after": after}

    unmapped = []
    for s, srcspec in ws.mapping.sources.items():
        for e, spec in srcspec.entities():
            table = readers.read(ws.mapping.data_dir, spec, f"sources.{s}.{e}")
            used = {c for f in spec.fields.values() for c in f.columns} | {lk.from_ for lk in spec.links.values()}
            used.add(spec.id)
            left = [c for c in table.columns if c and c not in used]
            if left:
                unmapped.append({"source": s, "entity": e, "file": spec.file, "columns": left})

    return Report(
        made_at=dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        target=target.url,
        checks=checks,
        flow=flow,
        by_source=by_source,
        clusters=clusters,
        rejects=reject_rows,
        issues=issues,
        null_rates=null_rates,
        totals=totals,
        orphans=orphans,
        unmapped=unmapped,
        runs=[_jsonable(r) for r in target.runs()],
        stagings=[_jsonable(s) for s in st.stagings()],
        review={"open": len(m.review), "decided": len(Decisions.load(ws.decisions_path).items)},
    )


def _brief(v: dict[str, Any]) -> dict[str, Any]:
    return {f: v.get(f) for f in ("first_name", "last_name", "email", "company")}


def _jsonable(d: dict[str, Any]) -> dict[str, Any]:
    return {k: (v.isoformat(sep=" ") if isinstance(v, dt.datetime) else v) for k, v in d.items()}


def text(r: Report) -> str:
    lines = [f"Reconciliation: {r.target}", ""]
    for f in r.flow:
        lines.append(
            f"  {f['entity']:<9} {f['read']:>7,} read  {f['rejected']:>5,} rejected  "
            f"{f['merged_away']:>6,} merged away  {f['in_target']:>7,} in target"
        )
    lines.append("")
    for c in r.checks:
        lines.append(f"  {'PASS' if c.ok else 'FAIL'}  {c.name}: {c.detail}")
        for x in c.failures[:10]:
            lines.append(f"          {x}")
    lines.append("")
    lines.append("All checks passed." if r.ok else "Some checks failed.")
    return "\n".join(lines)
