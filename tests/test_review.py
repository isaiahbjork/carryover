"""`carryover review` on localhost: it saves decisions from its own page, and refuses them from anywhere else."""

from __future__ import annotations

import threading
from collections.abc import Iterator

import httpx
import pytest

from carryover import pipeline
from carryover.match.cluster import Decisions
from carryover.pipeline import Workspace
from carryover.review import make_server

PAIR = {"a": "crm_a:3", "b": "crm_b:b3", "decision": "same", "by": "maya"}


@pytest.fixture
def server(small: Workspace) -> Iterator[str]:
    st = small.state()
    pipeline.stage_into(small, st)
    pipeline.write_review(small, pipeline.match(small, st))
    httpd = make_server(small, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_the_page_saves_a_decision(small: Workspace, server: str) -> None:
    page = httpx.get(server + "/")
    assert page.status_code == 200 and 'data-merge-at="7"' in page.text  # thresholds come from mapping.yml
    r = httpx.post(server + "/api/decide", json=PAIR, headers={"origin": server})
    assert r.status_code == 200
    [d] = Decisions.load(small.decisions_path).items
    assert (d.a, d.b, d.decision, d.by) == ("crm_a:3", "crm_b:b3", "same", "maya")


def test_an_unknown_decision_is_refused(small: Workspace, server: str) -> None:
    r = httpx.post(server + "/api/decide", json=PAIR | {"decision": "maybe"}, headers={"origin": server})
    assert r.status_code == 400
    assert not small.decisions_path.exists()


@pytest.mark.parametrize(
    "headers",
    [
        {"origin": "https://evil.example", "content-type": "application/json"},  # another site's fetch
        {"content-type": "text/plain"},  # a form or no-cors post, which can't send JSON's content type
        {"host": "evil.example", "content-type": "application/json"},  # DNS rebinding
    ],
)
def test_other_sites_cannot_post_decisions(small: Workspace, server: str, headers: dict[str, str]) -> None:
    r = httpx.post(server + "/api/decide", content=httpx.Request("POST", "/", json=PAIR).content, headers=headers)
    assert r.status_code == 403
    assert not small.decisions_path.exists()
