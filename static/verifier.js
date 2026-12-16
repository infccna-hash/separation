/* Vérification simple : un dossier à la fois */
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const V = { job: null, queue: [], cur: null, communes: {}, choices: [], busy: false, total0: null };
const WIL = { AFLOU: "Aflou", LAGHOUAT: "Laghouat" };

/* how long each request takes in this browser, and the server's share: sent every minute so the
   administrator can tell a slow network from a slow server (no content, only two numbers per request) */
const RUM = [];
setInterval(() => {
  if (!RUM.length) return;
  const samples = RUM.splice(0, 200);
  fetch("/api/v/rum", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ samples }) }).catch(() => {});
}, 60000);

async function api(path, opts = {}) {
  const o = { ...opts };
  if (o.json !== undefined) { o.body = JSON.stringify(o.json); o.headers = { "Content-Type": "application/json" }; delete o.json; }
  const t0 = performance.now();
  const r = await fetch(path, o);
  const m = /dur=([\d.]+)/.exec(r.headers.get("Server-Timing") || "");
  if (m) RUM.push([Math.round(performance.now() - t0), Math.round(+m[1])]);
  if (r.status === 401) { location.href = "/login.html"; throw new Error("Connexion requise"); }
  let d = null;
  try { d = await r.json(); } catch {}
  if (!r.ok) { const e = new Error((d && d.detail) || `Erreur ${r.status}`); e.status = r.status; throw e; }
  return d;
}
function toast(msg, err = false) {
  const t = $("#toast"); t.textContent = msg; t.className = "show" + (err ? " err" : "");
  clearTimeout(t._h); t._h = setTimeout(() => (t.className = ""), err ? 5000 : 2200);
}
const cname = (c) => (V.communes[c] ? `${V.communes[c].name_fr}` : c);

async function boot() {
  const me = await api("/api/me");
  if (me.user.role === "admin" && me.server) { /* admins may use this screen too */ }
  $("#me").textContent = me.user.display || me.user.username;
  const ref = await api("/api/reference");
  ref.communes.forEach((c) => (V.communes[c.code] = c));
  $("#otherSel").innerHTML = `<option value="">Autre commune…</option>` + ["AFLOU", "LAGHOUAT"].map((w) =>
    `<optgroup label="Wilaya ${WIL[w]}">` + ref.communes.filter((c) => c.wilaya === w).map((c) =>
      `<option value="${c.code}">${esc(c.name_fr)} — ${esc(c.name_ar)}</option>`).join("") + "</optgroup>").join("");
  await loadJobs();
}

async function loadJobs() {
  const jobs = await api("/api/v/jobs");
  if (!jobs.length) {
    $("#job").innerHTML = `<option>Aucun fichier ouvert à la vérification</option>`;
    showDone(true); $("#progText").textContent = "";
    return;
  }
  $("#job").innerHTML = jobs.map((j) => `<option value="${j.id}">${esc(j.name)} (${j.remaining} à vérifier)</option>`).join("");
  V.mineCount = jobs[0].mine;
  $("#job").classList.toggle("hidden", jobs.length < 2);
  V.job = jobs[0].id;
  V.total0 = null;
  await refill();
  loadMine();
}
$("#job").addEventListener("change", async () => { V.job = +$("#job").value; V.queue = []; V.total0 = null; await refill(); loadMine(); });

async function refill() {
  const d = await api(`/api/v/jobs/${V.job}/next?n=5`);
  V.queue = d.items;
  setProgress(d.remaining);
  next();
}
function setProgress(remaining) {
  if (V.total0 === null || remaining > V.total0) V.total0 = remaining;
  const done = V.total0 - remaining;
  $("#progText").innerHTML = `<b>${remaining.toLocaleString("fr-FR")}</b> dossier${remaining > 1 ? "s" : ""} à vérifier` +
    (V.mineCount !== undefined ? ` · vous en avez traité <b>${V.mineCount.toLocaleString("fr-FR")}</b>` : "");
  $("#progBar").style.width = V.total0 ? `${(100 * done) / V.total0}%` : "100%";
}
function showDone(on) { $("#done").classList.toggle("hidden", !on); $("#rec").classList.toggle("hidden", on); }

function next() {
  V.cur = V.queue.shift() || null;
  if (!V.cur) { showDone(true); return; }
  showDone(false);
  render(V.cur);
}

