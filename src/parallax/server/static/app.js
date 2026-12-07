// Parallax workspace - dependency-free UI over the REST API.
// All text coming from runs (which includes third-party abstracts) is escaped.

const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const api = async (path, opts) => {
  const r = await fetch(path, opts);
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.headers.get("content-type")?.includes("json") ? r.json() : r.text();
};
const PALETTE = ["#3b4cca", "#14a38b", "#d9573b", "#b7791f", "#8e44ad"];

const state = { projects: [], runs: [], run: null, compare: new Set(), drawerCand: null, evFilter: "all" };

// ------------------------------------------------------------------ bootstrap
async function init() {
  state.projects = await api("/api/projects");
  const ps = $("#projectSelect");
  ps.innerHTML = state.projects.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("");
  if (!state.projects.length) {
    $("#title").textContent = "No projects yet";
    $("#prompt").innerHTML = "Run <code>parallax demo</code> or <code>parallax run question.yaml</code> to create one.";
    return;
  }
  const params = new URLSearchParams(location.hash.slice(1));
  ps.value = params.get("project") || state.projects[0].id;
  ps.onchange = () => loadProject(ps.value);
  $("#versionSelect").onchange = (e) => loadRun(e.target.value);
  $("#baseVersion").onchange = renderVersions;
  document.querySelectorAll(".tab").forEach((t) => (t.onclick = () => showTab(t.dataset.tab)));
  $("#search").oninput = renderTable;
  $("#showSetAside").onchange = renderTable;
  $("#dClose").onclick = closeDrawer;
  $("#scrim").onclick = closeDrawer;
  document.addEventListener("keydown", (e) => e.key === "Escape" && closeDrawer());
  document.querySelectorAll("#evFilter button").forEach((b) => (b.onclick = () => {
    state.evFilter = b.dataset.f;
    document.querySelectorAll("#evFilter button").forEach((x) => x.classList.toggle("active", x === b));
    renderEvidence();
  }));
  $("#noteForm").onsubmit = addNote;
  $("#noteAuthor").value = localStorage.getItem("parallax.author") || "";
  await loadProject(ps.value, params.get("run"));
}

async function loadProject(pid, runId) {
  state.runs = await api(`/api/projects/${pid}/runs`);
  const opts = state.runs.map((r) => `<option value="${esc(r.id)}">v${r.version} · ${esc(r.created_at.slice(0, 10))} · ${esc(r.status)}</option>`).join("");
  $("#versionSelect").innerHTML = opts;
  $("#baseVersion").innerHTML = opts;
  const target = runId && state.runs.find((r) => r.id === runId) ? runId : state.runs[0]?.id;
  if (target) await loadRun(target);
}

async function loadRun(runId) {
  state.run = await api(`/api/runs/${runId}`);
  state.compare.clear();
  $("#versionSelect").value = runId;
  const idx = state.runs.findIndex((r) => r.id === runId);
  const base = state.runs[idx + 1] || state.runs[idx];
  $("#baseVersion").value = base?.id;
  location.hash = `project=${$("#projectSelect").value}&run=${runId}`;
  renderHeader();
  renderTable();
  renderRadar();
  renderVersions();
  renderMethod();
  if (state.run.status === "running" || state.run.status === "pending") pollRun(runId);
}

async function pollRun(runId) {
  const s = await api(`/api/runs/${runId}/status`);
  $("#title").textContent = `${state.run.question.title} - running (${s.candidates} candidates, ${s.evidence} evidence, ${s.steps} steps)`;
  if (s.status === "running" || s.status === "pending") setTimeout(() => pollRun(runId), 2000);
  else loadRun(runId);
}

