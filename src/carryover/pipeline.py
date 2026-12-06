"""The steps in order: stage -> match -> cluster -> survivorship -> plan. The CLI, the report and the tests all go
through here."""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from carryover import config, stage
from carryover.match.cluster import Decisions, ReviewItem, cluster
from carryover.match.score import Index, Score, build_index, candidate_pairs, score_all
from carryover.plan import Plan, make_plan
from carryover.schema import Entity, encode
from carryover.stage import Record, Reject
from carryover.state import State
from carryover.survive import Golden, survive
from carryover.targets.base import Target


@dataclass
class Workspace:
    mapping: config.Mapping

    @classmethod
    def open(cls, mapping_path: Path) -> Workspace:
        return cls(config.load(mapping_path))

    @property
    def root(self) -> Path:
        return self.mapping.root

    @property
    def dir(self) -> Path:
        d = self.root / ".carryover"
        d.mkdir(exist_ok=True)
        return d

    @property
    def decisions_path(self) -> Path:
        return self.root / "decisions.yml"

    def state(self) -> State:
        return State(self.dir / "state.duckdb")

    def target(self, url: str | None = None) -> Target:
        url = url or self.mapping.target
        if url.startswith("hubspot://"):
            from carryover.targets.hubspot import HubSpotTarget

            return HubSpotTarget.from_env(url, self.dir)
        from carryover.targets.sql import SqlTarget

        return SqlTarget(url, self.root)


@dataclass
class Matched:
    records: dict[Entity, list[Record]]
    rejects: list[Reject]
    index: Index
    scores: list[Score]
    clusters: list[list[str]]
    review: list[ReviewItem]
    goldens: list[Golden]


def stage_into(ws: Workspace, st: State, delta: Path | None = None) -> dict[str, Any]:
    """Stage the exports (or a delta folder, past the watermarks) into the workspace."""
    label = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%S")
    if delta is None:
        staged = stage.stage(ws.mapping)
        counts = st.save(staged, "full", str(ws.mapping.data_dir), label)
    else:
        staged = stage.stage(ws.mapping, data_dir=delta.resolve(), since=st.watermarks(), known=st.versions())
        counts = st.save(staged, "delta", str(delta), label)
    return {
        "rows_read": sum(staged.rows_read.values()),
        "already_staged": sum(staged.already_staged.values()),
        "rejected": len(staged.rejects),
        **counts,
    }


def match(ws: Workspace, st: State, decisions: Decisions | None = None) -> Matched:
    """Score, cluster and survive. Uses decisions.yml unless `decisions` is given (eval passes none, to score the
    matcher on its own)."""
    records = st.records()
    rejects = st.rejects()
    cfg = ws.mapping.matching
    idx = build_index(records["contacts"])
    scores = score_all(idx, cfg, candidate_pairs(idx, cfg))
    clusters, review = cluster(idx, scores, Decisions.load(ws.decisions_path) if decisions is None else decisions)
    by_key = {r.key: r for r in records["contacts"]}
    goldens = [survive([by_key[k] for k in c], ws.mapping.survivorship) for c in clusters]
    return Matched(records, rejects, idx, scores, clusters, review, goldens)


def plan(ws: Workspace, m: Matched, target: Target) -> Plan:
    rejected = {r.key: r.reason for r in m.rejects}
    return make_plan(m.goldens, m.records, rejected, target.snapshot(), target.url)


def review_json(m: Matched) -> list[dict[str, Any]]:
    """The review queue as the review page reads it: both sides' records, the score and every reason."""
    recs = {r.key: r for r in m.records["contacts"]}

    def side(keys: list[str]) -> list[dict[str, Any]]:
        return [
            {"key": k, "source": recs[k].source, "values": encode(recs[k].values), "raw": recs[k].raw} for k in keys
        ]

    return [
        {
            "a": i.score.a,
            "b": i.score.b,
            "points": i.score.points,
            "reasons": i.score.reasons,
            "why": i.why,
            "conflict": i.score.conflict,
            "left": side(i.left),
            "right": side(i.right),
        }
        for i in m.review
    ]


def write_review(ws: Workspace, m: Matched) -> Path:
    path = ws.dir / "review.json"
    path.write_text(json.dumps(review_json(m), ensure_ascii=False, indent=1, default=str) + "\n")
    return path
