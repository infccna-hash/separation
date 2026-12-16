/* Séparation Laghouat / Aflou — interface */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const S = { job: null, ref: null, communes: {}, view: "review", page: 1, size: 50, selected: new Set(), polling: null, map: null };
const STATUS_LABEL = { CONFIRME: "Confirmé", CODE_SEUL: "Code seul", MEME_WILAYA: "Même wilaya", ADRESSE_SEULE: "Adresse seule", CONFLIT: "Conflit", INCONNU: "Inconnu", HORS_WILAYA: "Hors wilaya", INDICE: "Indice" };
const WIL_LABEL = { AFLOU: "Aflou", LAGHOUAT: "Laghouat", A_VERIFIER: "À vérifier", AUTRE: "Hors wilaya" };

async function api(path, opts = {}) {
  const o = { ...opts };
  if (o.json !== undefined) { o.body = JSON.stringify(o.json); o.headers = { "Content-Type": "application/json" }; delete o.json; }
  const t0 = performance.now();
  const r = await fetch(path, o);
  let d = null;
  try { d = await r.json(); } catch { /* non-json */ }
  timing(t0, r);
  if (!r.ok) throw new Error((d && d.detail) || `Erreur ${r.status}`);
  return d;
}
/* time of each request in this browser, and the server's share (Server-Timing): sent every minute for the Système page */
const RUM = [];
function timing(t0, r) {
  const m = /dur=([\d.]+)/.exec(r.headers.get("Server-Timing") || "");
  if (m) RUM.push([Math.round(performance.now() - t0), Math.round(+m[1])]);
}
setInterval(() => {
  if (!RUM.length) return;
  const samples = RUM.splice(0, 200);
  fetch("/api/v/rum", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ samples }) }).catch(() => {});
}, 60000);
function toast(msg, err = false) {
  const t = $("#toast"); t.textContent = msg; t.className = "show" + (err ? " err" : "");
  clearTimeout(t._h); t._h = setTimeout(() => (t.className = ""), err ? 6000 : 2800);
}
const safe = (fn) => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message, true); } };
const fmt = (n) => (n ?? 0).toLocaleString("fr-FR");
const cname = (code) => (S.communes[code] ? `${code} ${S.communes[code].name_fr}` : code || "—");

/* ---------------------------------------------------------------- tabs */
function showTab(name) {
  $$(".tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
  $$(".tab").forEach((t) => t.classList.toggle("on", t.id === "tab-" + name));
  if (name === "resultats") loadSummary();
  if (name === "verif") loadRows();
  if (name === "motscles") { loadKeywords(); if (S.job?.analyzed) learn(); }
  if (name === "carte") loadMap();
  if (name === "referentiel") renderRef();
  if (name === "parametres") loadSettings();
  if (name === "export") fillWindev();
  if (name === "equipe") loadTeam();
  if (name === "stats") loadStats();
  clearInterval(S.sysTimer);
  if (name === "systeme") { loadSystem(); S.sysTimer = setInterval(() => { if ($("#syAuto").checked && !document.hidden) loadSystem(false); }, 10000); }
  location.hash = name;
}
$$(".tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
$$("[data-goto]").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.goto)));

/* ---------------------------------------------------------------- reference */
async function loadRef() {
  S.ref = await api("/api/reference");
  S.communes = Object.fromEntries(S.ref.communes.map((c) => [c.code, c]));
  const opts = (withSpecial) =>
    `<option value="">— commune —</option>` +
    ["AFLOU", "LAGHOUAT"].map((w) => `<optgroup label="Wilaya ${WIL_LABEL[w]}">` +
      S.ref.communes.filter((c) => c.wilaya === w).map((c) => `<option value="${c.code}">${c.code} ${esc(c.name_fr)}</option>`).join("") + "</optgroup>").join("") +
    (withSpecial ? `<option value="AUTRE">Hors wilaya</option><option value="RESET">↺ Annuler ma décision</option>` : "");
  S.communeOptions = opts(true);
  $("#bulkCode").innerHTML = opts(true);
  $("#kCode").innerHTML = opts(false);
  $("#fCommune").innerHTML = `<option value="">Toutes communes</option>` + S.ref.communes.map((c) => `<option value="${c.code}">${c.code} ${esc(c.name_fr)}</option>`).join("");
  $("#fStatus").innerHTML = `<option value="">Tous statuts</option>` + Object.entries(STATUS_LABEL).map(([k, v]) => `<option value="${k}">${v}</option>`).join("");
}

/* ---------------------------------------------------------------- jobs */
async function loadJobs() {
  const jobs = await api("/api/jobs");
  $("#noJobs").classList.toggle("hidden", jobs.length > 0);
  $("#jobsTable tbody").innerHTML = jobs.map((j) => `
    <tr><td><b>${esc(j.filename)}</b><div class="who">${fmt(j.row_count)} lignes · ${esc(j.created)}</div></td>
    <td>${j.analyzed ? '<span class="b AFLOU">analysé</span>' : '<span class="b st">à analyser</span>'}</td>
    <td style="text-align:right"><button data-open="${j.id}">Ouvrir</button> <button class="ghost danger" data-del="${j.id}" title="Supprimer">✕</button></td></tr>`).join("");
  $$("[data-open]").forEach((b) => b.addEventListener("click", safe(() => openJob(+b.dataset.open, true))));
  $$("[data-del]").forEach((b) => b.addEventListener("click", safe(async () => {
    if (!confirm("Supprimer ce fichier et toutes ses décisions de l'application ? (le fichier d'origine sur votre disque n'est pas touché)")) return;
    await api(`/api/jobs/${b.dataset.del}`, { method: "DELETE" });
    if (S.job?.id === +b.dataset.del) { S.job = null; localStorage.removeItem("job"); setCurrent(); $("#mappingCard").classList.add("hidden"); }
    loadJobs();
  })));
}

function setCurrent() {
  $("#currentJob").innerHTML = S.job ? `Fichier ouvert : <b>${esc(S.job.filename)}</b><br>${fmt(S.job.row_count)} lignes · encodage ${esc(S.job.encoding)}` : "Aucun fichier ouvert";
}

async function openJob(id, jump) {
  const d = await api(`/api/jobs/${id}`);
  S.job = d.job;
  try { localStorage.setItem("job", id); } catch {}
  setCurrent();
  renderMapping(null);
  if (d.task && d.task.state === "running") pollTask();
  if (jump) showTab(S.job.analyzed ? "resultats" : "fichier");
  if (S.job.analyzed) loadSummary();
}

/* upload */
const drop = $("#drop");
["dragover", "dragenter"].forEach((e) => drop.addEventListener(e, (ev) => { ev.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((e) => drop.addEventListener(e, () => drop.classList.remove("over")));
drop.addEventListener("drop", (ev) => { ev.preventDefault(); if (ev.dataTransfer.files[0]) upload(ev.dataTransfer.files[0]); });
$("#fileInput").addEventListener("change", (e) => e.target.files[0] && upload(e.target.files[0]));

function showBar(kind, msg, pct, count) {
  $("#taskBar").classList.remove("hidden");
  $("#taskKind").textContent = kind;
  $("#taskMsg").textContent = msg;
  $("#taskProg").style.width = pct + "%";
  $("#taskCount").textContent = count || "";
}
function uploadWithProgress(fd) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open("POST", "/api/upload");
    x.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      const pct = Math.round((100 * e.loaded) / e.total);
      showBar("Envoi", "du fichier", pct, `${(e.loaded / 1048576).toFixed(1)} / ${(e.total / 1048576).toFixed(1)} Mo`);
      if (pct >= 100) showBar("Lecture", "du fichier et détection des colonnes…", 100, "");
    };
    x.onload = () => {
      $("#taskBar").classList.add("hidden");
      let d = null;
      try { d = JSON.parse(x.responseText); } catch {}
      if (x.status === 401) { location.href = "/login.html"; return; }
      if (x.status >= 200 && x.status < 300) resolve(d);
      else reject(new Error((d && d.detail) || `Erreur ${x.status}`));
    };
    x.onerror = () => { $("#taskBar").classList.add("hidden"); reject(new Error("Envoi interrompu")); };
    x.send(fd);
  });
}
const upload = safe(async (file) => {
  const fd = new FormData();
  fd.append("file", file);
  fd.append("encoding", $("#encUpload").value);
  showBar("Envoi", "du fichier", 0, "");
  const d = await uploadWithProgress(fd);
  S.job = d.job;
  try { localStorage.setItem("job", d.job.id); } catch {}
  setCurrent();
  renderMapping(d.preview);
  loadJobs();
  toast(`${fmt(d.job.row_count)} lignes lues`);
});

