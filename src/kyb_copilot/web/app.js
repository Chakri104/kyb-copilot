// KYB Copilot web UI. Plain JavaScript, no build step.
// Security: report text, company names and filing extracts are third-party data (and the
// eval shows they can carry planted instructions), so everything is inserted with
// textContent via el(); nothing from the API is ever parsed as HTML.
"use strict";

const $ = (id) => document.getElementById(id);

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") node.className = v;
    else if (k === "on") for (const [ev, fn] of Object.entries(v)) node.addEventListener(ev, fn);
    else node.setAttribute(k, v);
  }
  for (const c of children.flat()) {
    if (c == null) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

const SEV = { high: "HIGH", medium: "MEDIUM", low: "LOW" };
const ORDER = { high: 0, medium: 1, low: 2 };
const TOOL_NAMES = {
  get_company_profile: "Registry profile",
  get_officers: "Officers",
  get_persons_with_significant_control: "Owners (PSCs)",
  get_filing_history: "Filing history",
  get_registry_risk_signals: "Rule checks",
  search_filings: "Search filings",
  get_financial_facts: "Tagged figures",
};

async function api(path, opts) {
  const resp = await fetch(path, opts);
  if (!resp.ok) {
    let detail = `${resp.status} ${resp.statusText}`;
    try { detail = (await resp.json()).detail || detail; } catch (_) { /* not JSON */ }
    throw new Error(detail);
  }
  return resp.json();
}

// ------------------------------------------------------------- examples and search

async function loadDemos() {
  const box = $("demos");
  try {
    const demos = await api("/demo");
    box.replaceChildren(...demos.map((d) => el("button", {
      class: "demo", on: { click: () => openDemo(d.company_number) } },
      el("b", {}, cleanName(d.company_name, d.company_number)),
      el("span", {}, `${d.company_number} · ${d.flags} flags (${d.high} high) · `
        + `$${d.cost_usd.toFixed(2)} · ${d.latency_s}s when generated`))));
  } catch (e) {
    box.replaceChildren(el("p", { class: "muted" }, `Could not load examples: ${e.message}`));
  }
}

async function openDemo(number, evidenceId) {
  history.replaceState(null, "", `#demo=${number}`); // shareable link to this report
  showOnly("report");
  $("report").replaceChildren(el("p", { class: "muted" }, "Loading…"));
  try {
    renderReport(await api(`/demo/${number}`), true);
    if (evidenceId && EVIDENCE[evidenceId]) showEvidence(evidenceId);
  } catch (e) {
    $("report").replaceChildren(el("p", {}, `Could not load the report: ${e.message}`));
  }
}

async function refreshQuota() {
  try {
    const q = await api("/quota");
    $("quota").textContent = q.enabled
      ? `Live reports left for you today: ${q.remaining_today} of ${q.per_visitor}.`
      : "";
    return q;
  } catch (_) { return null; }
}

$("search-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const list = $("results");
  list.replaceChildren(el("li", { class: "muted" }, "Searching…"));
  try {
    const items = await api(`/companies/search?q=${encodeURIComponent($("q").value)}&limit=8`);
    if (!items.length) { list.replaceChildren(el("li", { class: "muted" }, "No matches.")); return; }
    list.replaceChildren(...items.map(resultRow));
  } catch (e) {
    list.replaceChildren(el("li", {}, `Search failed: ${e.message}`));
  }
});

function resultRow(item) {
  const focus = el("input", { type: "text", class: "focus", maxlength: "500",
    placeholder: "Optional: a question for the reviewer, e.g. Has ownership changed?" });
  const run = el("button", { on: { click: () => runLive(item, focus.value.trim(), run) } },
    "Run live report");
  return el("li", {},
    el("div", { style: "flex:1" },
      el("div", {}, item.title),
      el("div", { class: "meta" }, [item.company_number, item.company_status,
        item.date_of_creation && `incorporated ${item.date_of_creation}`,
        item.address_snippet].filter(Boolean).join(" · ")),
      focus),
    run);
}

// ------------------------------------------------------------- live run (SSE over fetch)

