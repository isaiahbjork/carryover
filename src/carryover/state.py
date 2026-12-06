"""The workspace (.carryover/state.duckdb): every staged source row, the rejects, and a watermark per source.

A full run replaces it from the exports. An incremental run (`plan --delta DIR`) reads only rows updated after the
watermark (plus any row it has never seen) and upserts them, so matching always sees every record, old and new, while
reading only what changed.
"""

from __future__ import annotations

import datetime as dt
import json
from collections import Counter
from pathlib import Path
from typing import Any

import duckdb

from carryover.schema import Entity, decode, encode
from carryover.stage import Issue, Record, Reject, Staged

SCHEMA = [
    "CREATE TABLE IF NOT EXISTS records (key TEXT PRIMARY KEY, source TEXT, entity TEXT, updated_at TIMESTAMP,"
    " vals TEXT, links TEXT, raw TEXT, staged_in TEXT)",
    "CREATE TABLE IF NOT EXISTS rejects (key TEXT PRIMARY KEY, source TEXT, entity TEXT, reason TEXT, vals TEXT, raw TEXT,"
    " staged_in TEXT)",
    "CREATE TABLE IF NOT EXISTS issues (key TEXT, field TEXT, value TEXT, reason TEXT, staged_in TEXT)",
    "CREATE TABLE IF NOT EXISTS watermarks (stream TEXT PRIMARY KEY, value TIMESTAMP)",
    "CREATE TABLE IF NOT EXISTS stagings (staged_in TEXT PRIMARY KEY, kind TEXT, folder TEXT, staged_at TIMESTAMP, rows_read TEXT,"
    " new_rows INTEGER, changed_rows INTEGER, rewrites TEXT)",
]


def _insert(con: duckdb.DuckDBPyConnection, table: str, rows: list[tuple[Any, ...]], replace: bool = True) -> None:
    verb = "INSERT OR REPLACE" if replace else "INSERT"
    for i in range(0, len(rows), 500):
        chunk = rows[i : i + 500]
        marks = "(" + ", ".join("?" * len(chunk[0])) + ")"
        con.execute(f"{verb} INTO {table} VALUES " + ", ".join([marks] * len(chunk)), [x for r in chunk for x in r])


def _dumps(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, sort_keys=True, default=str)