let lastPreview = null;
async function renderMapping(preview) {
  const j = S.job;
  if (!j) return;
  if (!preview) {
    // fetch a few rows from the file for preview
    const r = await api(`/api/jobs/${j.id}/preview`);
    S.job = r.job;
    preview = r.preview;
  }
  lastPreview = preview;
  const jj = S.job;
  $("#mappingCard").classList.remove("hidden");
  const colOpts = (sel) => `<option value="">(aucune)</option>` + jj.columns.map((c) => `<option ${c === sel ? "selected" : ""}>${esc(c)}</option>`).join("");
  $("#mapCode").innerHTML = colOpts(jj.code_col);
  $("#mapId").innerHTML = colOpts(jj.id_col);
  $("#mapAddr").innerHTML = jj.columns.map((c) => `<label><input type="checkbox" value="${esc(c)}" ${jj.addr_cols.includes(c) ? "checked" : ""}> ${esc(c)}</label>`).join("");
  const hints = jj.hint_cols || [];
  $("#mapHint").innerHTML = jj.columns.map((c) => `<label><input type="checkbox" value="${esc(c)}" ${hints.includes(c) ? "checked" : ""}> ${esc(c)}</label>`).join("");
  $("#mapEnc").value = jj.encoding;
  $("#mapEnc").closest("label").classList.toggle("hidden", !(jj.ext === ".dbf" || jj.ext === ".csv"));
  $("#sheetWrap").classList.toggle("hidden", !(jj.sheets && jj.sheets.length > 1));
  $("#mapSheet").innerHTML = (jj.sheets || []).map((s) => `<option ${s === jj.sheet ? "selected" : ""}>${esc(s)}</option>`).join("");
  $("#rowCount").textContent = `${fmt(jj.row_count)} lignes`;
  renderPreview();
}
function renderPreview() {
  const jj = S.job, p = lastPreview || [];
  const code = $("#mapCode").value, id = $("#mapId").value;
  const addr = $$("#mapAddr input:checked").map((i) => i.value);
  const hint = $$("#mapHint input:checked").map((i) => i.value);
  const cls = (c) => (c === code ? "sel-code" : addr.includes(c) ? "sel-addr" : c === id ? "sel-id" : hint.includes(c) ? "sel-hint" : "");
  $("#previewTable").innerHTML = `<thead><tr>${jj.columns.map((c) => `<th class="${cls(c)}">${esc(c)}</th>`).join("")}</tr></thead>
    <tbody>${p.map((r) => `<tr>${jj.columns.map((c) => `<td dir="auto">${esc(r[c])}</td>`).join("")}</tr>`).join("")}</tbody>`;
}
["#mapCode", "#mapId"].forEach((s) => $(s).addEventListener("change", renderPreview));
$("#mapAddr").addEventListener("change", renderPreview);
$("#mapHint").addEventListener("change", renderPreview);
const reloadWith = safe(async (body) => {
  const r = await api(`/api/jobs/${S.job.id}/reload`, { method: "POST", json: body });
  S.job = r.job; setCurrent(); renderMapping(r.preview);
});
$("#mapEnc").addEventListener("change", () => reloadWith({ encoding: $("#mapEnc").value }));
$("#mapSheet").addEventListener("change", () => reloadWith({ sheet: $("#mapSheet").value }));

$("#btnAnalyze").addEventListener("click", safe(async () => {
  const body = { code_col: $("#mapCode").value, id_col: $("#mapId").value, addr_cols: $$("#mapAddr input:checked").map((i) => i.value), hint_cols: $$("#mapHint input:checked").map((i) => i.value) };
  await api(`/api/jobs/${S.job.id}/analyze`, { method: "POST", json: body });
  Object.assign(S.job, body);
  pollTask(() => { S.job.analyzed = 1; showTab("resultats"); loadJobs(); });
}));

/* ---------------------------------------------------------------- background tasks */
const KIND = { analyse: "Analyse", ia: "DeepSeek", geo: "Carte", export: "Export" };
function pollTask(onDone) {
  clearInterval(S.polling);
  const bar = $("#taskBar");
  const tick = async () => {
    if (!S.job) return;
    let t;
    try { t = await api(`/api/jobs/${S.job.id}/task`); } catch { return; }
    if (t.state === "running") {
      bar.classList.remove("hidden");
      $("#taskKind").textContent = KIND[t.kind] || t.kind;
      $("#taskMsg").textContent = t.message || "en cours…";
      $("#taskProg").style.width = (t.total ? (100 * t.done) / t.total : 5) + "%";
      $("#taskCount").textContent = t.total ? `${fmt(t.done)} / ${fmt(t.total)}` : "";
      return;
    }
    clearInterval(S.polling);
    bar.classList.add("hidden");
    if (t.state === "error") toast(`${KIND[t.kind] || ""} : ${t.message}`, true);
    else if (t.state === "done") {
      toast(`${KIND[t.kind] || "Tâche"} terminée`);
      S.job.analyzed = 1;
      if (onDone) onDone(t);
      refreshCurrent();
    }
  };
  S.polling = setInterval(tick, 700);
  tick();
}
function refreshCurrent() {
  const on = $(".tab.on")?.id?.replace("tab-", "");
  if (on === "resultats") loadSummary();
  else if (on === "verif") { loadRows(); loadSummary(true); }
  else loadSummary(true);
}

/* ---------------------------------------------------------------- summary */
async function loadSummary(quiet) {
  if (!S.job) return;
  const d = await api(`/api/jobs/${S.job.id}`);
  const s = d.summary;
  if (!s) { if (!quiet) $("#kpis").innerHTML = `<div class="card">Lancez d'abord l'analyse (onglet 1).</div>`; return; }
  const w = s.wilaya;
  $("#pillReview").textContent = w.A_VERIFIER ? fmt(w.A_VERIFIER) : "";
  if (quiet && $(".tab.on").id !== "tab-resultats") return;
  const total = Object.values(w).reduce((a, b) => a + b, 0);
  $("#kpis").innerHTML = ["AFLOU", "LAGHOUAT", "A_VERIFIER", "AUTRE"].map((k) =>
    `<div class="kpi ${k}"><div class="n">${fmt(w[k] || 0)}</div><div class="l">${k === "AFLOU" ? "Wilaya d'Aflou" : k === "LAGHOUAT" ? "Wilaya de Laghouat" : WIL_LABEL[k]} · ${total ? ((100 * (w[k] || 0)) / total).toFixed(1) : 0} %</div></div>`).join("");
  const st = s.status, max = Math.max(1, ...Object.values(st));
  $("#statusBars").innerHTML = `<div class="bars">` + Object.keys(STATUS_LABEL).filter((k) => st[k]).map((k) =>
    `<div class="bar"><span>${STATUS_LABEL[k]}</span><div class="track"><div class="fill ${["CONFLIT", "INCONNU"].includes(k) ? "rev" : ""}" style="width:${(100 * st[k]) / max}%"></div></div><span class="num">${fmt(st[k])}</span></div>`).join("") +
    `</div><p class="muted small">Décidé par : ${Object.entries(s.decided_by).map(([k, v]) => `${k === "AUTO" ? "moteur" : k === "MANUEL" ? "vous" : k} ${fmt(v)}`).join(" · ")}${s.ai_pending ? ` · ${fmt(s.ai_pending)} suggestions IA en attente` : ""}${s.geo_pending ? ` · ${fmt(s.geo_pending)} suggestions Maps en attente` : ""}</p>`;
  const cm = Math.max(1, ...s.communes.map((c) => c.n));
  const sorted = [...s.communes].sort((a, b) => (S.communes[a.code]?.wilaya || "").localeCompare(S.communes[b.code]?.wilaya || "") || a.code.localeCompare(b.code));
  $("#communeBars").innerHTML = sorted.map((c) => {
    const cc = S.communes[c.code] || {};
    return `<div class="bars"><div class="bar"><span title="${esc(cc.name_ar || "")}">${c.code} ${esc(cc.name_fr || "")}</span><div class="track"><div class="fill ${cc.wilaya}" style="width:${(100 * c.n) / cm}%"></div></div><span class="num">${fmt(c.n)}</span></div></div>`;
  }).join("");
}
$("#btnAI").addEventListener("click", safe(async () => {
  await api(`/api/jobs/${S.job.id}/ai`, { method: "POST", json: { scope: "review" } });
  pollTask();
}));
$("#btnGeo").addEventListener("click", safe(async () => {
  await api(`/api/jobs/${S.job.id}/geo`, { method: "POST", json: {} });
  pollTask();
}));
$("#btnReanalyze").addEventListener("click", safe(async () => {
  await api(`/api/jobs/${S.job.id}/analyze`, { method: "POST", json: {} });
  pollTask();
}));

/* ---------------------------------------------------------------- review table */
$$("#viewSeg button").forEach((b) => b.addEventListener("click", () => {
  $$("#viewSeg button").forEach((x) => x.classList.toggle("on", x === b));
  S.view = b.dataset.v; S.page = 1; loadRows();
}));
["#fStatus", "#fCommune"].forEach((s) => $(s).addEventListener("change", () => { S.page = 1; loadRows(); }));
let searchT;
$("#fSearch").addEventListener("input", () => { clearTimeout(searchT); searchT = setTimeout(() => { S.page = 1; loadRows(); }, 300); });
$("#prev").addEventListener("click", () => { if (S.page > 1) { S.page--; loadRows(); } });
$("#next").addEventListener("click", () => { S.page++; loadRows(); });

const loadRows = safe(async () => {
  if (!S.job?.analyzed) { $("#rowsTable").innerHTML = `<tr><td class="muted">Lancez d'abord l'analyse.</td></tr>`; return; }
  const q = new URLSearchParams({ view: S.view, status: $("#fStatus").value, commune: $("#fCommune").value, q: $("#fSearch").value, page: S.page, size: S.size, sort: S.view === "review" ? "group" : "idx" });
  const d = await api(`/api/jobs/${S.job.id}/rows?${q}`);
  S.addrMax = d.addr_max || 50;
  const pages = Math.max(1, Math.ceil(d.total / d.size));
  if (S.page > pages) { S.page = pages; return loadRows(); }
  $("#pageInfo").textContent = `${fmt(d.total)} lignes · page ${S.page} / ${pages}`;
  S.selected.clear(); updateSel();
  const idCol = S.job.id_col;
  $("#rowsTable").innerHTML = `<thead><tr>
      <th><input type="checkbox" id="selAll"></th><th>#</th>${idCol ? `<th>${esc(idCol)}</th>` : ""}
      <th>Code saisi</th><th>Adresse</th><th>Statut</th><th>Trouvé dans l'adresse</th><th>Suggestions</th><th>Décision</th></tr></thead>
    <tbody>${d.items.map(rowHtml).join("") || `<tr><td colspan="9" class="muted">Rien à afficher.</td></tr>`}</tbody>`;
  $("#selAll").addEventListener("change", (e) => { $$(".rsel").forEach((c) => { c.checked = e.target.checked; c.checked ? S.selected.add(+c.value) : S.selected.delete(+c.value); }); updateSel(); });
  $$(".rsel").forEach((c) => c.addEventListener("change", () => { c.checked ? S.selected.add(+c.value) : S.selected.delete(+c.value); updateSel(); }));
  $$("select.dec").forEach((s) => s.addEventListener("change", () => decide([+s.dataset.idx], s.value)));
  $$(".addrIn").forEach((inp) => inp.addEventListener("change", safe(async () => {
    const r = await api(`/api/jobs/${S.job.id}/address`, { method: "POST", json: { idx: +inp.dataset.idx, address: inp.value } });
    inp.value = r.address || "";
    inp.classList.toggle("edited", !!r.address);
    toast(r.address ? "Adresse corrigée enregistrée" : "Correction d'adresse retirée");
  })));
  $$("button[data-acc]").forEach((b) => b.addEventListener("click", () => decide([+b.dataset.idx], b.dataset.acc)));
});