function render(r) {
  V.shownAt = Date.now();
  // the address that will go to the application, editable
  const ed = $("#addrEdit");
  ed.maxLength = r.addr_max || 50;
  ed.value = r.addr_suggest || "";
  V.addrInit = ed.value;
  V.addrDetected = null;
  addrChanged();
  $("#ident").textContent = r.ident || `ligne ${r.idx + 1}`;
  $("#code").textContent = r.code_raw || "vide";
  $("#status").textContent = { CONFLIT: "Code et adresse ne concordent pas", INCONNU: "Aucune commune reconnue", ADRESSE_SEULE: "Commune incertaine" }[r.status] || r.status;
  $("#address").textContent = r.address || "(adresse vide)";
  $("#gm").href = `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent((r.address || "") + ", Algérie")}`;
  // what the app knows
  const h = [];
  if (r.code_norm) h.push(`<div>Le code saisi correspond à <b>${esc(cname(r.code_norm))}</b> (${WIL[V.communes[r.code_norm]?.wilaya] || ""})</div>`);
  if (r.candidates && r.candidates.length) h.push(`<div>L'adresse mentionne : <b>${r.candidates.map(([c]) => esc(cname(c))).join(", ")}</b></div>`);
  if (r.ai_code) h.push(`<div>Suggestion IA : <b>${esc(cname(r.ai_code))}</b> (${r.ai_conf} %) — ${esc(r.ai_reason)}</div>`);
  if (r.geo_code) h.push(`<div>Google Maps : <b>${esc(cname(r.geo_code))}</b></div>`);
  if (r.hint_wilaya) h.push(`<div>Indice (${esc((r.hint || "").split("=")[0])}) : wilaya <b>${WIL[r.hint_wilaya] || r.hint_wilaya}</b>${r.hint_code ? `, commune <b>${esc(cname(r.hint_code))}</b>` : ""}</div>`);
  else if (r.hint) h.push(`<div>Indice : ${esc(r.hint)}</div>`);
  $("#hints").innerHTML = h.join("") || `<div>Aucune indication automatique : fiez-vous à votre connaissance des lieux.</div>`;
  renderChoices(r);
  // the wilaya pointed to by the hint comes first in the list
  const groups = [...$("#otherSel").querySelectorAll("optgroup")];
  if (r.hint_wilaya && groups.length === 2) {
    const first = groups.find((g) => g.label.includes(WIL[r.hint_wilaya]));
    if (first && first !== groups[0]) $("#otherSel").insertBefore(first, groups[0]);
  }
  $("#otherSel").value = "";
  const others = (r.same_count || 1) - 1;
  $("#sameBox").classList.toggle("hidden", others < 1 || r.qc);
  $("#sameN").textContent = others;
  $("#same").checked = true;
}

function renderChoices(r) {
  // proposed answers, most likely first; a commune named in the corrected address comes first
  const order = [];
  const add = (c, why) => { if (c && V.communes[c] && !order.find((o) => o.c === c)) order.push({ c, why }); else if (c) { const o = order.find((x) => x.c === c); if (o && !o.why.includes(why)) o.why += ", " + why; } };
  (r.candidates || []).forEach(([c]) => add(c, "adresse"));
  add(r.ai_code, "IA");
  add(r.geo_code, "Maps");
  add(r.hint_code, "bureau / indice");
  add(r.code_norm, "code saisi");
  if (V.addrDetected && V.communes[V.addrDetected] && !order.find((o) => o.c === V.addrDetected)) order.unshift({ c: V.addrDetected, why: "adresse corrigée" });
  else if (V.addrDetected) { const o = order.find((x) => x.c === V.addrDetected); if (o) { order.splice(order.indexOf(o), 1); o.why = "adresse corrigée, " + o.why; order.unshift(o); } }
  V.choices = order.slice(0, 5);
  $("#choices").innerHTML = V.choices.map((o, i) =>
    `<button class="choice" data-c="${o.c}"><span>${esc(cname(o.c))} <small>${esc(V.communes[o.c].name_ar)} · wilaya ${WIL[V.communes[o.c].wilaya]} · ${esc(o.why)}</small></span><span class="k">${i + 1}</span></button>`).join("")
    || `<div class="muted">Aucune proposition — choisissez la commune dans la liste ci-dessous.</div>`;
  document.querySelectorAll(".choice").forEach((b) => b.addEventListener("click", () => decide(b.dataset.c)));
}

