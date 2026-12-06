"""The static site: the reconciliation report, the last plan, the review queue, the accuracy numbers and the run
transcript, rendered from the workspace files that `plan`, `report` and `eval` wrote. No build step, no framework:
Python writes the HTML, and the review page adds a small script."""

from __future__ import annotations

import html
import json
import re
import shutil
from decimal import Decimal
from pathlib import Path
from typing import Any

from carryover.pipeline import Workspace

ASSETS = Path(__file__).parent / "assets"
REPO = "https://github.com/isaiahbjork/carryover"
PAGES = [
    ("index.html", "Report"),
    ("plan.html", "Plan"),
    ("review.html", "Review"),
    ("accuracy.html", "Accuracy"),
    ("run.html", "Run"),
]
MARK = (
    '<svg viewBox="0 0 20 20" aria-hidden="true"><rect x="1" y="1" width="18" height="18" rx="5" fill="#1a1a1a" '
    'stroke="#343434"/><path d="M6 7.5h8M6 12.5h8" stroke="#ec5c13" stroke-width="2.2" stroke-linecap="round"/>'
    '<path d="M11.5 5l2.5 2.5-2.5 2.5" fill="none" stroke="#ec5c13" stroke-width="2.2" stroke-linecap="round" '
    'stroke-linejoin="round"/></svg>'
)


def h(x: Any) -> str:
    return html.escape("" if x is None else str(x))


def n(x: Any) -> str:
    return f"{int(x):,}"


def pct(x: float) -> str:
    return f"{x:.1%}" if x else "0%"


def money(x: str | Decimal) -> str:
    return f"{Decimal(x):,.2f}"


def page(name: str, title: str, desc: str, body: str, base_url: str, extra_head: str = "") -> str:
    nav = "".join(f'<a href="{f}"{" aria-current=page" if f == name else ""}>{label}</a>' for f, label in PAGES)
    og = base_url.rstrip("/") + "/" if base_url else ""
    meta = f"""<meta name="description" content="{h(desc)}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="carryover">
<meta property="og:title" content="{h(title)}">
<meta property="og:description" content="{h(desc)}">
{f'<meta property="og:url" content="{h(og + name)}">' if og else ""}
{f'<meta property="og:image" content="{h(og)}og.png">' if og else ""}
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{h(title)}">
<meta name="twitter:description" content="{h(desc)}">
{f'<meta name="twitter:image" content="{h(og)}og.png">' if og else ""}
<meta name="author" content="Isaiah Bjorklund">"""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{h(title)}</title>
{meta}
<link rel="icon" href="data:image/svg+xml,{h(MARK.replace('"', "'").replace("#", "%23"))}">
<link rel="stylesheet" href="assets/style.css">
{extra_head}
</head>
<body>
<header class="shell top">
  <a class="brand" href="index.html">{MARK}carryover</a>
  <nav>{nav}</nav>
  <a class="gh" href="{REPO}">GitHub</a>
</header>
<main class="shell">
{body}
</main>
<footer class="foot">
  <span>Sample data: Larkspur Supply Co. is an invented company. Every name, email, phone number and amount here is
  generated (phone numbers are in the 555-01xx range).</span>
  <span>Built by <a href="https://isaiahbjork.com">Isaiah Bjorklund</a> · <a href="{REPO}">source</a></span>