function rowHtml(r) {
  const idCol = S.job.id_col;
  const decided = !r.needs_review;
  const cand = (r.det_candidates || []).map(([c, s]) =>
    `<button class="chip" data-acc="${c}" data-idx="${r.idx}" title="Affecter ${esc(cname(c))}">${esc(cname(c))} <span class="sc">${s}</span></button>`).join("") ||
    `<span class="muted small">rien</span>`;
  let sugg = "";
  if (r.det_keyword) sugg += `<div class="who">mot-clé « ${esc(r.det_keyword)} »</div>`;
  if (r.hint_info) sugg += `<div class="who" title="Colonne indice">indice : ${esc(r.hint_info)}</div>`;
  if (r.ai_code) sugg += `<button class="chip ai" data-acc="${r.ai_code}" data-idx="${r.idx}" title="${esc(r.ai_reason)}">IA : ${esc(cname(r.ai_code))} <span class="sc">${r.ai_conf}%</span></button>`;
  else if (r.ai_conf === 0) sugg += `<span class="chip ai" title="${esc(r.ai_reason)}">IA : incertain</span>`;
  if (r.geo_code) sugg += `<button class="chip geo" data-acc="${r.geo_code}" data-idx="${r.idx}" title="${esc(r.geo_label)}">Carte : ${esc(cname(r.geo_code))}</button>`;
  else if (r.geo_label) {
    const gl = String(r.geo_label).startsWith("erreur") ? "erreur" : (r.geo_label === "introuvable" ? "introuvable" : "hors zone");
    sugg += `<span class="chip geo" title="${esc(r.geo_label)}">Carte : ${gl}</span>`;
  }
  const gm = `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(r.address + ", Algérie")}`;
  const val = decided ? (r.final_wilaya === "AUTRE" ? "AUTRE" : r.final_code) : "";
  const opts = S.communeOptions.replace(`value="${val}"`, `value="${val}" selected`);
  return `<tr class="${decided ? "done" : ""}">
    <td><input type="checkbox" class="rsel" value="${r.idx}"></td>
    <td class="mono">${r.idx + 1}</td>
    ${idCol ? `<td class="mono">${esc(r.data[idCol])}</td>` : ""}
    <td class="mono">${esc(r.code_raw) || '<span class="muted">vide</span>'}</td>
    <td class="addr" dir="auto">${esc(r.address) || '<span class="muted">vide</span>'} <a class="maplink" href="${gm}" target="_blank" rel="noopener" title="Voir sur Google Maps">↗</a>${r.same_count > 1 ? ` <span class="b st" title="Lignes à vérifier avec la même adresse">×${r.same_count}</span>` : ""}
      <div class="addrfix"><input class="addrIn${r.addr_edit ? " edited" : ""}" data-idx="${r.idx}" dir="auto" maxlength="${S.addrMax || 50}" value="${esc(r.addr_edit || "")}" placeholder="corriger l'adresse (${S.addrMax || 50} car. max)" title="${r.addr_edit_user ? "corrigée par " + esc(r.addr_edit_user) : "laisser vide = adresse ajustée automatiquement"}"></div></td>
    <td><span class="b st">${STATUS_LABEL[r.status] || r.status}</span></td>
    <td>${cand}</td>
    <td>${sugg || '<span class="muted small">—</span>'}</td>
    <td><select class="dec" data-idx="${r.idx}">${opts}</select>
      <div class="who">${decided ? `<span class="b ${r.final_wilaya}">${WIL_LABEL[r.final_wilaya] || ""}</span> ${r.decided_by === "AUTO" ? "moteur" : r.decided_by === "MANUEL" ? "vous" : r.decided_by}` : '<span class="b rev">à vérifier</span>'}</div></td>
  </tr>`;
}
function updateSel() { $("#selCount").textContent = `${S.selected.size} sélectionné${S.selected.size > 1 ? "s" : ""}`; }

const decide = safe(async (idxs, code) => {
  if (!code || !idxs.length) return;
  const d = await api(`/api/jobs/${S.job.id}/decide`, { method: "POST", json: { idxs, code, same_address: $("#sameAddr").checked } });
  const n = d.updated || idxs.length;
  toast(code === "RESET" ? "Décision annulée" : `${n} ligne${n > 1 ? "s" : ""} → ${code === "AUTRE" ? "hors wilaya" : cname(code)}`);
  loadRows(); loadSummary(true);
});
$("#btnBulk").addEventListener("click", () => {
  if (!S.selected.size) return toast("Cochez d'abord des lignes", true);
  if (!$("#bulkCode").value) return toast("Choisissez une commune", true);
  decide([...S.selected], $("#bulkCode").value);
});
const accept = (source, extra = {}) => safe(async () => {
  const d = await api(`/api/jobs/${S.job.id}/accept`, { method: "POST", json: { source, ...extra } });
  toast(`${fmt(d.updated)} lignes validées`);
  loadRows(); loadSummary(true);
});
$("#btnAcceptAI").addEventListener("click", (e) => { if (e.target.tagName !== "INPUT") accept("ai", { min_conf: +$("#aiMin").value })(); });
$("#btnAcceptGeo").addEventListener("click", () => accept("geo")());
$("#btnAcceptAddr").addEventListener("click", () => {
  if (confirm("Pour toutes les lignes à vérifier où une commune a été trouvée avec un score ≥ 85 dans l'adresse, retenir cette commune ?")) accept("address", { min_conf: 85 })();
});

/* ---------------------------------------------------------------- keywords & learning */
let testT;
["#tCode", "#tAddr"].forEach((s) => $(s).addEventListener("input", () => {
  clearTimeout(testT);
  testT = setTimeout(safe(async () => {
    if (!$("#tAddr").value.trim() && !$("#tCode").value.trim()) { $("#tResult").textContent = "Le résultat s'affiche pendant la saisie."; return; }
    const r = await api("/api/test-address", { method: "POST", json: { code: $("#tCode").value, address: $("#tAddr").value } });
    $("#tResult").classList.remove("muted");
    $("#tResult").innerHTML = `<div><span class="b st">${STATUS_LABEL[r.status]}</span> ${r.final_wilaya ? `<span class="b ${r.final_wilaya}">${WIL_LABEL[r.final_wilaya] || r.final_wilaya}</span>` : '<span class="b rev">à vérifier</span>'} <b>${esc(cname(r.final_code))}</b> · confiance ${r.confidence}</div>
      <div class="who" style="margin-top:6px">Code lu : ${esc(r.code_norm || r.code_kind)} · adresse : ${r.det_candidates.map(([c, s]) => esc(cname(c)) + " (" + s + ")").join(", ") || "rien"} · méthode ${esc(r.det_method)}${r.det_keyword ? ` (« ${esc(r.det_keyword)} »)` : ""}</div>`;
  }), 250);
}));

const loadKeywords = safe(async () => {
  const k = await api("/api/keywords");
  const nLearned = k.filter((x) => (x.note || "").startsWith("appris")).length;
  $("#kwInfo").innerHTML = k.length ? `${fmt(k.length)} mot${k.length > 1 ? "s" : ""}-clé${k.length > 1 ? "s" : ""} dont ${fmt(nLearned)} appris. Ils s'appliquent à <b>tous</b> les fichiers analysés : supprimez ceux appris sur un fichier d'essai avant de traiter les vraies données.` : "";
  $("#kwClear").classList.toggle("hidden", !nLearned);
  $("#kwTable").innerHTML = k.length ? `<thead><tr><th>Mot-clé</th><th>Commune</th><th>Origine</th><th></th></tr></thead><tbody>` + k.map((x) =>
    `<tr><td dir="auto">${esc(x.keyword)}</td><td>${esc(cname(x.code))} <span class="b ${S.communes[x.code]?.wilaya}">${WIL_LABEL[S.communes[x.code]?.wilaya] || ""}</span></td><td class="small muted">${esc(x.note || "manuel")}</td><td style="text-align:right"><button class="ghost danger" data-kdel="${x.id}">✕</button></td></tr>`).join("") + "</tbody>"
    : `<tbody><tr><td class="muted">Aucun mot-clé.</td></tr></tbody>`;
  $$("[data-kdel]").forEach((b) => b.addEventListener("click", safe(async () => { await api(`/api/keywords/${b.dataset.kdel}`, { method: "DELETE" }); loadKeywords(); })));
});
$("#btnAddKw").addEventListener("click", safe(async () => {
  const keyword = $("#kWord").value.trim(), code = $("#kCode").value;
  if (!keyword || !code) return toast("Mot-clé et commune obligatoires", true);
  await api("/api/keywords", { method: "POST", json: { keyword, code } });
  $("#kWord").value = ""; loadKeywords();
  toast("Ajouté. Relancez l'analyse pour l'appliquer.");
}));

