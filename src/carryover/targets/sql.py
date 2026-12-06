"""DuckDB and Postgres targets: the same tables and the same SQL, applied in one transaction.

Besides contacts, deals and notes, the target holds carryover's own bookkeeping, so it can be read back and
checked without the workspace:
- carryover_keys:       every source row that was moved, and the record it became (the crosswalk)
- carryover_provenance: for each contact field, the source row its value came from
- carryover_merges:     records merged away, and into what
- carryover_runs, carryover_ops: the run ledger. An op is applied once; re-running a plan skips what's done.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from carryover.plan import Op, Plan
from carryover.schema import DATE_FIELDS, DATETIME_FIELDS, DECIMAL_FIELDS, ENTITIES, LIST_FIELDS, Entity, columns
from carryover.targets.base import ApplyResult, TargetError, TargetState


class StalePlan(TargetError):
    """The target changed after the plan was made."""


def _type(col: str) -> str:
    if col in DATETIME_FIELDS:
        return "TIMESTAMP"
    if col in DATE_FIELDS:
        return "DATE"
    if col in DECIMAL_FIELDS:
        return "NUMERIC(14, 2)"
    return "TEXT"


def ddl() -> list[str]:
    out = []
    for e in ENTITIES:
        cols = ",\n  ".join(f"{c} {_type(c)}" for c in columns(e))
        out.append(f"CREATE TABLE IF NOT EXISTS {e} (\n  id TEXT PRIMARY KEY,\n  {cols}\n)")
    out += [
        "CREATE TABLE IF NOT EXISTS carryover_keys (source_key TEXT PRIMARY KEY, entity TEXT NOT NULL, record_id TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS carryover_provenance (record_id TEXT NOT NULL, field TEXT NOT NULL, source_key TEXT NOT NULL,"
        " PRIMARY KEY (record_id, field))",
        "CREATE TABLE IF NOT EXISTS carryover_merges (merged_id TEXT PRIMARY KEY, into_id TEXT NOT NULL, run_id TEXT NOT NULL,"
        " merged_at TIMESTAMP NOT NULL)",
        "CREATE TABLE IF NOT EXISTS carryover_runs (run_id TEXT PRIMARY KEY, plan_id TEXT NOT NULL, started_at TIMESTAMP NOT NULL,"
        " finished_at TIMESTAMP, status TEXT NOT NULL, applied INTEGER, skipped INTEGER, counts TEXT)",
        "CREATE TABLE IF NOT EXISTS carryover_ops (op_id TEXT PRIMARY KEY, plan_id TEXT NOT NULL, run_id TEXT NOT NULL,"
        " action TEXT NOT NULL, entity TEXT NOT NULL, record_id TEXT NOT NULL, applied_at TIMESTAMP NOT NULL)",
    ]
    return out


def _to_db(col: str, v: Any) -> Any:
    if col in LIST_FIELDS:
        return json.dumps(list(v or []))
    return v


def _from_db(col: str, v: Any) -> Any:
    if col in LIST_FIELDS:
        return json.loads(v) if v else []
    return v


class SqlTarget:
    def __init__(self, url: str, root: Path = Path(".")):
        self.url = url
        if url.startswith("duckdb://"):
            import duckdb

            path = url.removeprefix("duckdb://")
            p = Path(path[1:]) if path.startswith("/") and not path.startswith("//") else Path(path.removeprefix("/"))
            if not p.is_absolute():
                p = root / p
            p.parent.mkdir(parents=True, exist_ok=True)
            self.kind = "duckdb"
            self.con: Any = duckdb.connect(str(p))
        elif url.startswith(("postgres://", "postgresql://")):
            import psycopg

            self.kind = "postgres"
            self.con = psycopg.connect(url, autocommit=True)
        else:
            raise ValueError(f"not a SQL target: {url}")
        for stmt in ddl():
            self.q(stmt)

    # -- a thin layer over the two drivers' differences
    def q(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
        if self.kind == "postgres":
            sql = sql.replace("?", "%s")
        cur = self.con.execute(sql, params)
        try:
            return list(cur.fetchall())
        except Exception:  # statements with no result set
            return []

    def many(self, sql: str, rows: Iterable[Sequence[Any]]) -> None:
        rows = list(rows)
        if not rows:
            return
        if self.kind == "postgres":
            with self.con.cursor() as cur:
                cur.executemany(sql.replace("?", "%s"), rows)
            return
        head, sep, tail = sql.partition(" VALUES (")
        if head.startswith("INSERT") and sep:
            # DuckDB runs executemany one statement at a time; one multi-row INSERT per 500 rows is ~15x faster.
            values, _, rest = tail.partition(")")
            for i in range(0, len(rows), 500):
                chunk = rows[i : i + 500]
                self.con.execute(
                    f"{head} VALUES " + ", ".join([f"({values})"] * len(chunk)) + rest, [x for r in chunk for x in r]
                )
        else:
            self.con.executemany(sql, rows)

    def delete_in(self, table: str, column: str, ids: list[str]) -> None:
        for i in range(0, len(ids), 500):
            chunk = ids[i : i + 500]
            self.q(f"DELETE FROM {table} WHERE {column} IN ({', '.join('?' * len(chunk))})", chunk)

    def begin(self) -> None:
        self.q("BEGIN")

    def commit(self) -> None:
        self.q("COMMIT")

    def rollback(self) -> None:
        self.q("ROLLBACK")

    def close(self) -> None:
        self.con.close()

    # -- reading
    def snapshot(self) -> TargetState:
        st = TargetState()
        for e in ENTITIES:
            cols = columns(e)
            for row in self.q(f"SELECT id, {', '.join(cols)} FROM {e}"):
                st.records[e][row[0]] = {c: _from_db(c, v) for c, v in zip(cols, row[1:], strict=True)}
        for key, entity, rid in self.q("SELECT source_key, entity, record_id FROM carryover_keys"):
            st.keys[key] = (entity, rid)
        for rid, f, key in self.q("SELECT record_id, field, source_key FROM carryover_provenance"):
            st.provenance.setdefault(rid, {})[f] = key
        for merged, into in self.q("SELECT merged_id, into_id FROM carryover_merges"):
            st.merged[merged] = into
        return st

    def applied_ops(self, plan_id: str) -> set[str]:
        return {r[0] for r in self.q("SELECT op_id FROM carryover_ops WHERE plan_id = ?", [plan_id])}

    def runs(self) -> list[dict[str, Any]]:
        rows = self.q(
            "SELECT run_id, plan_id, started_at, finished_at, status, applied, skipped, counts "
            "FROM carryover_runs ORDER BY started_at"
        )
        keys = ("run_id", "plan_id", "started_at", "finished_at", "status", "applied", "skipped", "counts")
        return [dict(zip(keys, r, strict=True)) | {"counts": json.loads(r[7] or "{}")} for r in rows]

    # -- writing
    def _upsert(self, entity: Entity, ops: list[Op]) -> None:
        cols = columns(entity)
        sets = ", ".join(f"{c} = excluded.{c}" for c in cols)
        sql = (
            f"INSERT INTO {entity} (id, {', '.join(cols)}) VALUES ({', '.join('?' * (len(cols) + 1))}) "
            f"ON CONFLICT (id) DO UPDATE SET {sets}"
        )
        self.many(sql, ([o.id] + [_to_db(c, o.values.get(c)) for c in cols] for o in ops))

    def _update(self, entity: Entity, ops: list[Op]) -> None:
        by_cols: dict[tuple[str, ...], list[Op]] = {}
        for o in ops:
            if o.values:
                by_cols.setdefault(tuple(sorted(o.values)), []).append(o)
        for cols, group in by_cols.items():
            sql = f"UPDATE {entity} SET {', '.join(f'{c} = ?' for c in cols)} WHERE id = ?"
            self.many(sql, ([_to_db(c, o.values[c]) for c in cols] + [o.id] for o in group))

    def _merge(self, o: Op, run_id: str, now: dt.datetime) -> None:
        for table in ("deals", "notes"):
            self.q(f"UPDATE {table} SET contact_id = ? WHERE contact_id = ?", [o.into, o.id])
        self.q("UPDATE carryover_keys SET record_id = ? WHERE record_id = ?", [o.into, o.id])
        self.q("DELETE FROM carryover_provenance WHERE record_id = ?", [o.id])
        self.q("UPDATE carryover_merges SET into_id = ? WHERE into_id = ?", [o.into, o.id])
        self.q(
            "INSERT INTO carryover_merges VALUES (?, ?, ?, ?) ON CONFLICT (merged_id) DO UPDATE SET "
            "into_id = excluded.into_id, run_id = excluded.run_id, merged_at = excluded.merged_at",
            [o.id, o.into, run_id, now],
        )
        self.q("DELETE FROM contacts WHERE id = ?", [o.id])

    def apply(self, plan: Plan, run_id: str) -> ApplyResult:
        now = dt.datetime.now(dt.UTC).replace(tzinfo=None, microsecond=0)
        self.begin()
        try:
            if self.kind == "postgres":  # one apply at a time: a second waits here, then finds the target changed
                self.q("SELECT pg_advisory_xact_lock(hashtext('carryover.apply'))")
            done = self.applied_ops(plan.plan_id)
            if not done and self.snapshot().fingerprint() != plan.base:
                raise StalePlan("the target changed after this plan was made; run `carryover plan` again.")
            todo = [o for o in plan.ops if o.op_id not in done]
            self.q(
                "INSERT INTO carryover_runs VALUES (?, ?, ?, NULL, 'running', NULL, NULL, ?)",
                [run_id, plan.plan_id, now, json.dumps(plan.counts())],
            )
            # Plan order: contact creates, merges, contact updates, then deals and notes.
            i = 0
            while i < len(todo):
                j = i
                while j < len(todo) and (todo[j].action, todo[j].entity) == (todo[i].action, todo[i].entity):
                    j += 1
                group, (action, entity) = todo[i:j], (todo[i].action, todo[i].entity)
                if action == "create":
                    self._upsert(entity, group)
                elif action == "update":
                    self._update(entity, group)
                else:
                    for o in group:
                        self._merge(o, run_id, now)
                i = j
            self.many(
                "INSERT INTO carryover_keys VALUES (?, ?, ?) ON CONFLICT (source_key) DO UPDATE SET "
                "entity = excluded.entity, record_id = excluded.record_id",
                ([k, o.entity, o.id] for o in todo if o.action != "merge" for k in o.keys),
            )
            with_prov = [o for o in todo if o.provenance]
            self.delete_in("carryover_provenance", "record_id", [o.id for o in with_prov])
            self.many(
                "INSERT INTO carryover_provenance VALUES (?, ?, ?)",
                ([o.id, f, k] for o in with_prov for f, k in sorted(o.provenance.items())),
            )
            self.many(
                "INSERT INTO carryover_ops VALUES (?, ?, ?, ?, ?, ?, ?)",
                ([o.op_id, plan.plan_id, run_id, o.action, o.entity, o.id, now] for o in todo),
            )
            self.q(
                "UPDATE carryover_runs SET finished_at = ?, status = 'applied', applied = ?, skipped = ? WHERE run_id = ?",
                [
                    dt.datetime.now(dt.UTC).replace(tzinfo=None, microsecond=0),
                    len(todo),
                    len(plan.ops) - len(todo),
                    run_id,
                ],
            )
            self.commit()
        except TargetError:
            self.rollback()
            raise
        except Exception as e:
            self.rollback()
            raise TargetError(f"the database refused a write, so nothing was applied ({type(e).__name__}: {e})") from e
        except BaseException:
            self.rollback()
            raise
        return ApplyResult(run_id, len(todo), len(plan.ops) - len(todo))
