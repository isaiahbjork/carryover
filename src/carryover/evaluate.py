"""Score the clusters against labeled truth (truth.csv: which person each source row really is).

Pairwise precision and recall: of the record pairs put together, how many are the same person; of the pairs that
are the same person, how many were put together. Reported twice: as merged automatically, and as it would stand if
a person answered the review queue correctly. Recall is also broken down by what was planted between the rows, so
the report says which kinds of mess the matcher misses.
"""

from __future__ import annotations

import csv
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from carryover.match.cluster import ReviewItem


def pairs_in(groups: list[list[str]]) -> int:
    return sum(len(g) * (len(g) - 1) // 2 for g in groups)


@dataclass
class PR:
    precision: float
    recall: float
    true_pairs: int
    found_pairs: int
    correct_pairs: int

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p + r else 0.0


@dataclass
class Eval:
    records: int
    people: int
    people_with_dupes: int
    auto: PR
    reviewed: PR
    review_items: int
    review_true: int  # review items that really are one person
    by_tag: list[tuple[str, int, int]]  # (planted tag, records, fully joined)
    false_merges: list[list[str]] = field(default_factory=list)
    missed: list[tuple[str, list[str]]] = field(default_factory=list)  # (person, keys left apart)


def load_truth(path: Path) -> tuple[dict[str, str], dict[str, set[str]]]:
    person: dict[str, str] = {}
    tags: dict[str, set[str]] = {}
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            k = f"{row['source']}:{row['source_id']}"
            person[k] = row["person_id"]
            tags[k] = set(filter(None, row["planted"].split(";")))
    return person, tags


def pr(groups: list[list[str]], person: dict[str, str]) -> PR:
    truth: dict[str, list[str]] = defaultdict(list)
    for g in groups:
        for k in g:
            truth[person[k]].append(k)
    correct = sum(pairs_in([[k for k in g if person[k] == p] for p in {person[k] for k in g}]) for g in groups)
    found, true = pairs_in(groups), pairs_in(list(truth.values()))
    return PR(correct / found if found else 1.0, correct / true if true else 1.0, true, found, correct)


def evaluate(clusters: list[list[str]], review: list[ReviewItem], truth_path: Path) -> Eval:
    person, tags = load_truth(truth_path)
    groups = [[k for k in c if k in person and person[k] != "internal"] for c in clusters]
    groups = [g for g in groups if g]
    keys = {k for g in groups for k in g}

    # The same clusters after a person answers every review item correctly.
    where = {k: i for i, g in enumerate(groups) for k in g}
    parent = list(range(len(groups)))

    def find(i: int) -> int:
        while parent[i] != i:
            i = parent[i]
        return i

    review_true = 0
    for item in review:
        a, b = item.score.a, item.score.b
        if a in where and b in where and person[a] == person[b]:
            review_true += 1
            parent[find(where[a])] = find(where[b])
    merged: dict[int, list[str]] = defaultdict(list)
    for i, g in enumerate(groups):
        merged[find(i)] += g

    by_person: dict[str, list[str]] = defaultdict(list)
    for k in keys:
        by_person[person[k]].append(k)
    tag_total: Counter[str] = Counter()
    tag_joined: Counter[str] = Counter()
    for k in keys:
        mates = by_person[person[k]]
        if len(mates) < 2:
            continue
        joined = set(mates) <= set(groups[where[k]])
        for t in tags[k] or {"(none)"}:
            tag_total[t] += 1
            tag_joined[t] += joined

    false_merges = [g for g in groups if len({person[k] for k in g}) > 1]
    missed = []
    for p, ks in sorted(by_person.items()):
        if len({where[k] for k in ks}) > 1:
            missed.append((p, sorted(ks)))

    return Eval(
        records=len(keys),
        people=len(by_person),
        people_with_dupes=sum(len(v) > 1 for v in by_person.values()),
        auto=pr(groups, person),
        reviewed=pr(list(merged.values()), person),
        review_items=len(review),
        review_true=review_true,
        by_tag=sorted(((t, n, tag_joined[t]) for t, n in tag_total.items()), key=lambda x: (x[2] / x[1], -x[1])),
        false_merges=false_merges,
        missed=missed,
    )