const learn = safe(async () => {
  if (!S.job?.analyzed) { $("#learnTable").innerHTML = `<tr><td class="muted">Analysez un fichier d'abord.</td></tr>`; return; }
  const d = await api(`/api/jobs/${S.job.id}/learn?min_support=${$("#lSupport").value}&min_purity=${$("#lPurity").value / 100}`);
  $("#learnTable").innerHTML = d.suggestions.length ? `<thead><tr><th></th><th>Terme</th><th>Commune</th><th title="Dossiers confirmés contenant ce terme">Vu</th><th>Pureté</th><th title="Cas à vérifier que ce terme résoudrait">Résout</th></tr></thead><tbody>` +
    d.suggestions.map((s, i) => `<tr><td><input type="checkbox" class="lsel" data-i="${i}" ${s.would_fix > 0 && s.purity >= 0.95 ? "checked" : ""}></td>
      <td dir="auto"><b>${esc(s.term)}</b></td><td>${esc(cname(s.code))}</td><td>${s.support}</td><td>${Math.round(s.purity * 100)} %</td><td>${s.would_fix || ""}</td></tr>`).join("") + "</tbody>"
    : `<tbody><tr><td class="muted">Aucun terme assez fréquent.</td></tr></tbody>`;
  S.learned = d.suggestions;
  const hrows = Object.entries(d.hints || {}).flatMap(([col, h]) => (h.values || []).map((v) => ({ col, ...v })));
  $("#hintTable").innerHTML = hrows.length ? `<thead><tr><th>Colonne</th><th>Valeur</th><th>Wilaya</th><th>Commune</th><th>Vu</th><th>Pureté</th></tr></thead><tbody>` +
    hrows.map((h) => `<tr><td>${esc(h.col)}</td><td dir="auto"><b>${esc(h.value)}</b></td><td><span class="b ${h.wilaya}">${WIL_LABEL[h.wilaya] || h.wilaya}</span></td><td>${h.code ? esc(cname(h.code)) : '<span class="muted">plusieurs</span>'}</td><td>${h.support}</td><td>${Math.round(h.wpurity * 100)} %</td></tr>`).join("") + "</tbody>"
    : `<tbody><tr><td class="muted">Aucune colonne indice choisie (onglet Fichier), ou rien d'assez fiable.</td></tr></tbody>`;
  $("#unknownTerms").innerHTML = d.unknown.map((u) =>
    `<span class="chip" dir="auto">${esc(u.term)} <span class="sc">${u.count}</span><select data-term="${esc(u.term)}"><option value="">→ commune</option>${S.ref.communes.map((c) => `<option value="${c.code}">${c.code} ${esc(c.name_fr)}</option>`).join("")}</select></span>`).join("") || '<span class="muted">Rien.</span>';
  $$("#unknownTerms select").forEach((s) => s.addEventListener("change", safe(async () => {
    if (!s.value) return;
    await api("/api/keywords", { method: "POST", json: { keyword: s.dataset.term, code: s.value } });
    toast(`« ${s.dataset.term} » → ${cname(s.value)}`); loadKeywords();
  })));
});
$("#btnLearn").addEventListener("click", learn);
$("#btnAddLearned").addEventListener("click", safe(async () => {
  const items = $$(".lsel:checked").map((c) => S.learned[+c.dataset.i]).map((s) => ({ keyword: s.term, code: s.code, note: `appris (${s.support}, ${Math.round(s.purity * 100)}%) — ${S.job.filename}` }));
  if (!items.length) return toast("Rien de coché", true);
  await api("/api/keywords", { method: "POST", json: { items } });
  await api(`/api/jobs/${S.job.id}/analyze`, { method: "POST", json: {} });
  loadKeywords();
  pollTask(() => learn());
}));

/* ---------------------------------------------------------------- map */
const loadMap = safe(async () => {
  if (!window.L) { $("#map").innerHTML = '<p class="muted" style="padding:20px">La carte nécessite une connexion Internet.</p>'; return; }
  if (!S.map) {
    S.map = L.map("map").setView([34.0, 2.4], 8);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 18, attribution: "© OpenStreetMap" }).addTo(S.map);
    S.layer = L.layerGroup().addTo(S.map);
  }
  setTimeout(() => S.map.invalidateSize(), 50);
  S.layer.clearLayers();
  const d = await api(S.job ? `/api/jobs/${S.job.id}/map` : "/api/reference");
  const communes = d.communes || d.communes;
  const color = (w) => (w === "AFLOU" ? "#0f766e" : w === "LAGHOUAT" ? "#b45309" : "#b42318");
  (communes || []).filter((c) => c.lat).forEach((c) =>
    L.circle([c.lat, c.lng], { radius: 6000, color: color(c.wilaya), weight: 1, fillOpacity: 0.08 }).bindTooltip(`${c.code} ${c.name_fr}`).addTo(S.layer));
  (d.points || []).forEach((p) =>
    L.circleMarker([p.lat, p.lng], { radius: 4, color: p.needs_review ? "#b42318" : color(p.final_wilaya), weight: 1, fillOpacity: 0.8 })
      .bindPopup(`<b>#${p.idx + 1}</b><br>${esc(p.address)}<br>Maps : ${esc(cname(p.geo_code))}<br>Décision : ${esc(cname(p.final_code))}`).addTo(S.layer));
  if (!(communes || []).some((c) => c.lat)) toast("Allez dans Référentiel puis « Localiser les centres » pour placer les communes sur la carte.");
});