</footer>
</body>
</html>
"""


def _load(ws: Workspace, name: str) -> Any:
    p = ws.dir / name
    if not p.exists():
        raise SystemExit(
            f"{p} is missing. Run plan, apply, report and eval first (scripts/sample-run.sh does all four)."
        )
    return json.loads(p.read_text())


# --- report ------------------------------------------------------------------------------------------------------


def report_page(r: dict[str, Any], base_url: str) -> str:
    passed = sum(c["ok"] for c in r["checks"])
    total = len(r["checks"])
    ok = passed == total
    flow = ""
    labels = {"contacts": ("people", "rows merged into another"), "deals": ("deals", ""), "notes": ("notes", "")}
    for f in r["flow"]:
        unit, merged = labels[f["entity"]]
        rows = [("rows read", f["read"]), ("rejected, with a reason", f["rejected"])]
        if f["entity"] == "contacts":
            rows.append((merged, f["merged_away"]))
        dl = "".join(f"<dt>{k}</dt><dd>{n(v)}</dd>" for k, v in rows)
        flow += (
            f'<div><p class="label">{h(f["entity"])}</p><div class="big">{n(f["in_target"])}<span>{unit} in '
            f"the target</span></div><dl>{dl}</dl></div>"
        )

    checks = ""
    for c in r["checks"]:
        fx = "".join(f"<li>{h(x)}</li>" for x in c["failures"][:12])
        checks += (
            f'<div class="check{"" if c["ok"] else " fail"}"><span class="st">{"PASS" if c["ok"] else "FAIL"}'
            f'</span><span class="nm">{h(c["name"])}</span><span class="dt">{h(c["detail"])}</span>'
            f"{f'<ul class=fx>{fx}</ul>' if fx else ''}</div>"
        )

    totals = "".join(
        f"<tr><td>{h(t['currency'])}</td><td class='num opt'>{n(t['source_deals'])}</td><td class=num>{money(t['source_total'])}"
        f"</td><td class='num opt'>{n(t['target_deals'])}</td><td class=num>{money(t['target_total'])}</td>"
        f"<td class=num>{money(t['rejected_total'])}</td><td class=num>{money(t['difference'])}</td></tr>"
        for t in r["totals"]
    )

    rejects = (
        "".join(
            f"<tr><td>{h(x['entity'])}</td><td>{h(x['reason'])}</td><td class=num>{n(x['rows'])}</td>"
            f"<td class=k>{h(', '.join(x['examples'][:3]))}</td></tr>"
            for x in r["rejects"]
        )
        or '<tr><td colspan=4 class="muted">No rows rejected.</td></tr>'
    )

    issues = (
        "".join(
            f"<tr><td class=k>{h(x['field'])}</td><td>{h(x['reason'])}</td><td class=num>{n(x['values'])}</td>"
            f"<td class=k>{h(x['examples'][0])}</td></tr>"
            for x in r["issues"]
        )
        or '<tr><td colspan=4 class="muted">No values dropped.</td></tr>'
    )

    nr = r["null_rates"]
    sources = list(nr["before"])
    head = "".join(f"<th class=num>{h(s)}</th>" for s in sources)
    null_rows = ""
    for f in nr["fields"]:
        cells = ""
        for s in sources:
            v = nr["before"][s].get(f, 0)
            cells += f"<td class='num{' zero' if v >= 0.999 else ''}'>{'—' if v >= 0.999 else pct(v)}</td>"
        a = nr["after"].get(f, 0)
        null_rows += f"<tr><td class=k>{h(f)}</td>{cells}<td class=num>{pct(a)}</td></tr>"

    orphans = "".join(
        f"<tr><td>{h(o['entity'][:-1])}</td><td class=k>{h(o['key'])}</td><td>{h(o['why'])}</td></tr>"
        for o in r["orphans"][:14]
    )
    unmapped = (
        "".join(
            f"<tr><td>{h(u['source'])}</td><td class=k>{h(u['file'])}</td><td>{h(', '.join(u['columns']))}</td></tr>"
            for u in r["unmapped"]
        )
        or '<tr><td colspan=3 class="muted">Every column is mapped.</td></tr>'
    )

    cl = r["clusters"]
    sizes = ", ".join(f"{n(v)} of {k} rows" for k, v in cl["by_size"].items() if k != "1")
    clusters = ""
    for c in cl["largest"][:6]:
        rows_c = "".join(
            f'<div class="row"><span class="k">{h(m["key"])}</span><span>{h(m["first_name"])} {h(m["last_name"])} · '
            f"{h(m['email'] or 'no email')} · {h(m['company'] or '')}</span></div>"
            for m in c
        )
        clusters += f'<div class="cluster">{rows_c}</div>'

    runs = "".join(
        f"<tr><td class=k>{h(x['run_id'])}</td><td class=k>{h(x['plan_id'])}</td><td class=k>{h(x['started_at'])}</td>"
        f"<td class=num>{n(x['applied'] or 0)}</td><td class=num>{n(x['skipped'] or 0)}</td><td>{h(x['status'])}</td></tr>"
        for x in r["runs"]
    )
    stg = "".join(
        f"<tr><td>{h(s['kind'])}</td><td class=k>{h(Path(s['folder']).name)}</td><td class=num>"
        f"{n(sum(s['rows_read'].values()))}</td><td class=num>{n(s['new_rows'])}</td><td class=num>{n(s['changed_rows'])}"
        f"</td></tr>"
        for s in r["stagings"]
    )

    body = f"""
