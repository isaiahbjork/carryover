"""What every target provides: a snapshot to plan against and read back from, and a way to apply a plan."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Protocol

from carryover.schema import ENTITIES, Entity, columns, encode


class TargetError(Exception):
    """A target refused a plan or failed to apply it; the message says what to do."""


@dataclass
class TargetState:
    records: dict[Entity, dict[str, dict[str, Any]]] = field(
        default_factory=lambda: {e: {} for e in ENTITIES}
    )  # entity -> id -> column values
    keys: dict[str, tuple[Entity, str]] = field(default_factory=dict)  # source key -> (entity, id)
    provenance: dict[str, dict[str, str]] = field(default_factory=dict)  # contact id -> field -> source key
    merged: dict[str, str] = field(default_factory=dict)  # merged-away contact id -> the id it went into
    # The entities and columns this target stores. A SQL target holds everything; an API target may hold less,
    # and plans only compare what it holds.
    holds: dict[Entity, tuple[str, ...]] = field(default_factory=lambda: {e: columns(e) for e in ENTITIES})

    def fingerprint(self) -> str:
        """A hash of everything a plan depends on. Apply refuses a plan whose target has changed since."""
        h = hashlib.sha256()
        for e in ENTITIES:
            for rid in sorted(self.records[e]):
                h.update(rid.encode())
                h.update(json.dumps(encode(self.records[e][rid]), sort_keys=True, default=str).encode())
        h.update(json.dumps(sorted(self.keys.items())).encode())
        return h.hexdigest()[:16]


@dataclass
class ApplyResult:
    run_id: str
    applied: int
    skipped: int  # already in the ledger: applied by an earlier, interrupted run of this plan


class Target(Protocol):
    url: str

    def snapshot(self) -> TargetState: ...

    def applied_ops(self, plan_id: str) -> set[str]: ...

    def apply(self, plan: Any, run_id: str) -> ApplyResult: ...

    def runs(self) -> list[dict[str, Any]]: ...

    def close(self) -> None: ...
