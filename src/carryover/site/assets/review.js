// The review queue. Decisions go to decisions.yml through `carryover review` when it serves this page; on the static
// copy they're kept in this browser and can be downloaded as decisions.yml.
(() => {
  const queueEl = document.getElementById("queue");
  const queue = JSON.parse(queueEl.textContent);
  const { mergeAt, reviewAt } = queueEl.dataset;
  const list = document.getElementById("list");
  const main = document.getElementById("main");
  const progress = document.getElementById("progress");
  const mode = document.getElementById("mode");
  const FIELDS = ["first_name", "last_name", "email", "phone", "mobile", "company", "title", "city", "region",
    "country", "lifecycle_stage", "lead_source", "owner", "created_at", "updated_at"];
  const STORE = "carryover.review.v1";
  const pairKey = (it) => `${it.a}|${it.b}`;
  let decisions = {};
  let live = false;
  let at = 0;
  let reviewer = "reviewer";

  try { decisions = JSON.parse(localStorage.getItem(STORE) || "{}"); } catch { decisions = {}; }
  try { reviewer = localStorage.getItem(STORE + ".by") || reviewer; } catch { /* private mode */ }
  const by = document.getElementById("by");
  by.value = reviewer;
  by.addEventListener("input", () => {
    reviewer = by.value.trim() || "reviewer";
    try { localStorage.setItem(STORE + ".by", reviewer); } catch { /* not kept */ }
  });

  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const fold = (s) => String(s ?? "").normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase().trim();
  const name = (r) => `${r.values.first_name ?? ""} ${r.values.last_name ?? ""}`.trim() || r.values.email || r.key;
  const when = (v) => (/^\d{4}-\d\d-\d\dT\d\d:\d\d/.test(String(v)) ? String(v).slice(0, 16).replace("T", " ") : v);
  const save = () => { try { localStorage.setItem(STORE, JSON.stringify(decisions)); } catch { /* not kept */ } };

  function distinct(side, f) {
    const out = [];
    for (const r of side) {
      const v = r.values[f];
      if (v !== null && v !== undefined && v !== "" && !out.some((x) => fold(x) === fold(v))) out.push(v);
    }
    return out;
  }

  function renderList() {
    list.innerHTML = queue.map((it, i) => {
      const d = decisions[pairKey(it)];
      return `<button class="rv-item" role="option" aria-selected="${i === at}" data-i="${i}">
        <span class="nm">${esc(name(it.left[0]))} · ${esc(name(it.right[0]))}</span>
        <span class="pt">${it.points > 0 ? "+" : ""}${it.points}</span>
        <span class="dc ${d ? d.decision : ""}">${d ? (d.decision === "same" ? "same person" : "different people") : esc(it.why === "score in the review band" ? "review band" : "first names differ")}</span>
      </button>`;
    }).join("");
    const done = queue.filter((it) => decisions[pairKey(it)]).length;
    progress.innerHTML = `${done} of ${queue.length} decided` +
      (live ? " · saved to decisions.yml" : ` · <a href="#" id="dl">Download decisions.yml</a>`);
    const dl = document.getElementById("dl");
    if (dl) dl.onclick = (e) => { e.preventDefault(); download(); };
  }

  function renderMain() {
    const it = queue[at];
    if (!it) { main.innerHTML = `<p class="muted">Nothing to review.</p>`; return; }
    const d = decisions[pairKey(it)];
    const why = it.reasons.map((r) => {
      const m = r.match(/\(([+-][\d.]+)\)$/);
      const pts = m ? m[1] : "";
      const text = m ? r.slice(0, m.index).trim() : r;
      return `<li><b class="${pts.startsWith("+") ? "plus" : pts.startsWith("-") ? "minus" : ""}">${esc(pts || "·")}</b>${esc(text)}</li>`;
    }).join("");
    const head = (side) => `${esc(side[0].key)}${side.length > 1 ? ` <span class="muted">+ ${side.length - 1} merged</span>` : ""}`;
    let rows = `<div class="h"></div><div class="h">${head(it.left)}</div><div class="h">${head(it.right)}</div>`;
    for (const f of FIELDS) {
      const l = distinct(it.left, f), r = distinct(it.right, f);
      if (!l.length && !r.length) continue;
      const differ = l.length && r.length && !l.some((x) => r.some((y) => fold(x) === fold(y)));
      const cell = (vals) => vals.length ? vals.map((v) => esc(when(v))).join("<br>") : `<span class="muted">empty</span>`;
      const cls = `v${differ ? " d" : ""}${f === "phone" || f === "mobile" ? " ph" : ""}`;
      rows += `<div class="f">${f.replace(/_/g, " ")}</div><div class="${cls}">${cell(l)}</div><div class="${cls}">${cell(r)}</div>`;
    }
    main.innerHTML = `
      <div class="rv-top">
        <div class="score">${it.points > 0 ? "+" : ""}${it.points}<small>points · merge at ${esc(mergeAt)}, review from ${esc(reviewAt)}</small></div>
        <span class="muted">${esc(it.why)}</span>
      </div>
      <ul class="why">${why}</ul>
      <div class="sides">${rows}</div>
      <div class="actions">
        <button class="btn same" aria-pressed="${d?.decision === "same"}" data-d="same">Same person<kbd>S</kbd></button>
        <button class="btn no" aria-pressed="${d?.decision === "different"}" data-d="different">Different people<kbd>D</kbd></button>
        <button class="btn" data-nav="1">Next<kbd>J</kbd></button>
        ${d ? `<button class="btn" data-d="">Clear</button>` : ""}
      </div>`;
  }

  function render() { renderList(); renderMain(); }

  async function decide(decision) {
    const it = queue[at];
    const k = pairKey(it);
    if (decision) decisions[k] = { a: it.a, b: it.b, decision, by: reviewer, at: new Date().toISOString().slice(0, 19) };
    else delete decisions[k];
    save();
    if (live) {
      const r = await fetch("api/decide", { method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ a: it.a, b: it.b, decision, by: reviewer }) }).catch(() => null);
      mode.textContent = r && r.ok
        ? `Saved to decisions.yml. Run carryover plan again to see the merges.`
        : `Not saved to decisions.yml (${r ? `the server said ${r.status}` : "carryover review is not running"}). It is kept in this browser.`;
      mode.classList.toggle("bad", !(r && r.ok));
    }
    if (decision && at < queue.length - 1) at += 1;
    render();
  }

  function download() {
    const lines = ["# Review decisions: which records are the same person. Written by the carryover review page."];
    for (const d of Object.values(decisions)) {
      lines.push(`- a: '${d.a}'`, `  b: '${d.b}'`, `  decision: ${d.decision}`, `  by: '${d.by.replace(/'/g, "''")}'`, `  at: '${d.at}'`);
    }
    const blob = new Blob([lines.join("\n") + "\n"], { type: "text/yaml" });
    const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: "decisions.yml" });
    document.body.appendChild(a); a.click(); a.remove();
  }

  list.addEventListener("click", (e) => {
    const b = e.target.closest(".rv-item");
    if (b) { at = Number(b.dataset.i); render(); }
  });
  main.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.nav) { at = Math.min(at + 1, queue.length - 1); render(); }
    else if (b.dataset.d !== undefined) decide(b.dataset.d);
  });
  document.addEventListener("keydown", (e) => {
    if (e.target.closest("input, textarea") || e.metaKey || e.ctrlKey) return;
    const k = e.key.toLowerCase();
    if (k === "s") decide("same");
    else if (k === "d") decide("different");
    else if (k === "j") { at = Math.min(at + 1, queue.length - 1); render(); }
    else if (k === "k") { at = Math.max(at - 1, 0); render(); }
  });

  // Served by `carryover review` on this machine? Then decisions are written to decisions.yml as they're made.
  const local = ["127.0.0.1", "localhost"].includes(location.hostname);
  (local ? fetch("api/decisions") : Promise.reject()).then((r) => (r.ok ? r.json() : Promise.reject())).then((saved) => {
    live = true;
    reviewer = saved.by || reviewer;
    by.value = reviewer;
    decisions = {};
    for (const d of saved.decisions) decisions[`${d.a}|${d.b}`] = d;
    mode.textContent = `Saving to ${saved.path}. Run carryover plan again to see the merges.`;
    render();
  }).catch(() => {
    mode.textContent = "This copy keeps decisions in your browser. Run carryover review locally to write them to decisions.yml.";
  });
  render();
})();