<section class="head">
  <div>
    <p class="label">Reconciliation report · read back from the target</p>
    <h1>Every row accounted for</h1>
    <p>Larkspur Supply's HubSpot contacts, Pipedrive persons and trade-show sheet, moved into one database with their
    deals and notes, then a day-2 incremental sync. These numbers are read from the target after both runs, not taken
    from the plan.</p>
  </div>
  <div class="verdict"><span class="dot{"" if ok else " bad"}"></span>{passed} of {total} checks pass</div>
</section>
<div class="flow">{flow}</div>

<h2>Checks</h2>
<p class="sub">Each check fails on its own; <code>carryover report --check</code> exits non-zero when any does, so CI
gates the migration on it.</p>
<div class="checks">{checks}</div>

<h2>Deal totals, per currency</h2>
<p class="sub">Source total = moved + rejected, to the cent. The rejected deals are the old pipeline's stage that
mapping.yml leaves unmapped on purpose.</p>
<div class="scroll"><table class="tbl"><thead><tr><th>Currency</th><th class="num opt">Deals in</th><th class=num>Total in</th>
<th class="num opt">Deals moved</th><th class=num>Total moved</th><th class=num>Rejected</th><th class=num>Difference</th></tr>
</thead><tbody>{totals}</tbody></table></div>

<div class="two">
<div>
<h2>Rejected rows</h2>
<p class="sub">Rows that did not move, grouped by reason.</p>
<div class="scroll"><table class="tbl"><thead><tr><th>Entity</th><th>Reason</th><th class=num>Rows</th><th>Examples</th></tr></thead>
<tbody>{rejects}</tbody></table></div>
</div>
<div>
<h2>Values dropped</h2>
<p class="sub">A value a transform couldn't use is removed from its field, never guessed.</p>
<div class="scroll"><table class="tbl"><thead><tr><th>Field</th><th>Why</th><th class=num>Values</th><th>Example</th></tr></thead>
<tbody>{issues}</tbody></table></div>
</div>
</div>

<h2>Empty fields, before and after</h2>
<p class="sub">Share of rows with each contact field empty, per source as exported and in the target after merging.
A dash means the source has no such column.</p>
<div class="scroll"><table class="tbl"><thead><tr><th>Field</th>{head}<th class=num>target</th></tr></thead>
<tbody>{null_rows}</tbody></table></div>

<h2>Merged records</h2>
<p class="sub">{n(cl["records"])} contact rows became {n(cl["people"])} people: {sizes}. The largest:</p>
<div class="clusters">{clusters}</div>

<div class="two">
<div>
<h2>Broken links in the source</h2>
<p class="sub">{len(r["orphans"])} deals and notes point at a person or deal that no export has. They moved, unlinked,
and are listed here for a person to follow up.</p>
<div class="scroll"><table class="tbl"><thead><tr><th>What</th><th>Row</th><th>Why it has no link</th></tr></thead><tbody>{orphans}</tbody></table></div>
{f'<p class="sub" style="margin-top:10px">and {len(r["orphans"]) - 14} more in report.json</p>' if len(r["orphans"]) > 14 else ""}
</div>
<div>
<h2>Columns not carried over</h2>
<p class="sub">Every column mapping.yml leaves out, so nothing is dropped without someone deciding to.</p>
<div class="scroll"><table class="tbl"><thead><tr><th>Source</th><th>File</th><th>Columns</th></tr></thead><tbody>{unmapped}</tbody></table></div>
</div>
</div>

