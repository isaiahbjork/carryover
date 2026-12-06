"""HubSpot target: contacts and deals through the CRM v3 API, keyed by a unique custom property.

Every record carryover writes carries `carryover_id` (a unique-value property), so a write is a batch upsert by that
id: retrying a batch, or re-running a plan, updates the same record instead of making a second one. Merges use
HubSpot's own merge endpoint, so the merged contact's history and associations move with it. Deals are associated
with their contact through the v4 default association.

Built against the request and response shapes in HubSpot's API reference and tested against a test double that
follows them (tests/hubspot_double.py). It has not been run against a live portal. Notes are not written to HubSpot
by this adapter; use a SQL target for them.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import time
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

from carryover.plan import Op, Plan
from carryover.schema import Entity
from carryover.targets.base import ApplyResult, TargetError, TargetState
from carryover.targets.sql import StalePlan

API = "https://api.hubapi.com"
BATCH = 100  # HubSpot's limit for batch endpoints

# carryover field -> HubSpot property
PROPS: dict[Entity, dict[str, str]] = {
    "contacts": {
        "first_name": "firstname",
        "last_name": "lastname",
        "email": "email",
        "phone": "phone",
        "mobile": "mobilephone",
        "company": "company",
        "title": "jobtitle",
        "city": "city",
        "region": "state",
        "country": "country",
        "lifecycle_stage": "lifecyclestage",
    },
    "deals": {
        "title": "dealname",
        "amount": "amount",
        "currency": "deal_currency_code",
        "close_date": "closedate",
        "stage": "dealstage",
        "pipeline": "pipeline",
    },
}
# Properties carryover adds, per object type. carryover_id must hold unique values.
CUSTOM = {
    "contacts": [
        "carryover_id",
        "carryover_keys",
        "carryover_additional_emails",
        "carryover_additional_phones",
        "carryover_provenance",
    ],
    "deals": ["carryover_id", "carryover_keys", "carryover_contact"],
}
GROUP = {"contacts": "contactinformation", "deals": "dealinformation"}

# HubSpot's internal lifecycle values are the labels lowercased without spaces.
LIFECYCLE = [
    "Subscriber",
    "Lead",
    "Marketing Qualified Lead",
    "Sales Qualified Lead",
    "Opportunity",
    "Customer",
    "Evangelist",
    "Other",
]


def _internal(label: str) -> str:
    return label.lower().replace(" ", "")


class HubSpotError(TargetError):
    pass


class HubSpotTarget:
    def __init__(
        self,
        token: str,
        ledger_dir: Path,
        stages: dict[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
        base_url: str = API,
        pause: float = 1.0,
    ):
        self.url = "hubspot://"
        self.http = httpx.Client(
            base_url=base_url,
            transport=transport,
            timeout=30,
            headers={"authorization": f"Bearer {token}", "content-type": "application/json"},
        )
        self.ledger = ledger_dir / "hubspot-ledger.jsonl"
        self.stages = stages or {}  # carryover stage -> HubSpot dealstage id
        self.pause = pause

    @classmethod
    def from_env(cls, url: str, ledger_dir: Path) -> HubSpotTarget:
        token = os.environ.get("HUBSPOT_TOKEN")
        if not token:
            raise HubSpotError(
                "set HUBSPOT_TOKEN to a private app token with crm.objects.contacts/deals read and write"
            )
        stages = json.loads(os.environ.get("HUBSPOT_DEAL_STAGES", "{}"))
        return cls(token, ledger_dir, stages)

    def close(self) -> None:
        self.http.close()

    # -- HTTP with HubSpot's rate limits in mind
    def call(self, method: str, path: str, body: Any = None, params: dict[str, Any] | None = None) -> httpx.Response:
        for attempt in range(6):
            r = self.http.request(method, path, json=body, params=params)
            if r.status_code == 429 or r.status_code >= 500:
                wait = float(r.headers.get("retry-after", 0)) or self.pause * 2**attempt
                time.sleep(min(wait, 30))
                continue
            return r
        raise HubSpotError(f"{method} {path}: still failing after retries ({r.status_code})")

    def ok(self, r: httpx.Response) -> dict[str, Any]:
        """The body of a successful response. A batch endpoint answers 207 when only some inputs worked; the caller
        reads `results` and `errors` for those."""
        if r.status_code >= 300:
            try:
                msg = r.json().get("message", r.text)
            except ValueError:
                msg = r.text
            raise HubSpotError(f"{r.request.method} {r.request.url.path}: {r.status_code} {msg}")
        return r.json() if r.content else {}

    # -- setup
    def setup(self) -> list[str]:
        """Create carryover's custom properties where they don't exist yet. Returns the ones created."""
        made = []
        for obj, names in CUSTOM.items():
            for name in names:
                if self.call("GET", f"/crm/v3/properties/{obj}/{name}").status_code == 200:
                    continue
                body = {
                    "name": name,
                    "label": name.replace("_", " "),
                    "type": "string",
                    "fieldType": "textarea" if name != "carryover_id" else "text",
                    "groupName": GROUP[obj],
                    "hasUniqueValue": name == "carryover_id",
                }
                self.ok(self.call("POST", f"/crm/v3/properties/{obj}", body))
                made.append(f"{obj}.{name}")
        return made

    # -- reading
    def _all(self, obj: str, props: list[str]) -> Iterator[dict[str, Any]]:
        after = None
        while True:
            params: dict[str, Any] = {"limit": 100, "properties": ",".join(props), "archived": "false"}
            if after:
                params["after"] = after
            page = self.ok(self.call("GET", f"/crm/v3/objects/{obj}", params=params))
            yield from page.get("results", [])
            after = page.get("paging", {}).get("next", {}).get("after")
            if not after:
                return

    def snapshot(self) -> TargetState:
        st = TargetState()
        st.holds = {
            "contacts": (*PROPS["contacts"], "additional_emails", "additional_phones"),
            "deals": (*PROPS["deals"], "contact_id"),
        }
        self._hs_ids: dict[str, str] = {}  # carryover id -> HubSpot object id
        labels = {_internal(x): x for x in LIFECYCLE}
        stage_back = {v: k for k, v in self.stages.items()}
        for obj in ("contacts", "deals"):
            entity: Entity = obj
            for o in self._all(obj, [*PROPS[entity].values(), *CUSTOM[obj]]):
                p = o.get("properties", {})
                rid = p.get("carryover_id")
                if not rid:
                    continue  # not created by carryover
                self._hs_ids[rid] = o["id"]
                v: dict[str, Any] = {f: p.get(prop) or None for f, prop in PROPS[entity].items()}
                if entity == "contacts":
                    v["lifecycle_stage"] = labels.get(v["lifecycle_stage"] or "", v["lifecycle_stage"])
                    v["additional_emails"] = _list(p.get("carryover_additional_emails"))
                    v["additional_phones"] = _list(p.get("carryover_additional_phones"))
                    st.provenance[rid] = json.loads(p.get("carryover_provenance") or "{}")
                else:
                    v["amount"] = Decimal(v["amount"]).quantize(Decimal("0.01")) if v["amount"] else None
                    v["close_date"] = dt.date.fromisoformat(v["close_date"][:10]) if v["close_date"] else None
                    v["stage"] = stage_back.get(v["stage"] or "", v["stage"])
                    v["contact_id"] = p.get("carryover_contact") or None
                st.records[entity][rid] = v
                for k in _list(p.get("carryover_keys")):
                    st.keys[k] = (entity, rid)
        st.merged = {r["id"]: r["into"] for r in self._ledger() if r.get("merged")}
        return st

    # -- writing
    def _props(self, entity: Entity, o: Op, full: dict[str, Any]) -> dict[str, str]:
        out: dict[str, str] = {}
        for f, prop in PROPS[entity].items():
            if f not in o.values:
                continue
            v = o.values[f]
            if f == "lifecycle_stage" and v:
                v = _internal(str(v))
            elif f == "stage" and v:
                v = self.stages.get(str(v), v)
            elif isinstance(v, dt.date):
                v = v.isoformat()
            out[prop] = "" if v is None else str(v)
        if entity == "contacts":
            for f in ("additional_emails", "additional_phones"):
                if f in o.values:
                    out[f"carryover_{f}"] = ";".join(o.values[f] or [])
            out["carryover_provenance"] = json.dumps(o.provenance or full.get("provenance", {}), sort_keys=True)
        elif "contact_id" in o.values:
            out["carryover_contact"] = o.values["contact_id"] or ""
        out["carryover_keys"] = ";".join(sorted(full["keys"]))
        return out

    def _ledger(self) -> list[dict[str, Any]]:
        if not self.ledger.exists():
            return []
        return [json.loads(line) for line in self.ledger.read_text().splitlines() if line.strip()]

    def _log(self, rows: list[dict[str, Any]]) -> None:
        with self.ledger.open("a") as f:
            for r in rows:
                f.write(json.dumps(r, default=str) + "\n")

    def applied_ops(self, plan_id: str) -> set[str]:
        return {r["op_id"] for r in self._ledger() if r.get("plan_id") == plan_id and "op_id" in r}

    def runs(self) -> list[dict[str, Any]]:
        return [r for r in self._ledger() if "run_id" in r and "op_id" not in r]

    def _check_emails(self, state: TargetState, plan: Plan) -> None:
        """HubSpot allows one contact per email address. Two records that share one are a review pair to settle
        before the move, so stop here and say which, instead of failing halfway through a batch."""
        email = {rid: v.get("email") for rid, v in state.records["contacts"].items()}
        for o in plan.ops:
            if o.entity != "contacts":
                continue
            if o.action == "merge":
                email.pop(o.id, None)
            elif "email" in o.values or o.action == "create":
                email[o.id] = o.values.get("email")
        owners: dict[str, list[str]] = {}
        for rid, e in email.items():
            if e:
                owners.setdefault(e.lower(), []).append(rid)
        clash = {e: ids for e, ids in owners.items() if len(ids) > 1}
        if clash:
            lines = [f"{e}: {', '.join(sorted(ids))}" for e, ids in sorted(clash.items())]
            raise HubSpotError(
                "HubSpot keeps one contact per email, and these records share one. Decide them in "
                "`carryover review` (same or different people), plan again, then apply:\n  " + "\n  ".join(lines)
            )
        # Contacts carryover didn't create are not in the snapshot; ask the portal for the emails about to be written.
        writing = sorted(
            {o.values["email"].lower() for o in plan.ops if o.entity == "contacts" and o.values.get("email")}
        )
        taken = []
        for i in range(0, len(writing), BATCH):
            body = {
                "idProperty": "email",
                "inputs": [{"id": e} for e in writing[i : i + BATCH]],
                "properties": ["email", "carryover_id"],
            }
            res = self.ok(self.call("POST", "/crm/v3/objects/contacts/batch/read", body))  # 207: some not found
            for r in res.get("results", []):
                p = r.get("properties", {})
                if not p.get("carryover_id"):
                    taken.append(f"{p.get('email')}: HubSpot contact {r['id']}")
        if taken:
            raise HubSpotError(
                "these emails already belong to HubSpot contacts that carryover didn't create, so writing them would "
                "fail partway through. Merge or remove those contacts in HubSpot, or map the email elsewhere, then "
                "apply again. Nothing was written:\n  " + "\n  ".join(taken)
            )

    def apply(self, plan: Plan, run_id: str) -> ApplyResult:
        done = self.applied_ops(plan.plan_id)
        state = self.snapshot()
        if not done and state.fingerprint() != plan.base:
            raise StalePlan("the target changed after this plan was made; run `carryover plan` again.")
        todo = [o for o in plan.ops if o.op_id not in done and o.entity in ("contacts", "deals")]
        self._check_emails(state, plan)
        keys: dict[str, set[str]] = {}
        for k, (_, rid) in state.keys.items():
            keys.setdefault(rid, set()).add(k)
        started = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")

        for o in [o for o in todo if o.action == "merge"]:
            into, loser = self._hs_ids[o.into or ""], self._hs_ids[o.id]
            res = self.ok(
                self.call("POST", "/crm/v3/objects/contacts/merge", {"primaryObjectId": into, "objectIdToMerge": loser})
            )
            self._hs_ids[o.into or ""] = str(res.get("id") or into)  # the merged record, for this run's associations
            self._hs_ids.pop(o.id, None)
            keys.setdefault(o.into or "", set()).update(keys.pop(o.id, set()))
            self._log(
                [
                    {
                        "plan_id": plan.plan_id,
                        "op_id": o.op_id,
                        "run_id": run_id,
                        "id": o.id,
                        "into": o.into,
                        "merged": True,
                    }
                ]
            )

        for entity in ("contacts", "deals"):
            writes = [o for o in todo if o.entity == entity and o.action in ("create", "update")]
            for i in range(0, len(writes), BATCH):
                chunk = writes[i : i + BATCH]
                inputs = []
                for o in chunk:
                    keys.setdefault(o.id, set()).update(o.keys)
                    inputs.append(
                        {
                            "idProperty": "carryover_id",
                            "id": o.id,
                            "properties": self._props(entity, o, {"keys": keys[o.id]}) | {"carryover_id": o.id},
                        }
                    )
                res = self.ok(self.call("POST", f"/crm/v3/objects/{entity}/batch/upsert", {"inputs": inputs}))
                written = set()
                for r in res.get("results", []):
                    self._hs_ids[r["properties"]["carryover_id"]] = r["id"]
                    written.add(r["properties"]["carryover_id"])
                if entity == "deals":
                    assoc = [
                        {"from": {"id": self._hs_ids[o.id]}, "to": {"id": self._hs_ids[o.values["contact_id"]]}}
                        for o in chunk
                        if o.id in written and o.values.get("contact_id") in self._hs_ids
                    ]
                    if assoc:
                        self.ok(
                            self.call(
                                "POST", "/crm/v4/associations/deals/contacts/batch/associate/default", {"inputs": assoc}
                            )
                        )
                # Only what HubSpot confirmed goes in the ledger, so a re-run retries the rest.
                self._log(
                    [{"plan_id": plan.plan_id, "op_id": o.op_id, "run_id": run_id} for o in chunk if o.id in written]
                )
                failed = [o.id for o in chunk if o.id not in written]
                if failed:
                    why = "; ".join(str(e.get("message", e)) for e in res.get("errors", [])[:5]) or "no reason given"
                    raise HubSpotError(
                        f"HubSpot wrote {len(written)} of {len(chunk)} {entity} in a batch ({why}). The ones written are "
                        f"in the ledger; fix the rest and apply again to retry only them: {', '.join(failed[:10])}"
                    )

        skipped = len(plan.ops) - len(todo)
        self._log(
            [
                {
                    "run_id": run_id,
                    "plan_id": plan.plan_id,
                    "started_at": started,
                    "status": "applied",
                    "finished_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
                    "applied": len(todo),
                    "skipped": skipped,
                    "counts": plan.counts(),
                }
            ]
        )
        return ApplyResult(run_id, len(todo), skipped)


def _list(v: str | None) -> list[str]:
    return [x for x in (v or "").split(";") if x]