class State:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.con = duckdb.connect(str(path))
        for s in SCHEMA:
            self.con.execute(s)

    def close(self) -> None:
        self.con.close()

    def watermarks(self) -> dict[str, dt.datetime]:
        return dict(self.con.execute("SELECT stream, value FROM watermarks").fetchall())

    def versions(self) -> dict[str, dt.datetime | None]:
        """Each staged row's updated time, by key: what an incremental sync compares a delta row against."""
        return dict(self.con.execute("SELECT key, updated_at FROM records").fetchall())

    def save(self, staged: Staged, kind: str, folder: str, label: str) -> dict[str, int]:
        """Store a staging run: each row replaces the stored row with its key, unless the stored one is newer.

        That makes the workspace move only forward. Re-staging last week's full export after today's delta keeps
        today's rows, so the next plan doesn't undo today's changes. Returns new, changed and older row counts."""
        con = self.con
        con.execute("BEGIN")
        stored = {k: (v, u) for k, v, u in con.execute("SELECT key, vals, updated_at FROM records").fetchall()}
        rows, new, changed, older = [], 0, 0, 0
        for entity, recs in staged.records.items():
            for r in recs:
                vals = _dumps(encode(r.values))
                if r.key not in stored:
                    new += 1
                else:
                    old_vals, old_updated = stored[r.key]
                    if old_updated and r.updated_at and r.updated_at < old_updated:
                        older += 1
                        continue
                    changed += old_vals != vals
                rows.append((r.key, r.source, entity, r.updated_at, vals, _dumps(r.links), _dumps(r.raw), label))
        _insert(con, "records", rows)
        rej = []
        for x in staged.rejects:
            updated = x.values.get("updated_at")
            old_updated = stored.get(x.key, (None, None))[1]
            if old_updated and isinstance(updated, dt.datetime) and updated < old_updated:
                older += 1
                continue
            rej.append((x.key, x.source, x.entity, x.reason, _dumps(encode(x.values)), _dumps(x.raw), label))
        if rej:
            # A row rejected now is no longer a record (and the reverse).
            con.execute(f"DELETE FROM records WHERE key IN ({', '.join('?' * len(rej))})", [x[0] for x in rej])
            _insert(con, "rejects", rej)
        if rows:
            con.execute("DELETE FROM rejects WHERE key IN (SELECT key FROM records)")
        # A row's issues describe the stored version of it, so they're replaced along with the row (and a row that
        # was older than what's stored leaves both alone).
        kept = sorted({r[0] for r in rows} | {x[0] for x in rej})
        for i in range(0, len(kept), 1000):
            chunk = kept[i : i + 1000]
            con.execute(f"DELETE FROM issues WHERE key IN ({', '.join('?' * len(chunk))})", chunk)
        kept_set = set(kept)
        _insert(
            con,
            "issues",
            [(i.key, i.field, i.value, i.reason, label) for i in staged.issues if i.key in kept_set],
            replace=False,
        )
        for stream, value in con.execute(
            "SELECT source || '.' || entity, max(updated_at) FROM records GROUP BY 1"
        ).fetchall():
            if value is not None:
                _insert(con, "watermarks", [(stream, value)])
        _insert(
            con,
            "stagings",
            [
                (
                    label,
                    kind,
                    folder,
                    dt.datetime.now(dt.UTC).replace(tzinfo=None, microsecond=0),
                    _dumps({f"{s}.{e}": n for (s, e), n in staged.rows_read.items()}),
                    new,
                    changed,
                    _dumps([[*k, n] for k, n in sorted(staged.rewrites.items())]),
                )
            ],
        )
        con.execute("COMMIT")
        return {"new": new, "changed": changed, "older": older}

    def records(self) -> dict[Entity, list[Record]]:
        out: dict[Entity, list[Record]] = {"contacts": [], "deals": [], "notes": []}
        for key, source, entity, updated, vals, links, raw in self.con.execute(
            "SELECT key, source, entity, updated_at, vals, links, raw FROM records ORDER BY key"
        ).fetchall():
            out[entity].append(
                Record(key, source, entity, decode(json.loads(vals)), json.loads(links), json.loads(raw), updated)
            )
        return out

    def rejects(self) -> list[Reject]:
        return [
            Reject(k, s, e, reason, decode(json.loads(v)), json.loads(raw))
            for k, s, e, reason, v, raw in self.con.execute(
                "SELECT key, source, entity, reason, vals, raw FROM rejects ORDER BY key"
            ).fetchall()
        ]

    def issues(self) -> list[Issue]:
        return [
            Issue(*r)
            for r in self.con.execute("SELECT key, field, value, reason FROM issues ORDER BY key, field").fetchall()
        ]

    def stagings(self) -> list[dict[str, Any]]:
        cols = ("staged_in", "kind", "folder", "staged_at", "rows_read", "new_rows", "changed_rows", "rewrites")
        out = []
        for r in self.con.execute(f"SELECT {', '.join(cols)} FROM stagings ORDER BY staged_at").fetchall():
            d = dict(zip(cols, r, strict=True))
            d["rows_read"], d["rewrites"] = json.loads(d["rows_read"]), json.loads(d["rewrites"])
            out.append(d)
        return out

    def null_rates(self, entity: Entity, fields: tuple[str, ...]) -> dict[str, dict[str, float]]:
        """Per source, the share of staged rows with each field empty. Computed in SQL over the stored JSON."""
        sel = ", ".join(
            f"avg(CASE WHEN coalesce(json_extract_string(vals, '$.{f}'), '') = '' THEN 1 ELSE 0 END)" for f in fields
        )
        out: dict[str, dict[str, float]] = {}
        for row in self.con.execute(
            f"SELECT source, {sel} FROM records WHERE entity = ? GROUP BY source ORDER BY source", [entity]
        ).fetchall():
            out[row[0]] = dict(zip(fields, (float(x) for x in row[1:]), strict=True))
        return out

    def counts(self) -> Counter[tuple[str, str, str]]:
        """(source, entity, 'records'|'rejects') -> rows."""
        c: Counter[tuple[str, str, str]] = Counter()
        for s, e, n in self.con.execute("SELECT source, entity, count(*) FROM records GROUP BY 1, 2").fetchall():
            c[(s, e, "records")] = n
        for s, e, n in self.con.execute("SELECT source, entity, count(*) FROM rejects GROUP BY 1, 2").fetchall():
            c[(s, e, "rejects")] = n
        return c
