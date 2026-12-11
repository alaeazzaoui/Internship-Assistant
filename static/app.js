// Front-end of the internship assistant: plain JavaScript, no build step.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
let offers = [];
let hasKey = false;

async function api(url, options = {}) {
  let res;
  try {
    res = await fetch(url, options);
  } catch {
    throw new Error("Serveur injoignable. Vérifiez que web_app.py tourne.");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `Erreur ${res.status}`);
  return data;
}

const sec = (x) => `${Number(x).toFixed(1).replace(".", ",")} s`;
const mins = (m) => (m >= 60 ? `${Math.floor(m / 60)} h ${String(Math.round(m % 60)).padStart(2, "0")}` : `${Math.round(m)} min`);

function timingText(t) {
  if (!t) return "";
  const parts = [["CV", t.t_cv_s], ["recherche", t.t_search_s], ["filtrage", t.t_filter_s], ["scores", t.t_score_s]]
    .filter(([, v]) => v !== "" && v !== null).map(([k, v]) => `${k} ${sec(v)}`).join(" · ");
  return ` Traitement : ${sec(t.t_total_s)} (${parts}). À la main : environ ${mins(t.manual_min)}.`;
}

function setMode(mock) {
  const b = $("mode-badge");
  b.textContent = mock ? "Mode démo (sans IA)" : `IA : ${window.modelName}`;
  b.classList.toggle("demo", mock);
}

