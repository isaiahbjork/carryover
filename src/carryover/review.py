"""`carryover review`: the review page on localhost, writing each decision to decisions.yml as it's made.

Bound to 127.0.0.1 only. The next `carryover plan` reads decisions.yml: "same" joins the two records whatever their
score, "different" keeps them apart for good.
"""

from __future__ import annotations

import datetime as dt
import getpass
import json
import shutil
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from carryover.match.cluster import Decision, Decisions
from carryover.pipeline import Workspace
from carryover.site import ASSETS, review_page


def make_server(ws: Workspace, port: int) -> ThreadingHTTPServer:
    """The review page and its two endpoints, bound to 127.0.0.1 (port 0 picks a free one)."""
    queue_path = ws.dir / "review.json"
    if not queue_path.exists():
        raise SystemExit("No review queue yet. Run: carryover plan")
    site = ws.dir / "review-site"
    shutil.copytree(ASSETS, site / "assets", dirs_exist_ok=True)
    mt = ws.mapping.matching
    (site / "index.html").write_text(review_page(json.loads(queue_path.read_text()), "", mt.merge_at, mt.review_at))
    by = getpass.getuser()
    hosts: set[str] = set()  # filled in once the port is bound

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:  # quiet
            pass

        def _json(self, code: int, body: Any) -> None:
            data = json.dumps(body, default=str).encode()
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _trusted(self, write: bool) -> bool:
            """Only this page may use the API. The Host check stops DNS rebinding; on writes, the JSON content type
            (which a form or a no-cors fetch can't send) and the Origin check stop any other site in the same browser
            from posting decisions."""
            if self.headers.get("host") not in hosts:
                return False
            if not write:
                return True
            origin = self.headers.get("origin")
            json_body = (self.headers.get("content-type") or "").split(";")[0].strip() == "application/json"
            return json_body and (origin is None or origin.removeprefix("http://") in hosts)

        def do_GET(self) -> None:  # noqa: N802
            if not self._trusted(write=False):
                self._json(403, {"error": "forbidden"})
                return
            if self.path.startswith("/api/decisions"):
                d = Decisions.load(ws.decisions_path)
                self._json(
                    200,
                    {
                        "path": str(ws.decisions_path),
                        "by": by,
                        "decisions": [x.model_dump(mode="json") for x in d.items],
                    },
                )
                return
            super().do_GET()

        def do_POST(self) -> None:  # noqa: N802
            if not self.path.startswith("/api/decide"):
                self._json(404, {"error": "not found"})
                return
            if not self._trusted(write=True):
                self._json(403, {"error": "decisions are only taken from this review page"})
                return
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
            except ValueError:
                body = None
            if not (
                isinstance(body, dict)
                and isinstance(body.get("a"), str)
                and isinstance(body.get("b"), str)
                and body.get("decision") in ("same", "different", "", None)  # empty clears the pair
            ):
                self._json(400, {"error": "expected JSON with a, b and a decision of same, different or empty"})
                return
            d = Decisions.load(ws.decisions_path)
            pair = {body["a"], body["b"]}
            d.items = [x for x in d.items if {x.a, x.b} != pair]
            if body.get("decision") in ("same", "different"):
                d.items.append(
                    Decision(
                        a=body["a"],
                        b=body["b"],
                        decision=body["decision"],
                        by=body.get("by") or by,
                        at=dt.datetime.now().replace(microsecond=0),
                    )
                )
            d.save(ws.decisions_path)
            self._json(200, {"ok": True, "decided": len(d.items)})

    httpd = ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, directory=str(site)))
    bound = httpd.server_address[1]
    hosts.update({f"127.0.0.1:{bound}", f"localhost:{bound}"})
    return httpd


def serve(ws: Workspace, port: int) -> None:
    httpd = make_server(ws, port)
    print(f"Review queue: http://127.0.0.1:{port}/  (decisions go to {ws.decisions_path}; Ctrl-C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
