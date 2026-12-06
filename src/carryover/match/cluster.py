"""From scored pairs to clusters: one cluster per person.

Merge edges are joined strongest first. An edge that would put two records with different first names in one
cluster (directly or through a chain: A=B by email, B=C by phone, but A is "Mary" and C is "Mark") is not joined;
it goes to the review queue with the reason. A person's decisions (decisions.yml) come first: "same" joins two
records whatever the score, "different" keeps them apart for good.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from carryover.config import ConfigError
from carryover.match.names import first_key
from carryover.match.score import Index, Score, names_conflict


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    a: str
    b: str
    decision: Literal["same", "different"]
    by: str
    at: datetime
    note: str = ""


@dataclass
class Decisions:
    items: list[Decision] = field(default_factory=list)

    def pairs(self, kind: str) -> set[frozenset[str]]:
        return {frozenset((d.a, d.b)) for d in self.items if d.decision == kind}

    @classmethod
    def load(cls, path: Path) -> Decisions:
        if not path.exists():
            return cls()
        try:
            raw = yaml.safe_load(path.read_text()) or []
            return cls([Decision.model_validate(x) for x in raw])
        except (yaml.YAMLError, ValidationError) as e:
            raise ConfigError(f"{path.name} is not a list of decisions (a, b, decision, by, at): {e}") from None

    def save(self, path: Path) -> None:
        rows = [d.model_dump(mode="json", exclude_defaults=True) for d in self.items]
        path.write_text(
            "# Review decisions: which records are the same person. Written by `carryover review`; safe to edit.\n"
            + (yaml.safe_dump(rows, sort_keys=False, allow_unicode=True) if rows else "[]\n")
        )


@dataclass
class ReviewItem:
    score: Score
    why: str
    left: list[str]  # the cluster each side is in now
    right: list[str]


class UnionFind:
    def __init__(self, keys: list[str]):
        self.parent = {k: k for k in keys}
        self.members = {k: [k] for k in keys}

    def find(self, k: str) -> str:
        while self.parent[k] != k:
            self.parent[k] = self.parent[self.parent[k]]
            k = self.parent[k]
        return k

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if len(self.members[ra]) < len(self.members[rb]):
            ra, rb = rb, ra
        self.parent[rb] = ra
        self.members[ra] += self.members.pop(rb)


def cluster(idx: Index, scores: list[Score], decisions: Decisions) -> tuple[list[list[str]], list[ReviewItem]]:
    uf = UnionFind(sorted(idx.views))
    same, different = decisions.pairs("same"), decisions.pairs("different")
    decided = same | different

    def firsts(root: str) -> set[str]:
        return {first_key(idx.views[k].first) for k in uf.members[root]}

    def blocker(ra: str, rb: str, forced: bool) -> tuple[str, str] | None:
        fa, fb = firsts(ra), firsts(rb)
        for x in uf.members[ra]:
            for y in uf.members[rb]:
                if frozenset((x, y)) in different:
                    return x, y
                if forced or frozenset((x, y)) in same or not names_conflict(idx.views[x], idx.views[y]):
                    continue
                # A person already put both of these first names in one record (Rebecca and "Beky"): not a new doubt.
                if first_key(idx.views[x].first) in fb or first_key(idx.views[y].first) in fa:
                    continue
                return x, y
        return None

    held: list[ReviewItem] = []
    for d in decisions.items:
        if d.decision == "same" and d.a in uf.parent and d.b in uf.parent:
            ra, rb = uf.find(d.a), uf.find(d.b)
            if ra != rb and blocker(ra, rb, forced=True) is None:
                uf.union(d.a, d.b)

    for s in sorted((s for s in scores if s.decision == "merge"), key=lambda s: (-s.points, s.a, s.b)):
        ra, rb = uf.find(s.a), uf.find(s.b)
        if ra == rb:
            continue
        hit = blocker(ra, rb, forced=False)
        if hit is None:
            uf.union(s.a, s.b)
        elif frozenset((s.a, s.b)) not in decided:
            x, y = hit
            held.append(ReviewItem(s, f"would put {x} and {y} in one record, and their first names differ", [], []))

    review: dict[tuple[str, str], ReviewItem] = {}
    candidates = held + [
        ReviewItem(
            s, "first names differ: never merged without a person" if s.conflict else "score in the review band", [], []
        )
        for s in scores
        if s.decision == "review" and frozenset((s.a, s.b)) not in decided
    ]
    for item in candidates:
        ra, rb = uf.find(item.score.a), uf.find(item.score.b)
        if ra == rb:
            continue
        k = (min(ra, rb), max(ra, rb))
        if k not in review or item.score.points > review[k].score.points:
            item.left, item.right = sorted(uf.members[ra]), sorted(uf.members[rb])
            review[k] = item

    clusters = sorted((sorted(m) for m in uf.members.values()), key=lambda m: m[0])
    items = sorted(review.values(), key=lambda i: (-i.score.points, i.score.a, i.score.b))
    return clusters, items