// ---------------------------------------------------------------- CV upload
const fileInput = $("cv-file"), drop = $("drop");
function showFile() {
  const f = fileInput.files[0];
  $("drop-text").textContent = f ? `📄 ${f.name}` : "Choisissez un fichier";
  drop.classList.toggle("has-file", !!f);
}
fileInput.addEventListener("change", showFile);
["dragenter", "dragover"].forEach((e) => drop.addEventListener(e, (ev) => { ev.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((e) => drop.addEventListener(e, (ev) => { ev.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (ev) => { if (ev.dataTransfer.files.length) { fileInput.files = ev.dataTransfer.files; showFile(); } });

$("cv-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const err = $("cv-error"); err.hidden = true;
  if (!fileInput.files[0]) { err.textContent = "Choisissez d'abord un CV."; err.hidden = false; return; }
  const fd = new FormData();
  fd.append("cv", fileInput.files[0]);
  fd.append("city", $("city").value);
  fd.append("top", $("top").value);
  fd.append("strict", $("strict").checked);
  fd.append("mock", $("mock").checked);
  fd.append("web", $("web").checked);
  fd.append("keywords", $("keywords").value);
  const btn = $("analyze-btn");
  btn.disabled = true;
  btn.textContent = $("web").checked
    ? "Analyse en cours… (lecture du CV, recherche sur Internet, puis classement)"
    : "Analyse en cours… (lecture du CV, puis classement des offres)";
  try {
    const d = await api("/api/analyze", { method: "POST", body: fd });
    setMode(d.mock);
    renderProfile(d.profile);
    offers = d.offers;
    $("offers-summary").textContent =
      `Source : ${d.source}. ${d.total} offres lues, ${d.offers.length} retenues et classées, ` +
      `${d.rejected} écartées (date dépassée, ville, doublon…).` + timingText(d.timing);
    renderOffers();
    resetChatView();
    enableChat(true);
  } catch (e) {
    err.textContent = e.message; err.hidden = false;
  } finally {
    btn.disabled = false; btn.textContent = "Analyser";
  }
});

function renderProfile(p) {
  const chips = (xs) => xs && xs.length ? `<div class="chips">${xs.map((x) => `<span class="chip">${esc(x)}</span>`).join("")}</div>` : "<span class='muted'>—</span>";
  const list = (xs) => xs && xs.length ? xs.map(esc).join("<br>") : "<span class='muted'>—</span>";
  $("profile").innerHTML = `<dl class="profile-grid">
    <dt>Nom</dt><dd>${esc(p.full_name) || "—"}</dd>
    <dt>Contact</dt><dd>${esc(p.email)} ${p.phone ? "· " + esc(p.phone) : ""}</dd>
    <dt>Ville</dt><dd>${esc(p.city) || "—"}</dd>
    <dt>Compétences</dt><dd>${chips(p.skills)}</dd>
    <dt>Langues</dt><dd>${chips(p.languages)}</dd>
    <dt>Formation</dt><dd>${list(p.education)}</dd>
    <dt>Expérience</dt><dd>${list(p.experience)}</dd>
    <dt>Projets</dt><dd>${list(p.projects)}</dd></dl>`;
  $("profile-card").hidden = false;
}

// ---------------------------------------------------------------- Offers
function scoreClass(s) { return s == null ? "low" : s >= 70 ? "" : s >= 40 ? "mid" : "low"; }

function offerHtml(o, rank) {
  const chips = (xs, cls) => (xs || []).map((x) => `<span class="chip ${cls}">${esc(x)}</span>`).join("");
  const state = o.decision === true ? "approved" : o.decision === false ? "rejected" : "";
  const status = o.decision === true ? `<span class="status ok">✔ Approuvée</span>`
    : o.decision === false ? `<span class="status no">✖ Rejetée</span>` : "";
  let pack = "";
  if (o.pack) {
    const p = o.pack;
    pack = `<div class="pack">
      ${p.flags.map((f) => `<div class="warn">⚠ ${esc(f)}. À corriger ou à vérifier avant d'approuver.</div>`).join("")}
      <label>Lettre de motivation (modifiable)${p.seconds ? ` <small class="muted">générée en ${sec(p.seconds)}, environ 30 min à la main</small>` : ""}</label>
      <textarea rows="9" data-field="cover_letter">${esc(p.cover_letter)}</textarea>
      <label>Motivation (formulaire)</label>
      <textarea rows="2" data-field="answer_motivation">${esc(p.answer_motivation)}</textarea>
      <label>Points forts (formulaire)</label>
      <textarea rows="2" data-field="answer_strengths">${esc(p.answer_strengths)}</textarea>
      <div class="offer-actions">
        <button class="ok" data-act="approve">Approuver</button>
        <button data-act="reject">Rejeter</button>
        <a class="button" href="${esc(o.apply_url)}" target="_blank" rel="noopener">Ouvrir l'offre ↗</a>
        ${status}
      </div></div>`;
  }
  return `<li class="offer ${state}" data-id="${esc(o.id)}">
    <div class="offer-head">
      <div class="score ${scoreClass(o.score)}">${o.score ?? "?"}<small>/100</small></div>
      <div>
        <div class="offer-title">${rank}. ${esc(o.title)}</div>
        <div class="offer-meta">${esc(o.company)} · ${esc(o.city)} · limite : ${esc(o.deadline) || "non précisée"} · offre ${esc(o.id)}</div>
      </div>
    </div>
    ${o.error ? `<div class="warn">Score indisponible : ${esc(o.error)}</div>` : ""}
    ${o.reason ? `<p>${esc(o.reason)}</p>` : ""}
    ${o.warning ? `<div class="warn">⚠ ${esc(o.warning)}</div>` : ""}
    <div class="chips">${chips(o.matching_skills, "ok")}${chips(o.missing_skills, "miss")}</div>
    <details><summary>Description</summary><p>${esc(o.description)}</p></details>
    ${o.pack ? pack : `<div class="offer-actions"><button class="primary" data-act="pack">Préparer la candidature</button>
      <a class="button" href="${esc(o.apply_url)}" target="_blank" rel="noopener">Ouvrir l'offre ↗</a></div>`}
  </li>`;
}

function renderOffers() {
  $("offers").innerHTML = offers.length ? offers.map((o, i) => offerHtml(o, i + 1)).join("")
    : `<p class="muted">Aucune offre ne correspond. Essayez sans filtre de ville ou sans l'option « compétences en commun ».</p>`;
  $("offers-card").hidden = false;
  const n = offers.filter((o) => o.decision === true).length;
  $("export-btn").textContent = `Télécharger les candidatures approuvées (${n})`;
}

function replaceOffer(o) {
  offers = offers.map((x) => (x.id === o.id ? o : x));
  renderOffers();
}

$("offers").addEventListener("click", async (ev) => {
  const btn = ev.target.closest("button[data-act]");
  if (!btn) return;
  const li = btn.closest(".offer"), id = li.dataset.id, act = btn.dataset.act;
  const label = btn.textContent;
  li.querySelectorAll("button").forEach((b) => (b.disabled = true));
  btn.textContent = act === "pack" ? "Rédaction en cours…" : "…";
  try {
    if (act === "pack") {
      replaceOffer(await api(`/api/offers/${encodeURIComponent(id)}/pack`, { method: "POST" }));
    } else {
      const body = { approved: act === "approve" };
      li.querySelectorAll("textarea[data-field]").forEach((t) => (body[t.dataset.field] = t.value));
      replaceOffer(await api(`/api/offers/${encodeURIComponent(id)}/decision`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      }));
    }
  } catch (e) {
    li.querySelectorAll("button").forEach((b) => (b.disabled = false));
    btn.textContent = label;
    alert(e.message);
  }
});

// ---------------------------------------------------------------- Chat
const messages = $("messages");

function addMsg(cls, text, flags) {
  const div = document.createElement("div");
  div.className = `msg ${cls}`;
  div.textContent = text;
  if (flags && flags.length) {
    const note = document.createElement("span");
    note.className = "note";
    note.textContent = `⚠ Cite des compétences absentes de votre CV : ${flags.join(", ")}. Ne les présentez pas comme les vôtres.`;
    div.appendChild(note);
  }
  messages.appendChild(div);
  messages.scrollTop = messages.scrollHeight;
  return div;
}

function enableChat(on) {
  $("chat-text").disabled = !on;
  $("chat-send").disabled = !on;
  $("suggestions").querySelectorAll("button").forEach((b) => (b.disabled = !on));
}

function resetChatView() {
  messages.innerHTML = "";
  addMsg("bot", "Votre CV est analysé. Que voulez-vous savoir sur ces offres ?");
}

async function send(text) {
  text = text.trim();
  if (!text) return;
  $("chat-text").value = "";
  addMsg("user", text);
  enableChat(false);
  const typing = addMsg("bot typing", "L'assistant écrit…");
  try {
    const d = await api("/api/chat", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: text }),
    });
    typing.remove();
    addMsg("bot", d.reply, d.flags);
  } catch (e) {
    typing.remove();
    addMsg("err", e.message);
  } finally {
    enableChat(true);
    $("chat-text").focus();
  }
}

$("chat-form").addEventListener("submit", (ev) => { ev.preventDefault(); send($("chat-text").value); });
$("chat-text").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); send($("chat-text").value); }
});
$("suggestions").addEventListener("click", (ev) => { if (ev.target.tagName === "BUTTON") send(ev.target.textContent); });
$("chat-reset").addEventListener("click", async () => {
  try { await api("/api/chat/reset", { method: "POST" }); resetChatView(); } catch (e) { addMsg("err", e.message); }
});

// ---------------------------------------------------------------- Restore the session after a page reload
(async () => {
  enableChat(false);
  try {
    const s = await api("/api/status");
    hasKey = s.has_key;
    window.modelName = s.model;
    if (!s.has_search) {
      $("web").disabled = true;
      $("web-label").title = "SERPAPI_KEY non défini : voir le README pour créer une clé gratuite";
    }
    if (!hasKey) { $("mock").checked = true; $("mock").disabled = true; $("mock").parentElement.title = "GEMINI_API_KEY non défini"; }
    setMode(s.profile ? s.mock : !hasKey);
    if (s.profile) {
      renderProfile(s.profile);
      offers = s.offers;
      $("offers-summary").textContent =
        `${s.source ? `Source : ${s.source}. ` : ""}${offers.length} offres classées, ${s.rejected} écartées.`;
      renderOffers();
      messages.innerHTML = "";
      addMsg("bot", "Session restaurée. Posez-moi vos questions.");
      s.history.forEach((m) => addMsg(m.role === "user" ? "user" : "bot", m.text));
      enableChat(true);
    }
  } catch (e) {
    $("mode-badge").textContent = "Serveur injoignable";
  }
})();

$("web").addEventListener("change", () => { $("keywords").disabled = !$("web").checked; });