<h2>Runs</h2>
<p class="sub">Staging runs in the workspace, and apply runs from the target's own ledger.</p>
<div class="two">
<div class="scroll"><table class="tbl"><thead><tr><th>Staged</th><th>Folder</th><th class=num>Rows</th><th class=num>New</th>
<th class=num>Changed</th></tr></thead><tbody>{stg}</tbody></table></div>
<div class="scroll"><table class="tbl"><thead><tr><th>Run</th><th>Plan</th><th>Started</th><th class=num>Applied</th><th class=num>Skipped</th>
<th>Status</th></tr></thead><tbody>{runs}</tbody></table></div>
</div>
"""
    desc = (
        f"Reconciliation report: {passed} of {total} checks pass. HubSpot, Pipedrive and a trade-show sheet moved "
        "into one database with nothing lost or doubled, read back from the target. Sample data."
    )
    return page("index.html", "carryover · reconciliation report", desc, body, base_url)


# --- plan --------------------------------------------------------------------------------------------------------


def _val(v: Any) -> str:
    if isinstance(v, list):
        return ", ".join(map(str, v)) or "none"
    if v in (None, ""):
        return "empty"
    s = str(v)
    if re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d", s):
        return s[:16].replace("T", " ")
    return s


def plan_page(p: dict[str, Any], stagings: list[dict[str, Any]], review: list[dict[str, Any]], base_url: str) -> str:
    counts = ""
    acts = {"create": 0, "update": 0, "merge": 0, "unchanged": 0}
    for e in ("contacts", "deals", "notes"):
        c = {
            a: sum(1 for o in p["ops"] if o["entity"] == e and o["action"] == a) for a in ("create", "update", "merge")
        }
        c["unchanged"] = p["unchanged"].get(e, 0)
        for a in acts:
            acts[a] += c[a]
        counts += (
            f"<tr><td>{e}</td>"
            + "".join(f"<td class='num{' zero' if not c[a] else ''}'>{n(c[a])}</td>" for a in acts)
            + "</tr>"
        )
    last = stagings[-1] if stagings else None
    staged = ""
    if last:
        staged = (
            f"{n(sum(last['rows_read'].values()))} rows past the watermark in <code>{h(Path(last['folder']).name)}/"
            f"</code>: {n(last['new_rows'])} new, {n(last['changed_rows'])} changed."
        )

    def card(o: dict[str, Any]) -> str:
        if o["action"] == "merge":
            return (
                f'<div class="op"><header><span class="act">merge</span><span class="who">{h(o["label"])}</span>'
                f'</header><div class="keys">{h(o["id"])} merges into {h(o["into"])}</div></div>'
            )
        v = o["values"]
        rows = ""
        if o["action"] == "update":
            for f, new in v.items():
                rows += (
                    f'<span class="f">{h(f.replace("_", " "))}</span><span><del>{h(_val(o["before"].get(f)))}</del>'
                    f'<span class="arrow">→</span><ins>{h(_val(new))}</ins></span>'
                )
        else:
            shown = (
                ("email", "mobile", "title", "lifecycle_stage")
                if o["entity"] == "contacts"
                else ("amount", "currency", "stage", "status", "contact_id")
            )
            for f in shown:
                if v.get(f):
                    rows += f'<span class="f">{h(f.replace("_", " "))}</span><span><ins>{h(_val(v[f]))}</ins></span>'
        keys = f'<div class="keys">from {h(", ".join(o["keys"]))}</div>' if o["keys"] else ""
        return (
            f'<div class="op"><header><span class="act {o["action"]}">{o["action"]}</span>'
            f'<span class="who">{h(o.get("label") or "")}</span><span class="id">{h(o["id"])}</span></header>'
            f'<div class="diff">{rows}</div>{keys}</div>'
        )

    sections = ""
    groups = [
        ("contacts", "merge", "Contacts merged"),
        ("contacts", "update", "Contacts updated"),
        ("contacts", "create", "Contacts created"),
        ("deals", "update", "Deals updated"),
        ("deals", "create", "Deals created"),
        ("notes", "update", "Notes updated"),
        ("notes", "create", "Notes created"),
    ]
    for entity, action, title in groups:
        ops_here = [o for o in p["ops"] if o["entity"] == entity and o["action"] == action]
        if not ops_here:
            continue
        cards = "".join(card(o) for o in ops_here[:120])
        more = f'<p class="sub">and {n(len(ops_here) - 120)} more in plan.json</p>' if len(ops_here) > 120 else ""
        sections += (
            f'<h2>{title} <span class="muted">{n(len(ops_here))}</span></h2><div class="ops">{cards}</div>{more}'
        )

    body = f"""
<section class="head">
  <div>
    <p class="label">Plan {h(p["plan_id"])} · made against target state {h(p["base"])}</p>
    <h1>The day-2 sync, before it ran</h1>
    <p>{staged} Matching ran over every record, old and new, and the plan is the difference between what the target
    should hold and what it holds. Here is every change, field by field.</p>
  </div>