/* ---------------------------------------------------------------- export */
$("#btnExport").addEventListener("click", safe(async () => {
  if (!S.job?.analyzed) return toast("Analysez un fichier d'abord", true);
  const formats = [$("#xDbf").checked && "dbf", $("#xXlsx").checked && "xlsx"].filter(Boolean);
  const windev = { enabled: $("#wdOn").checked, table: $("#wdTable").value.trim(), key: $("#wdKey").value,
    code_field: $("#wdCode").value, wilaya_field: $("#wdWil").value.trim(),
    address_field: $("#wdAddr").value.trim(), address_len: +$("#wdAddrLen").value || 50,
    ville_field: $("#wdVille").value.trim(), ville_len: +$("#wdVilleLen").value || 15,
    drop_commune: $("#wdDropCommune").checked,
    target: ($("input[name=wdTarget]:checked") || {}).value || "old" };
  try { localStorage.setItem("wd_" + S.job.id, JSON.stringify(windev)); } catch {}
  $("#btnExport").disabled = true;
  $("#exportResult").innerHTML = '<p class="muted">Génération en cours… la barre en haut de la page montre l\'avancement.</p>';
  await api(`/api/jobs/${S.job.id}/export`, { method: "POST", json: { formats, fix_code: $("#xFix").checked, windev } });
  pollTask((t) => { $("#btnExport").disabled = false; if (t.result) showExport(t.result); });
  setTimeout(() => { if ($("#taskBar").classList.contains("hidden")) $("#btnExport").disabled = false; }, 4000);
}));
function showExport(d) {
  const wd = d.windev, fit = d.fit || {};
  $("#exportResult").innerHTML = `<p>${Object.entries(d.counts).map(([k, v]) => `<span class="b ${k}">${WIL_LABEL[k]} ${fmt(v)}</span>`).join(" ")}</p>
    ${d.corrections ? `<p class="muted small">${fmt(d.corrections)} codes à corriger dans la base d'origine : voir le fichier CORRECTIONS.</p>` : ""}
    ${d.counts.A_VERIFIER ? `<p class="muted small">${fmt(d.counts.A_VERIFIER)} lignes restent à vérifier : elles sont dans le fichier A_VERIFIER, pas dans les fichiers des wilayas.</p>` : ""}
    ${fit.source ? `<p class="muted small">Adresses (colonne ${esc(fit.source)}) : ${fmt(fit.changed)} ajustées pour tenir en ${fit.address_len} caractères${fit.truncated ? `, dont <b>${fmt(fit.truncated)} coupées</b> — à relire dans le RAPPORT, feuille « Adresses coupées »` : ""}. ${fit.edited ? `${fmt(fit.edited)} adresses corrigées à la main. ` : ""}${fit.edits_not_sent ? `<b class="b rev" style="white-space:normal">Indiquez la rubrique adresse : ${fmt(fit.edits_not_sent)} adresses corrigées ne partiraient pas vers l'application.</b> ` : ""}Villes en ${fit.ville_len} caractères${fit.villes_from_data ? ` (orthographe reprise du fichier pour ${fit.villes_from_data} communes)` : ""}.</p>` : ""}
    ${wd ? (wd.error ? `<p class="b rev" style="white-space:normal">${esc(wd.error)}</p>` :
      `<p class="muted small">WinDev : ${fmt(wd.applied)} corrections pour ${esc(wd.table)}.${esc(wd.code_field)} (clé ${esc(wd.key)}${wd.key_numeric ? ", numérique" : ""})${wd.skipped_keys ? ` · <b>${fmt(wd.skipped_keys)} exclues</b> : clé vide ou en double` : ""}.</p>`) : ""}
    <div class="files">${d.files.map((f) => `<a href="/api/download/${S.job.id}/${encodeURIComponent(f)}" download><span>${esc(f)}</span><span>Télécharger ↓</span></a>`).join("")}</div>`;
}
function fillWindev() {
  if (!S.job) return;
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem("wd_" + S.job.id) || "{}"); } catch {}
  const cols = S.job.columns || [];
  const opts = (sel) => cols.map((c) => `<option ${c === sel ? "selected" : ""}>${esc(c)}</option>`).join("");
  $("#wdKey").innerHTML = `<option value="">(choisir)</option>` + opts(saved.key || S.job.id_col);
  $("#wdCode").innerHTML = `<option value="">(choisir)</option>` + opts(saved.code_field || S.job.code_col);
  $("#wdTable").value = saved.table || "";
  $("#wdWil").value = saved.wilaya_field || "";
  const street = (S.job.addr_cols || []).find((c) => /adr|addr|adress|domic|resid|rue/i.test(c)) || (S.job.addr_cols || []).find((c) => !/ville|commune|localit|city/i.test(c)) || "";
  $("#wdAddr").value = saved.address_field ?? street;
  $("#wdAddrLen").value = saved.address_len || S.addrMax || 50;
  $("#wdVille").value = saved.ville_field ?? ((S.job.columns || []).find((c) => /^ville$|^localite$|^city$/i.test(c)) || "");
  $("#wdVilleLen").value = saved.ville_len || 15;
  $("#wdDropCommune").checked = !!saved.drop_commune;
  if (saved.enabled === false) $("#wdOn").checked = false;
  const r = $(`input[name=wdTarget][value="${saved.target || "old"}"]`);
  if (r) r.checked = true;
}
$("#wdOn").addEventListener("change", () => $("#wdBox").classList.toggle("hidden", !$("#wdOn").checked));

/* ---------------------------------------------------------------- referential */
function renderRef() {
  if (!S.ref) return;
  $("#wcAflou").value = S.ref.wilaya_codes?.AFLOU || "";
  $("#wcLaghouat").value = S.ref.wilaya_codes?.LAGHOUAT || "";
  $("#refTable").innerHTML = `<thead><tr><th>Code</th><th>Autres codes</th><th>Nom</th><th>الاسم</th><th>Wilaya</th><th>Nouveau code</th><th>Daïra</th><th>Ville (15 max)</th><th>Orthographes rencontrées (séparées par ; )</th><th>Lat</th><th>Lng</th></tr></thead><tbody>` +
    S.ref.communes.map((c, i) => `<tr data-i="${i}">
      <td><input data-f="code" value="${esc(c.code)}" style="width:62px"></td>
      <td><input data-f="alt_codes" value="${esc((c.alt_codes || []).join("; "))}" style="width:90px"></td>
      <td><input data-f="name_fr" value="${esc(c.name_fr)}"></td>
      <td><input data-f="name_ar" value="${esc(c.name_ar)}" dir="rtl"></td>
      <td><select data-f="wilaya"><option ${c.wilaya === "AFLOU" ? "selected" : ""}>AFLOU</option><option ${c.wilaya === "LAGHOUAT" ? "selected" : ""}>LAGHOUAT</option></select></td>
      <td><input data-f="new_code" value="${esc(c.new_code || "")}" style="width:70px"></td>
      <td><input data-f="daira" value="${esc(c.daira || "")}" style="width:120px"></td>
      <td><input data-f="ville" value="${esc(c.ville || "")}" maxlength="15" style="width:130px"></td>
      <td style="min-width:340px"><textarea data-f="variants" dir="auto">${esc((c.variants || []).join("; "))}</textarea></td>
      <td><input data-f="lat" value="${c.lat ?? ""}" style="width:82px"></td>
      <td><input data-f="lng" value="${c.lng ?? ""}" style="width:82px"></td></tr>`).join("") + "</tbody>";
}
$("#btnSaveRef").addEventListener("click", safe(async () => {
  const communes = $$("#refTable tbody tr").map((tr) => {
    const c = { ...S.ref.communes[+tr.dataset.i] };
    $$("[data-f]", tr).forEach((el) => {
      const f = el.dataset.f, v = el.value.trim();
      if (f === "variants" || f === "alt_codes") c[f] = v.split(/[;\n]/).map((x) => x.trim()).filter(Boolean);
      else if (f === "lat" || f === "lng") c[f] = v === "" ? null : parseFloat(v.replace(",", "."));
      else c[f] = v;
    });
    return c;
  });
  await api("/api/reference", { method: "PUT", json: { communes, wilaya_codes: { AFLOU: $("#wcAflou").value.trim(), LAGHOUAT: $("#wcLaghouat").value.trim() } } });
  await loadRef(); renderRef();
  toast("Référentiel enregistré. Relancez l'analyse pour l'appliquer.");
}));
$("#btnResetRef").addEventListener("click", safe(async () => {
  if (!confirm("Revenir au référentiel d'origine ? Vos orthographes et codes ajoutés seront perdus.")) return;
  await api("/api/reference/reset", { method: "POST" }); await loadRef(); renderRef(); toast("Référentiel réinitialisé");
}));
$("#btnCentroids").addEventListener("click", safe(async () => {
  toast("Localisation des communes…");
  const d = await api("/api/reference/centroids", { method: "POST" });
  await loadRef(); renderRef(); toast(`${d.updated} communes localisées`);
}));

/* ---------------------------------------------------------------- settings */
const loadSettings = safe(async () => {
  const s = await api("/api/settings");
  $("#sDsKey").value = s.deepseek_api_key; $("#sDsModel").value = s.deepseek_model; $("#sDsUrl").value = s.deepseek_base_url;
  $("#sDsBatch").value = s.ai_batch_size; $("#sDsAuto").value = s.ai_auto_accept;
  $("#sGKey").value = s.google_api_key;
  $("#sAddrMax").value = s.addr_max || 50; $("#sVilleMax").value = s.ville_max || 15; $("#sGKm").value = s.geo_max_km; $("#sGAuto").checked = !!s.geo_auto_accept;
  $("#sGProv").value = s.geo_provider || "nominatim";
});
async function saveSettings() {
  await api("/api/settings", { method: "PUT", json: {
    deepseek_api_key: $("#sDsKey").value, deepseek_model: $("#sDsModel").value.trim(), deepseek_base_url: $("#sDsUrl").value.trim(),
    ai_batch_size: +$("#sDsBatch").value, ai_auto_accept: +$("#sDsAuto").value,
    google_api_key: $("#sGKey").value, addr_max: +$("#sAddrMax").value || 50, ville_max: +$("#sVilleMax").value || 15, geo_max_km: +$("#sGKm").value, geo_auto_accept: $("#sGAuto").checked,
    geo_provider: $("#sGProv").value } });
}
$("#btnSaveSettings").addEventListener("click", safe(async () => { await saveSettings(); await loadSettings(); $("#setSaved").textContent = "Enregistré ✓"; toast("Paramètres enregistrés"); }));
const testConn = (which, out) => safe(async () => {
  await saveSettings(); $(out).textContent = "Test…";
  const r = await api("/api/settings/test", { method: "POST", json: { which } });
  $(out).textContent = r.ok ? "Connexion OK ✓" : "Échec : " + (typeof r.detail === "string" ? r.detail : JSON.stringify(r.detail));
  loadSettings();
});
$("#btnTestDs").addEventListener("click", testConn("deepseek", "#dsTest"));
$("#btnTestG").addEventListener("click", testConn("google", "#gTest"));

/* ---------------------------------------------------------------- boot */
(async function boot() {
  try {
    const me = await fetch("/api/me");
    if (me.status === 401) { location.href = "/login.html"; return; }
    if (me.status === 403) { location.href = "/verifier.html"; return; }
    const meD = await me.json();
    S.me = meD.user; S.server = meD.server;
    if (S.server) {
      if (S.me.role !== "admin") { location.href = "/verifier.html"; return; }
      $("#tabEquipe").classList.remove("hidden");
      $("#tabStats").classList.remove("hidden");
      $("#whoami").classList.remove("hidden");
      $("#whoami").innerHTML = `${esc(S.me.display || S.me.username)} · <a href="#" id="logoutA">Déconnexion</a>`;
      $("#logoutA").addEventListener("click", async (e) => { e.preventDefault(); await fetch("/api/logout", { method: "POST" }); location.href = "/login.html"; });
    }
    await loadRef();
    await loadJobs();
    let id = null;
    try { id = localStorage.getItem("job"); } catch {}
    if (id) { try { await openJob(+id, false); } catch { localStorage.removeItem("job"); } }
    const h = location.hash.replace("#", "");
    if (h && $("#tab-" + h)) showTab(h);
  } catch (e) { toast(e.message, true); }
})();

/* ---------------------------------------------------------------- team (server mode) */
const communeChecks = (sel, chosen = []) => S.ref.communes.map((c) =>
  `<label><input type="checkbox" value="${c.code}" ${chosen.includes(c.code) ? "checked" : ""}> ${c.code} ${esc(c.name_fr)}</label>`).join("");

const loadTeam = safe(async () => {
  $("#nuCommunes").innerHTML = communeChecks();
  const users = await api("/api/users");
  $("#usersTable").innerHTML = `<thead><tr><th>Identifiant</th><th>Nom</th><th>Rôle</th><th>Communes</th><th>Actif</th><th>Dernière connexion</th><th></th></tr></thead><tbody>` +
    users.map((u) => `<tr data-u="${u.id}">
      <td class="mono">${esc(u.username)}</td>
      <td><input data-f="display" value="${esc(u.display || "")}"></td>
      <td><select data-f="role"><option value="verif" ${u.role === "verif" ? "selected" : ""}>Vérificateur</option><option value="admin" ${u.role === "admin" ? "selected" : ""}>Administrateur</option></select></td>
      <td><input data-f="communes" value="${esc((u.communes || []).join(", "))}" placeholder="toutes" title="Codes séparés par des virgules, ex. 0319, 0316"></td>
      <td><input type="checkbox" data-f="active" ${u.active ? "checked" : ""}></td>
      <td class="small muted">${esc(u.last_login || "jamais")}</td>
      <td style="white-space:nowrap"><input data-f="password" type="password" placeholder="nouveau mot de passe" style="width:150px" autocomplete="new-password"> <button data-save="${u.id}">Enregistrer</button></td></tr>`).join("") + "</tbody>";
  $$("[data-save]").forEach((b) => b.addEventListener("click", safe(async () => {
    const tr = b.closest("tr"), get = (f) => $(`[data-f="${f}"]`, tr);
    await api(`/api/users/${b.dataset.save}`, { method: "PUT", json: {
      username: $("td.mono", tr).textContent, display: get("display").value, role: get("role").value,
      communes: get("communes").value.split(/[,; ]+/).map((x) => x.trim()).filter(Boolean),
      active: get("active").checked, password: get("password").value || undefined } });
    toast("Compte enregistré"); loadTeam();
  })));
  if (S.job) {
    $("#openJob").checked = !!S.job.verify_open;
    loadProgress();
  } else {
    $("#progTable").innerHTML = `<tbody><tr><td class="muted">Ouvrez d'abord un fichier (onglet 1).</td></tr></tbody>`;
  }
});
const loadProgress = safe(async () => {
  if (!S.job) return;
  const p = await api(`/api/jobs/${S.job.id}/progress`);
  $("#progLeft").textContent = `${fmt(p.remaining)} dossiers restent à vérifier`;
  $("#progTable").innerHTML = p.per_user.length ? `<thead><tr><th>Utilisateur</th><th>Dossiers décidés</th><th>Dernière activité</th></tr></thead><tbody>` +
    p.per_user.map((u) => `<tr><td>${esc(u.user)}</td><td>${fmt(u.n)}</td><td class="small muted">${esc(u.last)}</td></tr>`).join("") + "</tbody>"
    : `<tbody><tr><td class="muted">Aucune décision encore.</td></tr></tbody>`;
});
$("#btnProg").addEventListener("click", loadProgress);
$("#openJob").addEventListener("change", safe(async (e) => {
  if (!S.job) return;
  await api(`/api/jobs/${S.job.id}/open`, { method: "POST", json: { open: e.target.checked } });
  S.job.verify_open = e.target.checked ? 1 : 0;
  toast(e.target.checked ? "Fichier ouvert aux vérificateurs" : "Fichier fermé aux vérificateurs");
}));
$("#btnAddUser").addEventListener("click", safe(async () => {
  await api("/api/users", { method: "POST", json: {
    username: $("#nuUser").value, display: $("#nuName").value, password: $("#nuPass").value, role: $("#nuRole").value,
    communes: $$("#nuCommunes input:checked").map((i) => i.value) } });
  ["#nuUser", "#nuName", "#nuPass"].forEach((s) => ($(s).value = ""));
  toast("Compte créé"); loadTeam();
}));