// ------------------------------------------------------------------ helpers
const crits = () => state.run.question.criteria;
const cand = (id) => state.run.candidates.find((c) => c.id === id);
const rankOf = (id) => state.run.ranking.find((r) => r.candidate_id === id);
const pct = (v) => `${Math.max(0, Math.min(100, v * 10))}%`;
const stanceCounts = (cid, critId) => {
  let f = 0, a = 0;
  for (const e of state.run.evidence) {
    if (e.candidate_id !== cid) continue;
    if (critId && !e.criterion_ids.includes(critId)) continue;
    if (e.stance === "supports") f++; else if (e.stance === "conflicts") a++;
  }
  return [f, a];
};
function rangebar(s, bad) {
  return `<div class="${bad ? "bad" : ""}"><div class="rangebar"><span class="r" style="left:${pct(s.low)};width:calc(${pct(s.high)} - ${pct(s.low)})"></span><span class="e" style="left:${pct(s.estimate)}"></span></div></div>`;
}

// ------------------------------------------------------------------ header
function renderHeader() {
  const r = state.run, q = r.question;
  $("#playbook").textContent = `${q.playbook.replace(/_/g, " ")} · v${r.version}`;
  $("#title").textContent = q.title;
  $("#prompt").textContent = q.prompt;
  $("#illustrative").hidden = !r.illustrative;
  $("#reportLink").href = `/api/runs/${r.id}/report.md`;
  const sources = new Set(r.evidence.map((e) => e.citation.source));
  $("#stats").innerHTML = [
    ["Candidates", r.candidates.length], ["Evidence", r.evidence.length],
    ["Sources", sources.size], ["Shortlist", r.config.shortlist_size],
  ].map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("");
}

// ------------------------------------------------------------------ ranking table
function renderTable() {
  const r = state.run;
  const term = $("#search").value.toLowerCase();
  const showAside = $("#showSetAside").checked;
  const head = `<thead><tr><th></th><th>#</th><th>Candidate</th>${crits().map((c) => `<th title="${esc(c.description)}">${esc(c.name)}${c.higher_is_worse ? " ↓" : ""}</th>`).join("")}<th>Overall</th><th>P(shortlist)</th><th>Evidence</th><th>Decision</th></tr></thead>`;
  const ordered = [...r.ranking.map((x) => x.candidate_id), ...r.candidates.filter((c) => c.pruned).map((c) => c.id)];
  const rows = ordered.map((id) => {
    const c = cand(id), rk = rankOf(id);
    if (!c || (term && !c.name.toLowerCase().includes(term))) return "";
    if (!showAside && (c.pruned || rk?.decision === "set_aside")) return "";
    const cells = crits().map((k) => {
      const s = c.scores[k.id];
      if (!s) return "<td>-</td>";
      return `<td class="${k.higher_is_worse ? "bad" : ""}"><div class="cell-label">${esc(s.label)}</div><div class="cell-num">${s.estimate.toFixed(1)} (${s.low.toFixed(1)}–${s.high.toFixed(1)})</div>${rangebar(s, k.higher_is_worse)}</td>`;
    }).join("");
    const [f, a] = stanceCounts(id);
    const tot = Math.max(f + a, 1);
    const top = rk && rk.rank <= r.config.shortlist_size;
    const dec = c.pruned ? "set_aside" : rk?.decision || "";
    return `<tr data-id="${esc(id)}" class="${top ? "top" : ""} ${dec === "set_aside" ? "set-aside" : ""}">
      <td><input type="checkbox" class="cmp" data-id="${esc(id)}" ${state.compare.has(id) ? "checked" : ""} aria-label="Compare"></td>
      <td><span class="rank">${rk ? rk.rank : "–"}</span></td>
      <td><div class="cname">${esc(c.name)}</div><div class="origin">${esc(c.origin.split("(")[0].replace(/_/g, " "))}</div></td>
      ${cells}
      <td>${rk ? `<div class="cell-label">${rk.score.toFixed(1)}</div><div class="cell-num">${rk.score_low.toFixed(1)}–${rk.score_high.toFixed(1)}</div>${rangebar({ low: rk.score_low, high: rk.score_high, estimate: rk.score })}` : "–"}</td>
      <td>${rk ? `<div class="prob">${Math.round(rk.p_top_k * 100)}%<div class="bar"><i style="width:${rk.p_top_k * 100}%"></i></div></div><div class="cell-num">rank ${rk.rank_low}–${rk.rank_high}</div>` : "–"}</td>
      <td><div class="cell-num">${f} for · ${a} against</div><div class="forvs"><span class="f" style="width:${(f / tot) * 100}%"></span><span class="a" style="width:${(a / tot) * 100}%"></span></div></td>
      <td><span class="decision ${dec}">${esc(c.pruned ? "set aside" : dec.replace("_", " "))}</span></td>
    </tr>`;
  }).join("");
  $("#rankTable").innerHTML = head + `<tbody>${rows}</tbody>`;
  document.querySelectorAll("#rankTable tbody tr").forEach((tr) => (tr.onclick = (e) => {
    if (e.target.classList.contains("cmp")) return;
    openDrawer(tr.dataset.id);
  }));
  document.querySelectorAll(".cmp").forEach((cb) => (cb.onchange = () => {
    if (cb.checked) { if (state.compare.size >= 5) { cb.checked = false; return; } state.compare.add(cb.dataset.id); }
    else state.compare.delete(cb.dataset.id);
    renderRadar();
  }));
}