</section>
<div class="scroll"><table class="tbl counts" style="margin-top:28px;max-width:720px"><thead><tr><th></th><th class=num>create</th>
<th class=num>update</th><th class=num>merge</th><th class=num>unchanged</th></tr></thead><tbody>{counts}</tbody></table></div>
<p class="sub" style="margin-top:14px">A webhook that fired twice made two HubSpot records for one sign-up; they are
one create here. {len(review)} pairs are waiting in the <a href="review.html">review queue</a> and are not merged until a
person decides. Apply refuses this plan if the target changes after it was made, and running it a second time does
nothing.</p>
{sections}
"""
    desc = (
        f"The day-2 plan: {acts['create']} creates, {acts['update']} updates, field-by-field diffs, before anything "
        "is written. Sample data."
    )
    return page("plan.html", "carryover · the plan", desc, body, base_url)


# --- review ------------------------------------------------------------------------------------------------------


def review_page(items: list[dict[str, Any]], base_url: str, merge_at: float, review_at: float) -> str:
    data = json.dumps(items, ensure_ascii=False).replace("</", "<\\/")
    body = f"""
<section class="head">
  <div>
    <p class="label">Review queue · {len(items)} pairs</p>
    <h1>Same person, or not?</h1>
    <p>Pairs that scored in the middle band, or whose first names differ, or that would have joined two different first
    names into one record.
    Nothing here is merged until a person says so. Decide with the buttons or the keys
    <code>S</code> same, <code>D</code> different, <code>J</code>/<code>K</code> next and previous.</p>
  </div>
  <div class="side-tools"><label class="signer">Signed as <input id="by" value="reviewer" spellcheck="false"></label>
  <div class="progress" id="progress"></div></div>
</section>
<div class="rv">
  <div class="rv-list" id="list" role="listbox" aria-label="Pairs to review"></div>
  <div class="rv-main" id="main"></div>
</div>
<p class="note" id="mode"></p>
<script id="queue" type="application/json" data-merge-at="{merge_at:g}" data-review-at="{review_at:g}">{data}</script>
<script src="assets/review.js"></script>
"""
    desc = (
        f"The review queue: {len(items)} doubtful pairs side by side, with the score and every reason. Decisions "
        "are saved to decisions.yml. Sample data."
    )
    return page("review.html", "carryover · review queue", desc, body, base_url)


# --- accuracy ----------------------------------------------------------------------------------------------------


def accuracy_page(ev: dict[str, Any], base_url: str) -> str:
    def row(label: str, x: dict[str, Any]) -> str:
        return (
            f"<tr><td>{label}</td><td class=num>{x['precision']:.2%}</td><td class=num>{x['recall']:.2%}</td>"
            f"<td class=num>{n(x['correct_pairs'])} / {n(x['true_pairs'])}</td></tr>"
        )

    tags = ""
    for t, total, joined in ev["by_tag"]:
        r = joined / total
        tags += (
            f"<tr><td class=tag>{h(t)}</td><td class=num>{n(joined)} / {n(total)}</td><td class=num>{r:.1%}</td>"
            f"<td style='width:38%'><div class='bar{' acc' if r < 0.9 else ''}'><i style='width:{r * 100:.1f}%'></i>"
            f"</div></td></tr>"
        )
    body = f"""
<section class="head">
  <div>
    <p class="label">Accuracy · scored against labeled truth</p>
    <h1>{ev["auto"]["precision"]:.1%} precision, {ev["auto"]["recall"]:.1%} recall</h1>
    <p>The sample data labels which person every row really is, so dedupe can be scored instead of eyeballed.
    {n(ev["records"])} contact rows, {n(ev["people"])} people, {n(ev["people_with_dupes"])} of them in more than one row.
    The weights in mapping.yml were set on a second sample (<code>carryover sample --seed 7</code>) and scored here.</p>
  </div>