/* ---------------------------------------------------------------- statistics */
const pctCell = (v, n, good = 98, warn = 95) => {
  if (v === null || v === undefined) return '<span class="muted">—</span>';
  const cls = v >= good ? "AFLOU" : v < warn ? "rev" : "st";
  return `<span class="b ${cls}">${v} %</span>${n !== undefined ? ` <span class="muted small">(${n})</span>` : ""}`;
};
const loadStats = safe(async () => {
  const jobs = await api("/api/jobs");
  const sel = $("#stJob");
  const cur = sel.value || (S.job ? String(S.job.id) : "0");
  sel.innerHTML = `<option value="0">Tous les fichiers</option>` + jobs.map((j) => `<option value="${j.id}">${esc(j.filename)}</option>`).join("");
  sel.value = jobs.some((j) => String(j.id) === cur) ? cur : "0";
  const jid = +sel.value;
  const d = await api(`/api/stats/users?job_id=${jid}`);
  const t = d.team;
  $("#stQc").disabled = !jid;
  if (jid && t.qc_rate !== null) $("#stQc").value = String([0, 0.05, 0.1, 0.2, 0.3].reduce((a, b) => Math.abs(b - t.qc_rate) < Math.abs(a - t.qc_rate) ? b : a));
  $("#stKpis").innerHTML = `
    <div class="kpi"><div class="n">${fmt(t.decisions)}</div><div class="l">décisions de l'équipe · ${t.users_active} personne${t.users_active > 1 ? "s" : ""}</div></div>
    <div class="kpi"><div class="n">${fmt(t.checks)}</div><div class="l">contrôles en aveugle · ${fmt(t.pending_checks)} en attente</div></div>
    <div class="kpi AFLOU"><div class="n">${t.qc_pct ?? "—"}${t.qc_pct !== null ? " %" : ""}</div><div class="l">accord entre collègues au contrôle</div></div>
    <div class="kpi A_VERIFIER"><div class="n">${fmt(t.open_disagreements)}</div><div class="l">désaccords à arbitrer${t.open_disagreements ? ' · <a href="#" id="goDis">les traiter</a>' : ""}</div></div>`;
  const g = $("#goDis");
  if (g) g.addEventListener("click", (e) => { e.preventDefault(); showTab("verif"); $$("#viewSeg button").forEach((b) => b.classList.toggle("on", b.dataset.v === "desaccord")); S.view = "desaccord"; S.page = 1; loadRows(); });
  const us = d.users;
  $("#stTable").innerHTML = us.length ? `<thead><tr>
      <th>Vérificateur</th><th title="Décisions jugées justes sur les décisions contrôlées">Qualité</th><th>Décisions</th><th>Contrôles faits</th>
      <th>Temps médian</th><th>&lt; 3 s</th><th>Passés</th><th>Annulés</th><th>Corrigé par admin</th><th>Arbitrages</th>
      <th>Adresses corrigées</th><th>Accord adresse</th><th>Accord IA</th><th>Accord indice</th><th>Alertes</th></tr></thead><tbody>` +
    us.map((x) => `<tr${x.role === "admin" ? ' class="muted"' : ""}>
      <td><b>${esc(x.display)}</b><div class="who">${esc(x.user)}${x.role === "admin" && x.user !== "admin" ? " · admin" : ""}${x.last ? " · " + esc(x.last.slice(0, 16)) : ""}</div></td>
      <td>${x.quality !== null ? pctCell(x.quality, x.q_n) : `<span class="muted small">${x.q_n ? `${x.q_n} contrôle${x.q_n > 1 ? "s" : ""}, pas assez` : "pas encore contrôlé"}</span>`}${x.q_wait ? `<div class="who">${x.q_wait} en arbitrage</div>` : ""}</td>
      <td>${fmt(x.decisions)}${x.grouped ? ` <span class="muted small">+${fmt(x.grouped)} groupées</span>` : ""}</td>
      <td>${fmt(x.checks_done)}</td>
      <td>${x.median_secs !== null ? x.median_secs + " s" : "—"}</td>
      <td>${x.fast_pct === null ? "—" : `<span class="b ${x.fast_pct > 30 ? "rev" : x.fast_pct > 10 ? "st" : "AFLOU"}">${x.fast_pct} %</span>`}</td>
      <td>${x.skip_pct ?? "—"}${x.skip_pct !== null ? " %" : ""}</td>
      <td>${x.undo_pct ?? "—"}${x.undo_pct !== null ? " %" : ""}</td>
      <td>${x.overturned ? `${x.overturned} <span class="muted small">(${x.overturn_pct} %)</span>` : "0"}</td>
      <td>${x.arb_won || x.arb_lost ? `${x.arb_won} / ${x.arb_lost}` : "—"}</td>
      <td>${fmt(x.addr_edits || 0)}</td>
      <td>${x.coherence.addr.pct ?? "—"}${x.coherence.addr.pct !== null ? ` % <span class="muted small">(${x.coherence.addr.n})</span>` : ""}</td>
      <td>${x.coherence.ai.pct ?? "—"}${x.coherence.ai.pct !== null ? ` % <span class="muted small">(${x.coherence.ai.n})</span>` : ""}</td>
      <td>${x.coherence.hint.pct ?? "—"}${x.coherence.hint.pct !== null ? ` % <span class="muted small">(${x.coherence.hint.n})</span>` : ""}</td>
      <td>${x.flags.length ? x.flags.map((f) => `<div class="b rev" style="white-space:normal;margin:1px 0">${esc(f)}</div>`).join("") : '<span class="muted">—</span>'}</td>
    </tr>`).join("") + "</tbody>"
    : `<tbody><tr><td class="muted">Aucune décision pour l'instant.</td></tr></tbody>`;
  // activity per day: one row per person, one bar per day
  const days = [...new Set(us.flatMap((x) => x.days.map((d) => d.day)))].sort().slice(-14);
  const max = Math.max(1, ...us.flatMap((x) => x.days.map((d) => d.n)));
  $("#stDays").innerHTML = days.length ? `<table class="tbl compact" style="width:auto"><thead><tr><th style="min-width:140px"></th>${days.map((d) => `<th style="text-align:center">${d.slice(8, 10)}/${d.slice(5, 7)}</th>`).join("")}</tr></thead><tbody>` +
    us.filter((x) => x.days.length).map((x) => `<tr><td>${esc(x.display)}</td>${days.map((day) => {
      const n = (x.days.find((d) => d.day === day) || {}).n || 0;
      return `<td style="text-align:center;vertical-align:bottom"><div title="${n}" style="margin:0 auto;width:18px;height:${Math.max(n ? 3 : 0, Math.round(36 * n / max))}px;background:var(--accent);border-radius:3px"></div><div class="small muted">${n || ""}</div></td>`;
    }).join("")}</tr>`).join("") + "</tbody></table>"
    : '<p class="muted">Pas encore d\'activité.</p>';
});
$("#stJob").addEventListener("change", loadStats);
$("#stRefresh").addEventListener("click", loadStats);
$("#stQc").addEventListener("change", safe(async () => {
  const jid = +$("#stJob").value;
  if (!jid) return;
  const r = await api(`/api/jobs/${jid}/qc`, { method: "POST", json: { rate: +$("#stQc").value } });
  toast(r.rate ? `Contrôle en aveugle : ${Math.round(r.rate * 100)} % des décisions` : "Contrôle en aveugle désactivé");
}));

$("#kwClear").addEventListener("click", safe(async () => {
  if (!confirm("Supprimer tous les mots-clés appris automatiquement ? Les mots-clés saisis à la main sont gardés. Relancez ensuite l'analyse.")) return;
  const r = await api("/api/keywords?learned_only=true", { method: "DELETE" });
  toast(`${r.deleted} mots-clés appris supprimés — relancez l'analyse`);
  loadKeywords();
}));