// ------------------------------------------------------------------ radar compare
function renderRadar() {
  $("#cmpCount").textContent = state.compare.size || "";
  const svg = $("#radar"), K = crits(), cx = 260, cy = 220, R = 160;
  const ang = (i) => -Math.PI / 2 + (i * 2 * Math.PI) / K.length;
  const pt = (i, v) => [cx + Math.cos(ang(i)) * R * (v / 10), cy + Math.sin(ang(i)) * R * (v / 10)];
  let g = "";
  for (const lvl of [2.5, 5, 7.5, 10]) g += `<polygon points="${K.map((_, i) => pt(i, lvl).join(",")).join(" ")}" fill="none" stroke="var(--line)"/>`;
  K.forEach((k, i) => {
    const [x, y] = pt(i, 10), [lx, ly] = pt(i, 11.6);
    g += `<line x1="${cx}" y1="${cy}" x2="${x}" y2="${y}" stroke="var(--line)"/>`;
    g += `<text x="${lx}" y="${ly}" text-anchor="middle" dominant-baseline="middle">${esc(k.name.split(" & ")[0])}</text>`;
  });
  const legend = [];
  [...state.compare].forEach((id, j) => {
    const c = cand(id), col = PALETTE[j % PALETTE.length];
    const util = (k, v) => (k.higher_is_worse ? 10 - v : v);
    const est = K.map((k, i) => pt(i, util(k, c.scores[k.id]?.estimate ?? 0)).join(",")).join(" ");
    const lo = K.map((k, i) => pt(i, util(k, k.higher_is_worse ? c.scores[k.id]?.high ?? 0 : c.scores[k.id]?.low ?? 0)).join(",")).join(" ");
    g += `<polygon points="${lo}" fill="none" stroke="${col}" stroke-dasharray="4 3" opacity=".7"/>`;
    g += `<polygon points="${est}" fill="${col}" fill-opacity=".12" stroke="${col}" stroke-width="2"/>`;
    legend.push(`<div class="legend-item"><i style="background:${col}"></i>${esc(c.name)} <span class="muted">(dashed: pessimistic bound)</span></div>`);
  });
  svg.innerHTML = g;
  $("#compareLegend").innerHTML = legend.join("") || `<p class="muted">Nothing selected yet.</p>`;
}

// ------------------------------------------------------------------ versions
async function renderVersions() {
  const base = $("#baseVersion").value;
  if (!base || !state.run) return;
  if (base === state.run.id) { $("#diffTable").innerHTML = `<tr><td class="muted">Only one version of this question exists so far.</td></tr>`; return; }
  const rows = await api(`/api/compare?old=${base}&new=${state.run.id}`);
  const arrow = (ch) => ch === "new" ? `<span class="decision pursue">new</span>` : ch === "dropped" ? `<span class="decision set_aside">dropped</span>` : ch > 0 ? `<span style="color:var(--support)">▲ ${ch}</span>` : ch < 0 ? `<span style="color:var(--conflict)">▼ ${-ch}</span>` : "–";
  $("#diffTable").innerHTML = `<thead><tr><th>Candidate</th><th>Old rank</th><th>New rank</th><th>Movement</th><th>Old score</th><th>New score</th></tr></thead><tbody>` +
    rows.map((r) => `<tr><td class="cname">${esc(r.candidate)}</td><td>${r.old_rank ?? "–"}</td><td>${r.new_rank ?? "–"}</td><td>${arrow(r.change)}</td><td>${r.old_score?.toFixed(2) ?? "–"}</td><td>${r.new_score?.toFixed(2) ?? "–"}</td></tr>`).join("") + "</tbody>";
}