async function decide(code) {
  if (!V.cur || V.busy) return;
  V.busy = true;
  try {
    const secs = Math.round((Date.now() - (V.shownAt || Date.now())) / 100) / 10;
    const addr = $("#addrEdit").value.trim();
    const edited = code !== "SKIP" && addr !== V.addrInit.trim();
    const d = await api(`/api/v/jobs/${V.job}/decide`, { method: "POST", json: { idx: V.cur.idx, code, secs, same_address: !V.cur.qc && $("#same").checked, address: edited ? addr : undefined } });
    if (code === "SKIP") toast("Dossier passé");
    else toast(`${d.updated} dossier${d.updated > 1 ? "s" : ""} → ${code === "AUTRE" ? "hors wilaya" : cname(code)}${edited ? " · adresse corrigée" : ""}`);
    if (d.updated > 1) V.queue = [];          // grouped decision: refresh the queue
  } catch (e) {
    toast(e.status === 409 ? "Déjà traité par un collègue, dossier suivant." : e.message, e.status !== 409);
  } finally {
    V.busy = false;
  }
  if (!V.queue.length) await refill(); else { next(); updateRemaining(); }
  loadMine();
}
async function updateRemaining() {
  try { const jobs = await api("/api/v/jobs"); const j = jobs.find((x) => x.id === V.job); if (j) { V.mineCount = j.mine; setProgress(j.remaining); } } catch {}
}

async function loadMine() {
  if (!V.job) return;
  const m = await api(`/api/v/jobs/${V.job}/mine`);
  V.mine = m;
  $("#mine").innerHTML = m.map((x) => `<li><span dir="auto">${esc(x.address)}</span><span><b>${x.wilaya === "AUTRE" ? "Hors wilaya" : esc(cname(x.code))}</b> <button class="ghost" data-undo="${x.idx}">Annuler</button></span></li>`).join("")
    || `<li class="muted">Aucune décision pour l'instant.</li>`;
  document.querySelectorAll("[data-undo]").forEach((b) => b.addEventListener("click", () => undo(+b.dataset.undo)));
}
async function undo(idx) {
  try {
    await api(`/api/v/jobs/${V.job}/undo`, { method: "POST", json: { idx } });
    toast("Décision annulée : le dossier revient dans la liste");
    V.queue = []; await refill(); loadMine();
  } catch (e) { toast(e.message, true); }
}

$("#otherBtn").addEventListener("click", () => { const c = $("#otherSel").value; if (!c) return toast("Choisissez une commune dans la liste", true); decide(c); });
$("#hors").addEventListener("click", () => { if (confirm("Confirmer : ce dossier relève d'une autre wilaya que Laghouat et Aflou ?")) decide("AUTRE"); });
$("#skip").addEventListener("click", () => decide("SKIP"));
$("#undoLast").addEventListener("click", () => { if (V.mine && V.mine.length) undo(V.mine[0].idx); else toast("Rien à annuler"); });
$("#logout").addEventListener("click", async (e) => { e.preventDefault(); await fetch("/api/logout", { method: "POST" }); location.href = "/login.html"; });
function addrChanged() {
  const ed = $("#addrEdit"), max = ed.maxLength > 0 ? ed.maxLength : 50, n = ed.value.length;
  $("#addrCount").textContent = `${n} / ${max}`;
  $("#addrCount").classList.toggle("full", n >= max);
  ed.classList.toggle("edited", ed.value.trim() !== (V.addrInit || "").trim());
}
let detectT;
$("#addrEdit").addEventListener("input", () => {
  addrChanged();
  clearTimeout(detectT);
  detectT = setTimeout(async () => {
    try {
      const d = await api(`/api/v/detect?text=${encodeURIComponent($("#addrEdit").value)}`);
      const was = V.addrDetected;
      V.addrDetected = d.code && d.score >= 85 ? d.code : null;
      if (V.cur && V.addrDetected !== was) renderChoices(V.cur);
    } catch {}
  }, 350);
});
$("#addrReset").addEventListener("click", () => { $("#addrEdit").value = V.addrInit; V.addrDetected = null; addrChanged(); if (V.cur) renderChoices(V.cur); });
$("#addrEdit").addEventListener("keydown", (e) => { if (e.key === "Escape") $("#addrEdit").blur(); });
document.addEventListener("keydown", (e) => {
  if (["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
  if (e.key === "e" || e.key === "E") { e.preventDefault(); $("#addrEdit").focus(); $("#addrEdit").select(); return; }
  if (/^[1-5]$/.test(e.key) && V.choices[+e.key - 1]) decide(V.choices[+e.key - 1].c);
  else if (e.key === "p" || e.key === "P") decide("SKIP");
  else if (e.key === "z" || e.key === "Z") $("#undoLast").click();
});
boot().catch((e) => toast(e.message, true));