</section>
<h2>Pairwise precision and recall</h2>
<p class="sub">Of the pairs of rows put in one record, how many are one person (precision); of the pairs that are one
person, how many were put together (recall).</p>
<div class="scroll"><table class="tbl" style="max-width:760px"><thead><tr><th></th><th class=num>Precision</th><th class=num>Recall</th>
<th class=num>Pairs found</th></tr></thead><tbody>
{row("Merged automatically", ev["auto"])}
{row("After the review queue, answered correctly", ev["reviewed"])}
</tbody></table></div>
<p class="sub" style="margin-top:14px">The review queue holds {ev["review_items"]} pairs: {ev["review_true"]} are one
person, and {ev["review_items"] - ev["review_true"]} are two people who look alike, such as near-identical names at one
company or colleagues who share a switchboard number.
{"No record merges two different people." if not ev["false_merges"] else f"{len(ev['false_merges'])} records merge different people."}</p>
<h2>What it misses, by what was planted</h2>
<p class="sub">Each row is tagged with the differences planted between it and the same person's other rows. A row counts
as joined when every row of its person ended up in one record. Job changers are the hard case: a new employer, a new
work address and no shared phone leave only the name, and a name alone is not enough to merge.</p>
<div class="scroll"><table class="tbl" style="max-width:860px"><thead><tr><th>Planted</th><th class=num>Joined</th><th class=num>Rate</th>
<th></th></tr></thead><tbody>{tags}</tbody></table></div>
<p class="sub" style="margin-top:14px">The planted differences are listed in
<a href="{REPO}/blob/main/data/sample/PLANTED.md">PLANTED.md</a>. The generator and the matcher both use common English
nicknames, so the nickname row is optimistic; a nickname outside the table scores as a different first name.</p>
"""
    desc = (
        f"Dedupe scored against labeled truth: {ev['auto']['precision']:.1%} precision, {ev['auto']['recall']:.1%} "
        "recall merged automatically, and what it misses by kind of mess. Sample data."
    )
    return page("accuracy.html", "carryover · accuracy", desc, body, base_url)


# --- run ---------------------------------------------------------------------------------------------------------


def run_page(transcript: str, base_url: str) -> str:
    blocks: list[list[str]] = []
    cur: list[str] = []
    for line in transcript.splitlines():
        if line.startswith("$ ") and cur:
            blocks.append(cur)
            cur = []
        cur.append(line)
    if cur:
        blocks.append(cur)
    html_blocks = []
    for i, block in enumerate(blocks):
        out = []
        for line in block:
            if line.startswith("$ "):
                out.append(f'<span class="cmd">{h(line[2:])}</span>')
            elif line.strip().startswith(("PASS", "FAIL")):
                word = line.strip()[:4]
                out.append(h(line).replace(word, f'<span class="{word.lower()}">{word}</span>', 1))
            else:
                out.append(h(line))
        cmd = block[0][2:].split(" ")[1] if block[0].startswith("$ ") and len(block[0].split(" ")) > 2 else ""
        html_blocks.append(f'<div class="blk" id="step-{i + 1}" data-cmd="{h(cmd)}">' + "<br>".join(out) + "</div>")
    lines = html_blocks
    body = f"""
<section class="head">
  <div>
    <p class="label">Run · the commands that built this site</p>
    <h1>Plan, apply, sync, report</h1>
    <p>What CI ran on the sample data to produce these pages, and what each command printed.</p>
  </div>
</section>
<div class="term">{"".join(lines)}</div>
"""
    return page(
        "run.html",
        "carryover · the run",
        "The commands that built the report, and their output. Sample data.",
        body,
        base_url,
    )


def build(ws: Workspace, out: Path, base_url: str = "") -> None:
    out.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ASSETS, out / "assets", dirs_exist_ok=True)
    og = ws.root / "docs" / "og.png"
    if og.exists():
        shutil.copy(og, out / "og.png")
    r = _load(ws, "report.json")
    (out / "index.html").write_text(report_page(r, base_url))
    (out / "plan.html").write_text(plan_page(_load(ws, "plan.json"), r["stagings"], _load(ws, "review.json"), base_url))
    mt = ws.mapping.matching
    (out / "review.html").write_text(review_page(_load(ws, "review.json"), base_url, mt.merge_at, mt.review_at))
    (out / "accuracy.html").write_text(accuracy_page(_load(ws, "eval.json"), base_url))
    t = ws.dir / "transcript.txt"
    (out / "run.html").write_text(
        run_page(t.read_text() if t.exists() else "$ carryover plan\n(no transcript)", base_url)
    )