// ------------------------------------------------------------------ method
function renderMethod() {
  const r = state.run, q = r.question, c = r.config;
  $("#method").innerHTML = `
    <h3>Question framing</h3>
    <p>${esc(q.prompt)}</p>
    ${q.constraints.length ? `<p><b>Constraints:</b></p><ul>${q.constraints.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
    ${q.prior_hypotheses.length ? `<p><b>Prior hypotheses:</b></p><ul>${q.prior_hypotheses.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
    <h3>Criteria</h3>
    <ul>${q.criteria.map((k) => `<li><b>${esc(k.name)}</b> (weight ${k.weight}${k.higher_is_worse ? ", lower is better" : ""}): ${esc(k.description)} <span class="muted">Levels: ${k.levels.map(esc).join(" → ")}</span></li>`).join("")}</ul>
    <h3>Search configuration</h3>
    <ul>
      <li>Engine: <code>${esc(r.llm)}</code>; sources: ${c.sources.map((s) => `<code>${esc(s)}</code>`).join(", ")}</li>
      <li>Breadth: ${c.breadth_rounds} round(s) over every candidate and criterion; depth budget: ${c.depth_budget} extra rounds allocated by optimistic utility (exploration weight ${c.exploration_weight}).</li>
      <li>Top ${c.challenge_top_k} candidates red-teamed for disconfirming evidence.</li>
      <li>Ranking: ${c.monte_carlo_samples} Monte-Carlo samples over every score range; P(shortlist) is the share of samples in which a candidate lands in the top ${c.shortlist_size}. Decisions: pursue ≥ 60%, validate ≥ 15%, otherwise set aside.</li>
    </ul>`;
}

// ------------------------------------------------------------------ drawer
let drawerData = null;
async function openDrawer(cid) {
  state.drawerCand = cid;
  drawerData = await api(`/api/runs/${state.run.id}/candidates/${cid}`);
  const { candidate: c, ranking: rk } = drawerData;
  $("#dName").textContent = c.name;
  $("#dRank").textContent = rk ? `Rank ${rk.rank} · P(shortlist) ${Math.round(rk.p_top_k * 100)}% · rank interval ${rk.rank_low}–${rk.rank_high}` : (c.pruned ? "Set aside" : "Unranked");
  $("#dSummary").textContent = c.summary || c.description;
  const voi = rk?.most_uncertain_criterion && crits().find((k) => k.id === rk.most_uncertain_criterion);
  $("#dDecision").innerHTML = (c.pruned ? `<p class="muted">Set aside: ${esc(c.pruned_reason)}</p>` : "") +
    (voi ? `<p><span class="decision ${rk.decision}">${esc(rk.decision.replace("_", " "))}</span> &nbsp;Largest remaining uncertainty: <b>${esc(voi.name)}</b> - the best next analysis or experiment targets this.</p>` : "");
  $("#dScores").innerHTML = crits().map((k) => {
    const s = c.scores[k.id];
    if (!s) return "";
    const [f, a] = stanceCounts(cid, k.id);
    return `<div class="score-row ${k.higher_is_worse ? "bad" : ""}">
      <div><b>${esc(k.name)}</b>${k.higher_is_worse ? ' <span class="muted">(lower is better)</span>' : ""}
        <div class="scale"><div class="track"></div><span class="r" style="left:${pct(s.low)};width:calc(${pct(s.high)} - ${pct(s.low)})"></span><span class="e" style="left:${pct(s.estimate)}"></span></div>
        <div class="levels">${k.levels.map((l) => `<span>${esc(l)}</span>`).join("")}</div></div>
      <div style="text-align:right"><div class="cell-label">${esc(s.label)}</div><div class="cell-num">${s.estimate.toFixed(1)} (${s.low.toFixed(1)}–${s.high.toFixed(1)})</div><div class="cell-num">${f} for · ${a} against</div></div>
      <div class="rationale">${esc(s.rationale)}</div></div>`;
  }).join("");
  $("#dRisks").innerHTML =
    (c.risks.length ? `<h3>Key risks</h3><ul>${c.risks.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : "") +
    (c.next_experiments.length ? `<h3>Suggested next experiments</h3><ul>${c.next_experiments.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : "");
  renderEvidence();
  $("#dTrace").innerHTML = drawerData.trace.map((s) => `<li class="${esc(s.kind)}"><span class="k">${esc(s.kind)}</span>${esc(s.title)}${s.evidence_ids.length ? ` <span class="pill">${s.evidence_ids.length} ev</span>` : ""}${s.detail && s.kind !== "frame" ? `<div class="d">${esc(s.detail.slice(0, 400))}</div>` : ""}</li>`).join("");
  await renderNotes();
  $("#drawer").classList.add("open");
  $("#drawer").setAttribute("aria-hidden", "false");
  $("#scrim").hidden = false;
}

function renderEvidence() {
  if (!drawerData) return;
  const all = drawerData.evidence.sort((x, y) => y.strength - x.strength);
  const list = state.evFilter === "all" ? all : all.filter((e) => e.stance === state.evFilter);
  $("#dEvCount").textContent = `(${list.length} of ${all.length})`;
  const names = Object.fromEntries(crits().map((k) => [k.id, k.name]));
  $("#dEvidence").innerHTML = list.slice(0, 80).map((e) => {
    const cite = e.citation;
    const link = cite.url ? `<a href="${esc(cite.url)}" target="_blank" rel="noopener noreferrer">${esc(cite.identifier || cite.source)}</a>` : esc(cite.identifier || cite.source);
    return `<li class="${esc(e.stance)}"><div>${esc(e.claim)}</div>
      <div class="meta"><span>${esc(e.stance)} · strength ${e.strength.toFixed(2)}</span><span>${esc(cite.source)} ${link}${cite.year ? ` · ${cite.year}` : ""}</span>${e.criterion_ids.length ? `<span>${e.criterion_ids.map((i) => esc(names[i] || i)).join(", ")}</span>` : ""}</div>
      ${cite.title ? `<div class="meta">${esc(cite.title)}</div>` : ""}</li>`;
  }).join("") || `<li class="muted">No evidence in this view.</li>`;
}

async function renderNotes() {
  const notes = (await api(`/api/runs/${state.run.id}/notes`)).filter((n) => n.candidate_id === state.drawerCand);
  $("#dNotes").innerHTML = notes.map((n) => `<li><div class="who">${esc(n.author)} · ${esc(n.created_at.slice(0, 16).replace("T", " "))}</div>${esc(n.body)}</li>`).join("") || `<li class="muted">No notes yet.</li>`;
}

async function addNote(e) {
  e.preventDefault();
  const body = $("#noteBody").value.trim();
  if (!body) return;
  const author = $("#noteAuthor").value.trim() || "anonymous";
  localStorage.setItem("parallax.author", author);
  await api(`/api/runs/${state.run.id}/notes`, {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ body, author, candidate_id: state.drawerCand }),
  });
  $("#noteBody").value = "";
  renderNotes();
}

function closeDrawer() {
  $("#drawer").classList.remove("open");
  $("#drawer").setAttribute("aria-hidden", "true");
  $("#scrim").hidden = true;
}

function showTab(name) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  document.querySelectorAll(".panel").forEach((p) => (p.hidden = p.id !== `tab-${name}`));
}

init().catch((err) => { $("#title").textContent = "Failed to load workspace"; $("#prompt").textContent = err.message; });