async function runLive(item, focus, button) {
  button.disabled = true;
  showOnly("live");
  $("live-title").textContent = `Investigating ${item.title}`;
  const steps = $("steps");
  steps.replaceChildren();
  const started = Date.now();
  const timer = setInterval(() => {
    $("elapsed").textContent = `${Math.round((Date.now() - started) / 1000)}s`;
  }, 500);
  let waiting = addStep(steps, "Claude", "planning the investigation", null, true);
  let prepRow = null;

  try {
    const resp = await fetch(`/companies/${item.company_number}/report/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(focus.length >= 3 ? { focus } : {}),
    });
    if (!resp.ok) {
      let detail = resp.statusText;
      try { detail = (await resp.json()).detail || detail; } catch (_) { /* not JSON */ }
      throw new Error(detail);
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let cut;
      while ((cut = buf.indexOf("\n\n")) >= 0) {
        const raw = buf.slice(0, cut);
        buf = buf.slice(cut + 2);
        const ev = parseEvent(raw);
        if (!ev) continue;
        if (ev.event === "prep") {
          const p = ev.data;
          if (p.status === "running") {
            waiting?.remove(); // fetching comes first; Claude starts after
            prepRow = addStep(steps, "Filings", p.detail, null, true);
          } else {
            prepRow?.remove();
            addStep(steps, "Filings", p.detail, `${p.seconds}s`, false, p.status === "error");
            if (waiting) steps.append(waiting);
          }
          continue;
        }
        if (ev.event === "step") {
          waiting?.remove();
          const s = ev.data;
          if (s.kind === "llm") {
            const u = s.usage || {};
            addStep(steps, `Claude ${s.turn}`, s.stop_reason === "tool_use"
              ? "chose the next tools" : "wrote the report",
              `${(s.ms / 1000).toFixed(1)}s · ${u.output_tokens || 0} tokens out`);
            waiting = s.stop_reason === "tool_use" ? addStep(steps, "Tools", "", null, true) : null;
          } else {
            const args = Object.values(s.input || {}).filter((v) => v !== false).join(", ");
            addStep(steps, TOOL_NAMES[s.name] || s.name, args,
              `${(s.ms / 1000).toFixed(1)}s${s.evidence_ids.length ? " → " + s.evidence_ids.join(" ") : ""}`,
              false, s.is_error);
            if (waiting) { steps.append(waiting); }
          }
        } else if (ev.event === "report") {
          waiting?.remove();
          renderReport(ev.data, false);
          $("report").hidden = false;
        } else if (ev.event === "error") {
          throw new Error(ev.data.detail);
        }
      }
    }
  } catch (e) {
    waiting?.remove();
    addStep(steps, "Stopped", e.message, null, false, true);
  } finally {
    clearInterval(timer);
    button.disabled = false;
    refreshQuota();
  }
}

function parseEvent(raw) {
  let event = "message", data = "";
  for (const line of raw.split("\n")) {
    if (line.startsWith(":")) return null; // keep-alive comment
    if (line.startsWith("event: ")) event = line.slice(7);
    else if (line.startsWith("data: ")) data += line.slice(6);
  }
  return data ? { event, data: JSON.parse(data) } : null;
}

function addStep(list, kind, text, right, waiting = false, error = false) {
  const li = el("li", { class: (waiting ? "wait" : "") + (error ? " err" : "") },
    el("span", { class: "k" }, kind), el("span", {}, text), right && el("span", { class: "ms" }, right));
  list.append(li);
  return li;
}

// ------------------------------------------------------------- report

let EVIDENCE = {};

function renderReport(run, cached) {
  const box = $("report");
  const r = run.report;
  if (!r) {
    box.replaceChildren(el("p", {}, `The agent did not produce a report (${run.status}).`));
    return;
  }
  EVIDENCE = Object.fromEntries(run.evidence.map((e) => [e.id, e]));
  const flags = [...r.risk_flags].sort((a, b) => ORDER[a.severity] - ORDER[b.severity]);
  const c = run.checks || {};
  const missed = c.missing_signals || [];

  const name = cleanName(r.company_name, run.company_number);
  box.replaceChildren(...[
    el("div", { class: "row between" },
      el("h2", {}, `${name} (${run.company_number})`),
      cached && el("span", { class: "muted small" }, "cached example")),
    el("p", { class: "summary" }, r.summary),
    el("h3", {}, `Risk flags (${flags.length})`),
    el("ul", { class: "flags" }, flags.map(flagItem)),
    section("Overview", r.overview),
    section("People and control", r.people_and_control),
    section("Financials", r.financials),
    el("h3", {}, "Suggested follow-up checks"),
    el("ul", { class: "findings" }, r.follow_up_checks.map((f) =>
      el("li", {}, f.check, cites(f.evidence)))),
    el("h3", {}, "Limitations"),
    el("ul", { class: "findings" }, r.limitations.map((x) => el("li", {}, x))),
    el("h3", {}, "Checks run by code on this report"),
    el("div", { class: "checks" },
      check(!(c.invalid_evidence || []).length, "Citations",
        (c.invalid_evidence || []).length ? `made-up ids: ${c.invalid_evidence.join(", ")}`
          : `every cited id was returned by a tool (${run.evidence.length} evidence items)`),
      check(!(c.uncited_items || []).length, "Every finding cited",
        (c.uncited_items || []).length ? `${c.uncited_items.length} uncited` : "no uncited findings"),
      check(!missed.length, "Rule-based checks covered",
        missed.length ? `agent missed ${missed.join(", ")}; added by code` : "the agent reported every rule signal"),
      check(!(run.injection_hits || []).length, "Prompt-injection scan",
        (run.injection_hits || []).length ? `${run.injection_hits.length} suspicious item(s) found and flagged`
          : "no instruction-like text in the data")),
    el("div", { class: "stats" },
      el("span", {}, `${run.turns} Claude calls`), el("span", {}, `${run.tool_calls} tool calls`),
      el("span", {}, `${(run.latency_ms / 1000).toFixed(0)}s`), el("span", {}, `$${run.cost_usd.toFixed(3)}`),
      el("span", {}, run.models.join(", "))),
    el("p", { class: "notice" },
      "Evidence, not a decision: this report surfaces risks and checks for a human reviewer. "
      + "Click any [R1] / [S3] / [F1] id to see the evidence behind a statement."),
  ].flat().filter(Boolean));
  box.scrollIntoView({ behavior: "smooth", block: "start" });
}

function flagItem(f) {
  const node = $("tpl-flag").content.firstElementChild.cloneNode(true);
  const sev = node.querySelector(".sev");
  sev.classList.add(f.severity);
  sev.textContent = SEV[f.severity];
  node.querySelector(".ftitle").textContent = f.title;
  node.querySelector(".rule").textContent = f.rule || "";
  if (f.added_by_check) node.querySelector(".rule").after(el("span", { class: "added" }, "added by rule check"));
  node.querySelector(".fdetail").textContent = f.detail;
  node.querySelector(".cites").replaceChildren(...cites(f.evidence));
  return node;
}

// The model sometimes writes "NAME, company number 123" as the name; show the name once.
function cleanName(name, number) {
  return name.replace(new RegExp(`,?\\s*company number\\s*${number}\\s*$`, "i"), "").trim();
}

function section(title, findings) {
  if (!findings.length) return null;
  return [el("h3", {}, title),
    el("ul", { class: "findings" }, findings.map((f) => el("li", {}, f.statement, cites(f.evidence))))];
}

function cites(ids) {
  return ids.map((id) => EVIDENCE[id]
    ? el("button", { class: "cite", title: EVIDENCE[id].label, on: { click: () => showEvidence(id) } }, id)
    : el("span", { class: "cite bad", title: "not returned by any tool" }, id));
}

function check(ok, title, text) {
  return el("div", { class: "check" }, el("b", { class: ok ? "ok" : "warn" }, title), text);
}

function showEvidence(id) {
  const e = EVIDENCE[id];
  $("ev-title").textContent = id;
  $("ev-label").textContent = e.label + (e.period_end ? ` · period ending ${e.period_end}` : "");
  $("ev-text").textContent = e.excerpt || "(no excerpt recorded)";
  $("evidence").hidden = false;
}
$("ev-close").addEventListener("click", () => { $("evidence").hidden = true; });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("evidence").hidden = true; });

function showOnly(id) {
  for (const s of ["live", "report"]) $(s).hidden = s !== id;
}

loadDemos();
refreshQuota();
// #demo=<number> opens a cached report; &ev=<id> also opens one citation's evidence
const deep = location.hash.match(/^#demo=(\d{8}|[A-Z]{2}\d{6})(?:&ev=([RSF]\d+))?$/);
if (deep) openDemo(deep[1], deep[2]);
