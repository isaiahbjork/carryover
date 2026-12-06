"""A test double for the slice of HubSpot's CRM API the adapter uses, answering in the shapes of the fixtures in
tests/fixtures/hubspot. It enforces what the real API would: a bearer token, at most 100 inputs per batch, string
property values, an existing unique property for idProperty, and one record per unique value. Batch endpoints answer
207 (multi-status) with `results` and `errors` when only some inputs work, as the API reference documents."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs

import httpx

NOW = "2026-12-06T16:40:12.284Z"


class HubSpotDouble:
    def __init__(self, token: str = "pat-test") -> None:
        self.token = token
        self.objects: dict[str, dict[str, dict[str, Any]]] = {"contacts": {}, "deals": {}}
        self.properties: dict[str, dict[str, dict[str, Any]]] = {"contacts": {}, "deals": {}}
        self.associations: set[tuple[str, str]] = set()  # (deal id, contact id)
        self.merges: list[tuple[str, str]] = []
        self.requests: list[httpx.Request] = []
        self.responses: list[httpx.Response] = []
        self.next_id = 500
        self.fail: Callable[[httpx.Request], httpx.Response | None] | None = None  # inject 429s or outages
        self.reject: Callable[[dict[str, Any]], str | None] | None = None  # per batch input: an error message, or None

    def transport(self) -> httpx.MockTransport:
        def record(req: httpx.Request) -> httpx.Response:
            res = self.handle(req)
            self.responses.append(res)
            return res

        return httpx.MockTransport(record)

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if req.headers.get("authorization") != f"Bearer {self.token}":
            return httpx.Response(401, json={"status": "error", "message": "Authentication credentials not found."})
        if self.fail and (injected := self.fail(req)) is not None:
            return injected
        parts = req.url.path.strip("/").split("/")
        body = json.loads(req.content) if req.content else None
        if parts[:3] == ["crm", "v3", "properties"]:
            return self.property(req.method, parts[3], parts[4] if len(parts) > 4 else None, body)
        if parts[:3] == ["crm", "v3", "objects"] and len(parts) == 4 and req.method == "GET":
            return self.list(parts[3], parse_qs(req.url.query.decode()))
        if parts[:3] == ["crm", "v3", "objects"] and parts[4:] == ["batch", "upsert"]:
            return self.upsert(parts[3], body)
        if parts[:3] == ["crm", "v3", "objects"] and parts[4:] == ["batch", "read"]:
            return self.read(parts[3], body)
        if parts == ["crm", "v3", "objects", "contacts", "merge"]:
            return self.merge(body)
        if parts == ["crm", "v4", "associations", "deals", "contacts", "batch", "associate", "default"]:
            for i in body["inputs"]:
                self.associations.add((i["from"]["id"], i["to"]["id"]))
            return httpx.Response(200, json={"status": "COMPLETE", "results": [], "startedAt": NOW, "completedAt": NOW})
        return httpx.Response(404, json={"status": "error", "message": f"no route {req.method} {req.url.path}"})

    def property(self, method: str, obj: str, name: str | None, body: Any) -> httpx.Response:
        if method == "GET":
            p = self.properties[obj].get(name or "")
            return (
                httpx.Response(200, json=p) if p else httpx.Response(404, json={"message": "Property does not exist"})
            )
        assert {"name", "label", "type", "fieldType", "groupName"} <= set(body)
        self.properties[obj][body["name"]] = body
        return httpx.Response(201, json=body)

    def list(self, obj: str, q: dict[str, list[str]]) -> httpx.Response:
        limit = int(q.get("limit", ["10"])[0])
        assert limit <= 100
        props = q.get("properties", [""])[0].split(",")
        ids = sorted(self.objects[obj], key=int)
        after = q.get("after", [None])[0]
        if after:
            ids = [i for i in ids if int(i) >= int(after)]
        page, rest = ids[:limit], ids[limit:]
        results = [
            {
                "id": i,
                "properties": {p: self.objects[obj][i].get(p) for p in props} | {"hs_object_id": i},
                "createdAt": NOW,
                "updatedAt": NOW,
                "archived": False,
            }
            for i in page
        ]
        out: dict[str, Any] = {"results": results}
        if rest:
            out["paging"] = {"next": {"after": rest[0], "link": f"?after={rest[0]}"}}
        return httpx.Response(200, json=out)

    def upsert(self, obj: str, body: Any) -> httpx.Response:
        inputs = body["inputs"]
        if len(inputs) > 100:
            return httpx.Response(400, json={"status": "error", "message": "Batch size must be 100 or fewer"})
        results, errors = [], []
        for i in inputs:
            if self.reject and (why := self.reject(i)):
                errors.append(
                    {"status": "error", "category": "VALIDATION_ERROR", "message": why, "context": {"id": [i["id"]]}}
                )
                continue
            prop = i["idProperty"]
            spec = self.properties[obj].get(prop)
            if not spec or not spec.get("hasUniqueValue"):
                return httpx.Response(400, json={"status": "error", "message": f"{prop} is not a unique property"})
            assert all(isinstance(v, str) for v in i["properties"].values()), "HubSpot property values are strings"
            match = [k for k, o in self.objects[obj].items() if o.get(prop) == i["id"]]
            email = i["properties"].get("email")
            if (
                obj == "contacts"
                and email
                and any(o.get("email") == email for k, o in self.objects[obj].items() if k not in match)
            ):
                return httpx.Response(409, json={"status": "error", "message": "Contact already exists"})
            new = not match
            oid = match[0] if match else str(self.next_id)
            if new:
                self.next_id += 1
                self.objects[obj][oid] = {}
            self.objects[obj][oid].update(i["properties"] | {prop: i["id"]})
            results.append(
                {
                    "id": oid,
                    "properties": dict(self.objects[obj][oid]),
                    "createdAt": NOW,
                    "updatedAt": NOW,
                    "archived": False,
                    "new": new,
                }
            )
        return self.batch(results, errors)

    def batch(self, results: list[dict[str, Any]], errors: list[dict[str, Any]]) -> httpx.Response:
        body: dict[str, Any] = {"status": "COMPLETE", "results": results, "startedAt": NOW, "completedAt": NOW}
        if errors:
            body |= {"numErrors": len(errors), "errors": errors}
        return httpx.Response(207 if errors else 200, json=body)

    def read(self, obj: str, body: Any) -> httpx.Response:
        prop, inputs = body.get("idProperty", "hs_object_id"), body["inputs"]
        if len(inputs) > 100:
            return httpx.Response(400, json={"status": "error", "message": "Batch size must be 100 or fewer"})
        results, errors = [], []
        for i in inputs:
            hit = [k for k, o in self.objects[obj].items() if str(o.get(prop, "")).lower() == str(i["id"]).lower()]
            if not hit:
                errors.append(
                    {
                        "status": "error",
                        "category": "OBJECT_NOT_FOUND",
                        "message": "Could not get some CONTACT objects, they may be deleted or not exist.",
                        "context": {"ids": [i["id"]]},
                    }
                )
                continue
            o = self.objects[obj][hit[0]]
            props = {p: o.get(p) for p in body.get("properties", [])} | {"hs_object_id": hit[0]}
            results.append({"id": hit[0], "properties": props, "createdAt": NOW, "updatedAt": NOW, "archived": False})
        return self.batch(results, errors)

    def merge(self, body: Any) -> httpx.Response:
        keep, gone = body["primaryObjectId"], body["objectIdToMerge"]
        contacts = self.objects["contacts"]
        if keep not in contacts or gone not in contacts:
            return httpx.Response(404, json={"status": "error", "message": "Object not found"})
        # The primary keeps its values; empty ones are filled from the merged contact. Associations move over.
        for k, v in contacts.pop(gone).items():
            if not contacts[keep].get(k):
                contacts[keep][k] = v
        self.associations = {(d, keep if c == gone else c) for d, c in self.associations}
        self.merges.append((keep, gone))
        return httpx.Response(200, json={"id": keep, "properties": contacts[keep], "archived": False})
