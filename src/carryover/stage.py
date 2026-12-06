"""Staging: every row of every export becomes a Record in the target's terms, or a Reject with a reason.

Nothing is dropped silently. A value a transform can't use is removed from its field and listed as an Issue; a row
that breaks a `required` or `exclude` rule is a Reject; everything else is a Record that keeps its raw cells, so the
report and the review page can always show what the source said.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from carryover import readers
from carryover.config import EntitySpec, Mapping
from carryover.schema import LINKS, Entity
from carryover.transforms import Ctx, Invalid, blank, depends_on, resolve, split_name


def record_key(source: str, entity: Entity, rid: str) -> str:
    """'hubspot:1001' for a contact, 'pipedrive:deal:17' and 'hubspot:note:70000001' for the rest."""
    return f"{source}:{rid}" if entity == "contacts" else f"{source}:{entity[:-1]}:{rid}"


@dataclass(slots=True)
class Record:
    key: str  # see record_key
    source: str
    entity: Entity
    values: dict[str, Any]
    links: dict[str, list[str]]  # link name -> keys of the records this one points at
    raw: dict[str, str]
    updated_at: dt.datetime | None


@dataclass(slots=True)
class Reject:
    key: str
    source: str
    entity: Entity
    reason: str
    values: dict[str, Any]
    raw: dict[str, str]


@dataclass(slots=True)
class Issue:
    key: str
    field: str
    value: str
    reason: str


@dataclass
class Staged:
    records: dict[Entity, list[Record]] = field(default_factory=lambda: {"contacts": [], "deals": [], "notes": []})
    rejects: list[Reject] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    # (entity, field, transform) -> how many values that transform changed
    rewrites: Counter[tuple[str, str, str]] = field(default_factory=Counter)
    # (source, entity) -> rows read from the file
    rows_read: Counter[tuple[str, str]] = field(default_factory=Counter)
    # (source, entity) -> rows in a delta file that were already staged (at or below the watermark)
    already_staged: Counter[tuple[str, str]] = field(default_factory=Counter)


# An updated time later than now plus this is a typo, not a change: it's listed and dropped, so one bad date can't
# freeze the watermark or outrank the row that corrects it.
FUTURE_SLACK = dt.timedelta(days=1)

# Transforms that turn text into a typed value. Every value they touch "changes", so they aren't counted as rewrites.
PARSERS = {"datetime", "date", "money"}


def _raw(cells: dict[str, Any]) -> dict[str, str]:
    out = {}
    for k, v in cells.items():
        if v is None:
            continue
        out[k] = v.isoformat(sep=" ") if isinstance(v, dt.datetime) else str(v)
    return out


def _order(spec: EntitySpec) -> list[str]:
    """Fields in mapping order, except that a field another one reads (a phone's region_from) comes first."""
    names = list(spec.fields)
    needed = {d for f in names for d in depends_on(spec.fields[f].transforms)}
    return [n for n in names if n in needed] + [n for n in names if n not in needed]


def stage_row(
    m: Mapping, source: str, entity: Entity, spec: EntitySpec, rid: str, cells: dict[str, Any], out: Staged
) -> Record | Reject:
    key = record_key(source, entity, rid)
    ctx = Ctx(values={}, maps=m.maps)
    for name in _order(spec):
        fs = spec.fields[name]
        value: Any = fs.const
        for col in fs.columns:
            value = cells.get(col)
            if not blank(value):
                break
        for t in fs.transforms:
            tname, fn, arg = resolve(t)
            before = value
            try:
                value = fn(value, arg, ctx)
            except Invalid as e:
                out.issues.append(Issue(key, name, "" if before is None else str(before), str(e)))
                value = None
                break
            if tname not in PARSERS and not blank(before) and value is not None and value != before:
                out.rewrites[(entity, name, tname)] += 1
        ctx.values[name] = value

    values = ctx.values
    if "name" in values:
        first, last = split_name(values.pop("name") or "")
        values.setdefault("first_name", first)
        values.setdefault("last_name", last)

    links = {}
    for lname, ls in spec.links.items():
        cell = cells.get(ls.from_)
        ids = [] if blank(cell) else [str(cell).strip()] if not ls.split else str(cell).split(ls.split)
        target = LINKS[entity][lname]
        links[lname] = [record_key(source, target, i.strip()) for i in ids if i.strip()]

    raw = _raw(cells)
    for rule in m.exclude:
        if rule.entity != entity:
            continue
        v = values.get(rule.field)
        if v is None:
            continue
        if (rule.domain and str(v).lower().endswith("@" + rule.domain.lower())) or (
            rule.equals and str(v) == rule.equals
        ):
            return Reject(key, source, entity, f"excluded: {rule.reason}", values, raw)

    for group in m.required.get(entity, []):
        if all(blank(values.get(f)) for f in group):
            dropped = [i for i in out.issues[-len(spec.fields) :] if i.key == key and i.field in group]
            if dropped:  # the value was there but unusable: that's the reason worth reading
                return Reject(key, source, entity, f"{dropped[0].field}: {dropped[0].reason}", values, raw)
            what = group[0] if len(group) == 1 else ", ".join(group[:-1]) + " or " + group[-1]
            return Reject(key, source, entity, f"missing {what}", values, raw)

    updated = values.get(spec.updated) if spec.updated else None
    return Record(key, source, entity, values, links, raw, updated if isinstance(updated, dt.datetime) else None)


def stage(
    m: Mapping,
    data_dir: Path | None = None,
    since: dict[str, dt.datetime] | None = None,
    known: dict[str, dt.datetime | None] | None = None,
) -> Staged:
    """Stage every source in the mapping.

    With `since` (watermarks, key "<source>.<entity>") and `known` (each staged key's updated time), an incremental
    sync skips a row only when it is at or below its stream's watermark AND that key is already staged at that time or
    later. A row stamped in the same minute as the watermark, or late, but never seen before is still read."""
    out = Staged()
    base = data_dir or m.data_dir
    known = known or {}
    future = dt.datetime.now(dt.UTC).replace(tzinfo=None) + FUTURE_SLACK
    for source, src in m.sources.items():
        for entity, spec in src.entities():
            where = f"sources.{source}.{entity}"
            path = base / spec.file
            if since is not None and not path.exists():
                continue  # a delta folder carries only the files that changed
            table = readers.read(base, spec, where)
            watermark = (since or {}).get(f"{source}.{entity}")
            for rid, cells in table.rows:
                n_issues = len(out.issues)
                r = stage_row(m, source, entity, spec, rid, cells, out)
                if (
                    watermark
                    and isinstance(r, Record)
                    and r.updated_at
                    and r.updated_at <= watermark
                    and (seen := known.get(r.key)) is not None
                    and seen >= r.updated_at
                ):
                    del out.issues[n_issues:]
                    out.already_staged[(source, entity)] += 1
                    continue
                if isinstance(r, Record) and r.updated_at and r.updated_at > future:
                    # A typo, not a change. Kept, it would win every `newest` field and make the corrected row look
                    # older forever; dropped, the row ranks as oldest and the next real row replaces it.
                    field_ = spec.updated or "updated_at"
                    out.issues.append(Issue(r.key, field_, str(r.updated_at), "in the future; dropped"))
                    r.values.pop(field_, None)
                    r.updated_at = None
                out.rows_read[(source, entity)] += 1
                if isinstance(r, Reject):
                    out.rejects.append(r)
                else:
                    out.records[entity].append(r)
    return out
