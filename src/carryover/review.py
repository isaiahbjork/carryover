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


def serve(ws: Workspace, port: int) -> None:
    queue_path = ws.dir / "review.json"
    if not queue_path.exists():
        raise SystemExit("No review queue yet. Run: carryover plan")
    site = ws.dir / "review-site"
    shutil.copytree(ASSETS, site / "assets", dirs_exist_ok=True)
    (site / "index.html").write_text(review_page(json.loads(queue_path.read_text()), ""))
    by = getpass.getuser()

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

        def do_GET(self) -> None:  # noqa: N802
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
            body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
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
    print(f"Review queue: http://127.0.0.1:{port}/  (decisions go to {ws.decisions_path}; Ctrl-C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