/* ---------------------------------------------------------------- Système */
const bytes = (n) => n === null || n === undefined ? "—" : n >= 1073741824 ? (n / 1073741824).toFixed(1) + " Go" : n >= 1048576 ? (n / 1048576).toFixed(1) + " Mo" : Math.round(n / 1024) + " Ko";
const dur = (s) => s >= 86400 ? `${Math.floor(s / 86400)} j ${Math.floor(s % 86400 / 3600)} h` : s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.floor(s % 3600 / 60)} min` : s >= 60 ? `${Math.floor(s / 60)} min` : `${s} s`;
const msCell = (v, warn = 500, bad = 1500) => v === null || v === undefined ? '<span class="muted">—</span>' : `<span class="b ${v >= bad ? "rev" : v >= warn ? "st" : "AFLOU"}">${fmt(v)} ms</span>`;
const kv = (rows) => `<table class="tbl compact">${rows.map(([k, v]) => `<tr><td class="muted">${k}</td><td>${v}</td></tr>`).join("")}</table>`;

const loadSystem = safe(async (full = true) => {
  const d = await api("/api/system");
  const p = d.process, st = d.storage, rq = d.requests;
  const v = p.version;
  $("#syVersion").textContent = `version ${v.commit ? "git " + v.commit + " · " : ""}code ${v.fingerprint}${v.date ? " du " + v.date.replace("T", " ") : ""} · ${p.mode}`;
  $("#syWarn").innerHTML = d.warnings.length ? d.warnings.map((w) => `<div class="sy-alert ${w.level}">${esc(w.text)}</div>`).join("")
    : '<div class="sy-alert ok">Rien à signaler.</div>';
  $("#syKpis").innerHTML = `
    <div class="kpi"><div class="n">${dur(p.uptime_s)}</div><div class="l">en marche depuis ${esc(p.started.replace("T", " "))}</div></div>
    <div class="kpi ${rq.api_p95 > 1500 ? "A_VERIFIER" : "AFLOU"}"><div class="n">${rq.api_p50 ?? "—"}<small> ms</small></div><div class="l">temps serveur médian · 95 % sous ${rq.api_p95 ?? "—"} ms · ${fmt(rq.api_count)} appels/h</div></div>
    <div class="kpi ${d.errors_24h ? "A_VERIFIER" : ""}"><div class="n">${fmt(d.errors_24h)}</div><div class="l">erreurs sur 24 h · ${fmt(rq.denied)} accès refusés/h</div></div>
    <div class="kpi"><div class="n">${d.people.length}</div><div class="l">postes actifs · ${fmt(d.sessions)} sessions ouvertes · ${rq.active.length} requête(s) en cours</div></div>
    <div class="kpi"><div class="n">${bytes(p.rss)}</div><div class="l">mémoire · ${p.threads} fils · ${p.cpus} processeurs${p.load ? " · charge " + p.load[0] : ""}</div></div>`;
  $("#syPeople").innerHTML = d.people.length ? `<thead><tr><th>Personne</th><th>Écran</th><th>Poste (IP)</th><th>Dernière action</th><th>Requêtes</th><th>Temps total médian</th><th>dont réseau</th><th>95 % des requêtes</th></tr></thead><tbody>` +
    d.people.map((x) => `<tr><td><b>${esc(x.display)}</b> <span class="who">${esc(x.user)}${x.role === "admin" ? " · admin" : ""}</span></td><td>${esc(x.where || "—")}</td><td class="mono">${esc(x.ip)}</td>
      <td>il y a ${dur(x.ago)}</td><td>${fmt(x.requests)}</td><td>${x.rum_n ? msCell(x.total_p50, 400, 1200) : '<span class="muted small">mesure dans 1 min</span>'}</td>
      <td>${x.rum_n ? msCell(x.net_p50, 150, 400) : "—"}</td><td>${x.rum_n ? msCell(x.total_p95, 800, 2500) : "—"}</td></tr>`).join("") + "</tbody>"
    : '<tbody><tr><td class="muted">Personne dans les 15 dernières minutes.</td></tr></tbody>';
  // requests per minute
  const mx = Math.max(1, ...rq.per_min);
  $("#sySpark").innerHTML = `<div style="display:flex;align-items:flex-end;gap:2px;height:44px;margin:4px 0 2px">${rq.per_min.map((n, i) =>
    `<div title="il y a ${59 - i} min : ${n} requêtes${rq.err_min[i] ? ", " + rq.err_min[i] + " erreurs" : ""}" style="flex:1;height:${Math.max(n ? 2 : 0, Math.round(44 * n / mx))}px;background:${rq.err_min[i] ? "var(--rev)" : "var(--accent)"};border-radius:2px"></div>`).join("")}</div>
    <div class="muted small" style="display:flex;justify-content:space-between"><span>il y a 1 h</span><span>requêtes par minute</span><span>maintenant</span></div>`;
  $("#syRoutes").innerHTML = `<thead><tr><th>Appel</th><th>Nombre</th><th>Médiane</th><th>95 %</th><th>Max</th><th>Temps cumulé</th><th>Erreurs</th><th>Refusés</th></tr></thead><tbody>` +
    rq.routes.map((r) => `<tr><td class="mono small">${esc(r.method)} ${esc(r.route)}</td><td>${fmt(r.n)}</td><td>${msCell(r.p50)}</td><td>${msCell(r.p95, 800, 2000)}</td><td>${fmt(r.max)} ms</td><td>${r.total_s} s</td>
      <td>${r.err ? `<span class="b rev">${r.err}</span>` : "0"}</td><td>${r.denied || 0}</td></tr>`).join("") + "</tbody>";
  $("#sySlow").innerHTML = (rq.active.length ? `<p class="small"><b>En cours :</b> ${rq.active.map((a) => `${esc(a.method)} ${esc(a.route)} (${esc(a.user || "?")}, ${a.secs} s)`).join(" · ")}</p>` : "") +
    (rq.slow.length ? `<details class="help"><summary>Requêtes de plus d'une seconde (${rq.slow.length})</summary><table class="tbl compact">${rq.slow.map((x) =>
      `<tr><td class="mono small">${esc(x.at.replace("T", " "))}</td><td class="mono small">${esc(x.method)} ${esc(x.route)}</td><td>${fmt(x.ms)} ms</td><td>${esc(x.user)}</td><td>${x.status}</td></tr>`).join("")}</table></details>` : "");
  $("#syTasks").innerHTML = d.tasks.length ? `<thead><tr><th>Début</th><th>Tâche</th><th>Fichier</th><th>Durée</th><th>Lignes</th><th>État</th></tr></thead><tbody>` +
    d.tasks.map((t) => `<tr><td class="small">${esc((t.started || "").replace("T", " ").slice(5, 16))}</td><td>${esc(t.kind)}</td><td class="small">${esc(t.filename || t.job_id)}</td>
      <td>${t.secs !== null && t.secs !== undefined ? dur(Math.round(t.secs)) : "—"}${t.rate ? ` <span class="muted small">${fmt(t.rate)} lignes/s</span>` : ""}</td><td>${t.total ? fmt(t.done) + " / " + fmt(t.total) : "—"}</td>
      <td>${t.state === "done" ? '<span class="b AFLOU">terminée</span>' : t.state === "running" ? '<span class="b st">en cours</span>' : `<span class="b rev" title="${esc(t.message)}">erreur</span>`}</td></tr>`).join("") + "</tbody>"
    : '<tbody><tr><td class="muted">Aucune tâche depuis la mise à jour.</td></tr></tbody>';
  $("#syExt").innerHTML = d.external.length ? `<table class="tbl compact"><thead><tr><th>Service</th><th>Appels</th><th>Échecs</th><th>Médiane</th><th>Dernier appel</th></tr></thead><tbody>` +
    d.external.map((e) => `<tr><td>${esc(e.service)}</td><td>${fmt(e.calls)}</td><td>${e.errors ? `<span class="b rev">${e.errors}</span>` : 0}</td><td>${msCell(e.p50, 3000, 15000)}</td><td class="small">${esc((e.last || "").replace("T", " ").slice(5, 16))}</td></tr>` +
      (e.last_error ? `<tr><td colspan="5" class="small muted">Dernier échec ${esc((e.last_error_at || "").replace("T", " ").slice(5, 16))} : ${esc(e.last_error)}</td></tr>` : "")).join("") + "</tbody></table>"
    : '<p class="muted small">Aucun appel à DeepSeek, Google ou OpenStreetMap depuis le démarrage. Seuls le texte de l\'adresse et le code saisi leur sont envoyés.</p>';
  $("#syErrors").innerHTML = d.errors.length ? `<thead><tr><th>Quand</th><th>Où</th><th>Qui</th><th>Erreur</th></tr></thead><tbody>` +
    d.errors.map((e) => `<tr data-err="${e.id}" style="cursor:pointer"><td class="small mono">${esc(e.at.replace("T", " ").slice(5))}</td><td class="small">${esc(e.kind)} · ${esc(e.place)}</td><td>${esc(e.user || "—")}</td><td class="small">${esc(e.message)}</td></tr>`).join("") + "</tbody>"
    : '<tbody><tr><td class="muted">Aucune erreur enregistrée.</td></tr></tbody>';
  $$("[data-err]").forEach((tr) => tr.addEventListener("click", safe(async () => {
    const e = await api(`/api/system/errors/${tr.dataset.err}`);
    $("#syTrace").textContent = `${e.at}  ${e.kind} · ${e.place}  ${e.user || ""}\n\n${e.trace}`;
    $("#syTrace").classList.remove("hidden");
  })));
  $("#syProc").innerHTML = kv([
    ["Mode", esc(p.mode) + (p.docker ? " · dans Docker" : "")], ["Version du code", `${v.commit ? "git <b>" + esc(v.commit) + "</b> · " : ""}empreinte <span class="mono">${esc(v.fingerprint)}</span>`],
    ["Python", esc(p.python)], ["Système", `<span class="small">${esc(p.platform)}</span>`], ["Processus", `n° ${p.pid} · ${p.threads} fils`],
  ]);
  const t = st.tables;
  $("#syStore").innerHTML = kv([
    ["Base", `${bytes(st.db_bytes)} + journal ${bytes(st.wal_bytes)} · ${st.free_pages_pct} % vide`],
    ["Écriture", `${esc(st.journal_mode)} · synchronous ${esc(st.synchronous)} · SQLite ${esc(st.sqlite)} · ${st.indexes} index`],
    ["Fichiers importés", bytes(st.uploads_bytes)], ["Exports", bytes(st.exports_bytes)],
    ["Disque libre", `${bytes(st.disk_free)} sur ${bytes(st.disk_total)}`],
    ["Contenu", `${fmt(t.jobs)} fichiers · ${fmt(t.rows)} lignes · ${fmt(t.keywords)} mots-clés · ${fmt(t.audit)} actions journalisées · ${fmt(t.geocache || 0)} adresses géolocalisées en cache`],
    ["Dossier des données", `<span class="mono small">${esc(st.data_dir)}</span>`],
  ]);
  if (full) await fillSysJobs();
});

async function fillSysJobs() {
  const jobs = (await api("/api/jobs")).filter((j) => j.analyzed);
  const sel = $("#syJob");
  const cur = sel.value || (S.job ? String(S.job.id) : "");
  sel.innerHTML = jobs.map((j) => `<option value="${j.id}">${esc(j.filename)}</option>`).join("");
  if (jobs.length) { sel.value = jobs.some((j) => String(j.id) === cur) ? cur : String(jobs[0].id); loadLogic(); }
}

const bar = (pct, cls = "AFLOU") => pct === null || pct === undefined ? '<span class="muted">—</span>'
  : `<div style="display:flex;align-items:center;gap:6px"><div style="width:90px;height:8px;background:var(--line);border-radius:4px;overflow:hidden"><div style="width:${pct}%;height:100%;background:var(--${cls === "rev" ? "rev" : cls === "st" ? "muted" : "aflou"})"></div></div><span>${pct} %</span></div>`;

const loadLogic = safe(async () => {
  const jid = +$("#syJob").value;
  if (!jid) return;
  const L = await api(`/api/system/logic?job_id=${jid}`);
  const j = L.job;
  const pc = (a, b) => (b ? Math.round(1000 * a / b) / 10 : 0);
  const st = L.self_test;
  $("#syLogic").innerHTML = `
    ${L.advice.map((a) => `<div class="sy-alert ${a.level}">${esc(a.text)}</div>`).join("") || '<div class="sy-alert ok">La logique fonctionne normalement sur ce fichier.</div>'}
    <div class="kpis" style="margin:10px 0">
      <div class="kpi AFLOU"><div class="n">${pc(j.auto, j.rows)} %</div><div class="l">décidés par le moteur seul (${fmt(j.auto)})</div></div>
      <div class="kpi A_VERIFIER"><div class="n">${pc(j.review, j.rows)} %</div><div class="l">encore à vérifier (${fmt(j.review)})</div></div>
      <div class="kpi"><div class="n">${fmt(j.human)}</div><div class="l">décisions humaines · contrôle en aveugle ${L.qc.n ? L.qc.agree_wilaya + " % d'accord sur " + L.qc.n : "pas encore"}</div></div>
      <div class="kpi ${st.failures.length ? "A_VERIFIER" : "AFLOU"}"><div class="n">${st.tested - st.failures.length}/${st.tested}</div><div class="l">noms de communes bien reconnus (autotest)</div></div>
    </div>
    <div class="grid2">
      <div>
        <h3>Chaque indice face aux décisions humaines</h3>
        <table class="tbl compact"><thead><tr><th>Indice</th><th>Lignes où il propose</th><th>Vérifiées</th><th>Confirmé</th></tr></thead><tbody>
        ${L.signals.map((x) => `<tr><td>${esc(x.label)}</td><td>${fmt(x.proposed)}</td><td>${fmt(x.checked)}</td><td>${x.checked >= 5 ? bar(x.agree, x.agree < 75 ? "rev" : x.agree < 90 ? "st" : "AFLOU") : `<span class="muted small">${x.checked ? "trop peu" : "—"}</span>`}</td></tr>`).join("")}
        </tbody></table>
        <p class="muted small">« Confirmé » : part des dossiers où la personne a choisi ce que l'indice proposait (la wilaya pour l'indice bureau de poste, la commune pour les autres). Ces dossiers sont les cas difficiles : un taux plus bas qu'ailleurs est normal, un taux très bas veut dire que l'indice trompe.</p>
        <h3>Décisions automatiques revues par une personne</h3>
        <p>${L.auto_checked.n ? `${fmt(L.auto_checked.n)} revues · ${fmt(L.auto_checked.wilaya_changed)} changées de wilaya · ${fmt(L.auto_checked.commune_changed)} changées de commune` : '<span class="muted">Aucune pour l\'instant (seul l\'administrateur peut rouvrir une décision automatique, dans Résultats).</span>'}</p>
        <h3>Confiance des décisions automatiques</h3>
        <p>${["100", "90-99", "70-89", "<70"].map((k) => `<span class="b ${k === "<70" ? "rev" : k === "70-89" ? "st" : "AFLOU"}">${k} : ${fmt(L.confidence[k] || 0)}</span>`).join(" ")}</p>
        <h3>Comment l'adresse a été lue</h3>
        <p>${L.methods.map((m) => `<span class="b st">${esc(m.method)} : ${fmt(m.n)}</span>`).join(" ")}</p>
        ${L.last_run ? `<p class="muted small">Dernière analyse : ${fmt(L.last_run.total / 2)} lignes en ${L.last_run.secs} s (${esc((L.last_run.ended || "").replace("T", " ").slice(0, 16))}).</p>` : ""}
      </div>
      <div>
        <h3>Par statut</h3>
        <table class="tbl compact"><thead><tr><th>Statut</th><th>Lignes</th><th>Auto</th><th>À vérifier</th><th>Humain</th><th>IA/Géo</th><th>Confiance moy.</th></tr></thead><tbody>
        ${L.status.map((x) => `<tr><td><span class="b st">${esc(STATUS_LABEL[x.status] || x.status)}</span></td><td>${fmt(x.n)}</td><td>${fmt(x.auto)}</td><td>${x.review ? `<b>${fmt(x.review)}</b>` : 0}</td><td>${fmt(x.human)}</td><td>${fmt(x.machine)}</td><td>${x.conf !== null ? Math.round(x.conf) : "—"}</td></tr>`).join("")}
        </tbody></table>
        <h3>Adresses qui bloquent le plus</h3>
        <p class="muted small">Les 10 premières couvrent ${fmt(L.groups_top10)} dossiers, les 50 premières ${fmt(L.groups_top50)} sur ${fmt(j.review)} à vérifier.</p>
        <table class="tbl compact">${L.groups.map((g) => `<tr><td class="addr">${esc(g.sample)}</td><td>${fmt(g.n)}</td></tr>`).join("") || '<tr><td class="muted">Plus rien à vérifier.</td></tr>'}</table>
      </div>
    </div>
    <h3>Mots-clés <span class="muted small">(${fmt(L.keywords_total)} enregistrés, s'appliquent à tous les fichiers)</span></h3>
    ${L.keywords.length ? `<div class="scroll short"><table class="tbl compact"><thead><tr><th>Mot-clé</th><th>→ commune</th><th>Lignes décidées par lui</th><th>Vérifiées</th><th>Contredit</th></tr></thead><tbody>${L.keywords.map((k) =>
      `<tr><td class="mono">${esc(k.kw)}</td><td>${esc(cname(k.code))}</td><td>${fmt(k.n)}</td><td>${fmt(k.checked)}</td><td>${k.overruled ? `<span class="b ${k.checked >= 3 && k.overruled / k.checked > 0.3 ? "rev" : "st"}">${k.overruled}</span>` : 0}</td></tr>`).join("")}</tbody></table></div>`
      : '<p class="muted small">Aucun mot-clé n\'a servi sur ce fichier.</p>'}
    ${st.failures.length ? `<h3>Autotest : noms mal reconnus</h3><table class="tbl compact"><thead><tr><th>Texte</th><th>Attendu</th><th>Obtenu</th><th>Cause</th></tr></thead><tbody>${st.failures.map((f) =>
      `<tr><td>${esc(f.text)}</td><td>${esc(cname(f.expected))}</td><td>${esc(cname(f.got))}</td><td class="small">${f.keyword ? "mot-clé « " + esc(f.keyword) + " »" : esc(f.method)}</td></tr>`).join("")}</tbody></table>` : ""}`;
});

async function netTest() {
  const out = $("#syNetRes");
  out.textContent = "Mesure en cours…";
  const rtt = [], srv = [];
  for (let i = 0; i < 15; i++) {
    const t0 = performance.now();
    const r = await fetch("/api/ping", { cache: "no-store" });
    await r.text();
    rtt.push(performance.now() - t0);
    const m = /dur=([\d.]+)/.exec(r.headers.get("Server-Timing") || "");
    srv.push(m ? +m[1] : 0);
  }
  const med = (a) => [...a].sort((x, y) => x - y)[Math.floor(a.length / 2)];
  const t0 = performance.now();
  const blob = await (await fetch("/api/system/blob?kb=2048", { cache: "no-store" })).arrayBuffer();
  const secs = (performance.now() - t0) / 1000;
  const mbps = (blob.byteLength * 8 / 1e6) / secs;
  const net = Math.max(0, med(rtt) - med(srv));
  const verdict = net > 100 ? "réseau lent entre ce poste et le serveur (latence élevée)"
    : mbps < 20 ? "débit faible : liaison à 10 Mbit/s, Wi-Fi faible ou câble/port défectueux"
    : "le réseau de ce poste est bon : une lenteur viendrait du serveur (voir Requêtes) ou du navigateur";
  out.innerHTML = `Aller-retour <b>${Math.round(med(rtt))} ms</b> (dont serveur ${med(srv).toFixed(1)} ms) · débit <b>${Math.round(mbps)} Mbit/s</b> — ${verdict}.`;
}
$("#syNet").addEventListener("click", safe(netTest));
$("#syRefresh").addEventListener("click", () => loadSystem());
$("#syJob").addEventListener("change", loadLogic);
$("#syErrClear").addEventListener("click", safe(async () => {
  if (!confirm("Vider la liste des erreurs ?")) return;
  await api("/api/system/errors", { method: "DELETE" }); $("#syTrace").classList.add("hidden"); loadSystem(false);
}));
$("#syProbe").addEventListener("click", safe(async () => {
  $("#syProbeRes").textContent = "Test du disque…";
  const r = await api("/api/system/probe", { method: "POST" });
  $("#syProbeRes").innerHTML = `Une écriture sûre : <b>${r.full.p50} ms</b> (mode utilisé par l'application : ${r.normal.p50} ms) · lecture ${fmt(r.read_mb_s)} Mo/s. <span class="b ${r.slow ? "rev" : "AFLOU"}" style="white-space:normal">${esc(r.verdict)}</span>`;
}));
$("#syOpt").addEventListener("click", safe(async () => {
  $("#syProbeRes").textContent = "Optimisation…";
  const r = await api("/api/system/optimize", { method: "POST", json: { vacuum: $("#syVacuum").checked } });
  $("#syProbeRes").textContent = `Base optimisée en ${r.secs} s.`;
  loadSystem(false);
}));
