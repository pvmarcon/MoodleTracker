"use strict";
/* MoodleTracker UI — vanilla JS, sem build. Polling leve + hash routing. */

const STAGES = ["discovered", "extracted", "markdown", "chunked", "embedded", "drafted"];
const STAGE_LABEL = { discovered: "Descoberto", extracted: "Extraído", markdown: "Markdown", chunked: "Chunks", embedded: "Embeddings", drafted: "Rascunho" };
const STATUS = { queued: ["Na fila", "gray"], processing: ["Processando", "blue pulse"], completed: ["Concluído", "green"], failed: ["Falhou", "red"], duplicate: ["Duplicado", "yellow"] };
const REVIEW = { unreviewed: ["Não revisado", ""], approved: ["Aprovado", "green"], needs_changes: ["Ajustes", "yellow"] };
const POLL_MS = 5000;

const state = { courses: [], stats: null, health: null, lastEventId: 0, drawerItem: null, drawerSig: null, timer: null, academicTerm: null };
const $ = (sel, el = document) => el.querySelector(sel);

/* Ícones de traço fino (estilo Lucide/Linear), inline para não depender de rede. */
const ICONS = {
  home: '<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h14V9.5"/>',
  cap: '<path d="M22 9 12 4 2 9l10 5 10-5Z"/><path d="M6 11v5c0 1.7 2.7 3 6 3s6-1.3 6-3v-5"/>',
  file: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9Z"/><path d="M14 3v6h6"/><path d="M8 13h8M8 17h5"/>',
  activity: '<path d="M22 12h-4l-3 8-6-16-3 8H2"/>',
  play: '<path d="m7 4 13 8-13 8Z"/>',
  moon: '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  star: '<path d="m12 3 2.8 5.8 6.2.9-4.5 4.4 1 6.2L12 17.4 6.5 20.3l1-6.2L3 9.7l6.2-.9Z"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 10h18"/>',
  check: '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
  alert: '<circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16.5v.5"/>',
  plus: '<circle cx="12" cy="12" r="9"/><path d="M12 8v8M8 12h8"/>',
  refresh: '<path d="M20 11a8 8 0 0 0-14.9-3M4 13a8 8 0 0 0 14.9 3"/><path d="M5 3v5h5M19 21v-5h-5"/>',
  copy: '<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3"/>',
  eye: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
  layers: '<path d="m12 3 9 5-9 5-9-5Z"/><path d="m3 13 9 5 9-5"/>',
  ext: '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
  sparkle: '<path d="M12 3.5 13.9 9l5.6 1.9-5.6 1.9L12 18.5l-1.9-5.7-5.6-1.9L10.1 9Z"/><path d="M19 3v3M17.5 4.5h3"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1Z"/>',
  history: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5M12 7v5l3 2"/>',
  edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  "arrow-up": '<path d="M12 19V5M5 12l7-7 7 7"/>',
  stop: '<rect x="7" y="7" width="10" height="10" rx="1.5" fill="currentColor" stroke="none"/>',
  key: '<circle cx="7.5" cy="15.5" r="4.5"/><path d="m10.7 12.3 9.8-9.8M17 6l3 3M14.5 8.5l2 2"/>',
  bot: '<rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 4v4M9 13v1M15 13v1M2 14h2M20 14h2"/>',
  sliders: '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',
  palette: '<path d="M12 3a9 9 0 1 0 0 18c1 0 1.5-.8 1.5-1.6 0-.5-.2-.9-.5-1.2-.3-.3-.5-.7-.5-1.2 0-.9.7-1.5 1.6-1.5H16a5 5 0 0 0 5-5c0-4.1-4-7.5-9-7.5Z"/><circle cx="7.5" cy="11.5" r="1"/><circle cx="10.5" cy="7.5" r="1"/><circle cx="15.5" cy="7.5" r="1"/>',
  panel: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M9 4v16"/><path d="M5.5 8h1M5.5 11h1" />',
  server: '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01"/>',
};
const ic = (name) => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ""}</svg>`;
const hydrateIcons = (root = document) => root.querySelectorAll("[data-icon]").forEach((el) => { el.innerHTML = ic(el.dataset.icon); el.removeAttribute("data-icon"); });
const COURSE_COLORS = ["#6e7bf2", "#3fbf7f", "#e5b53f", "#ef5a5a", "#a77bf3", "#4f8ef7", "#f08a4b", "#2bb5b0", "#d16ba5", "#9aa0a6"];
const courseColor = (id) => COURSE_COLORS[Math.abs(Number(id) || 0) % COURSE_COLORS.length];
const shortCourse = (name) => String(name || "").replace(/\s+\d{2}C-\d{4}\/\d\s*$/, "").trim();
const pageHead = (title, sub, actions = "") =>
  `<div class="pagehead"><div><h1>${esc(title)}</h1>${sub ? `<div class="sub">${sub}</div>` : ""}</div>${actions ? `<div class="actions">${actions}</div>` : ""}</div>`;

// ------------------------------------------------------------------ utils
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtBytes = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 1048576).toFixed(1)} MB`);
function age(iso) {
  if (!iso) return "—";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return `${Math.floor(s)}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  return `${Math.floor(s / 86400)}d`;
}
const fmtDate = (iso) => (iso ? new Date(iso).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" }) : "—");
const badge = ([label, cls]) => `<span class="badge ${cls}">${esc(label)}</span>`;

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove("show"), 2600);
}

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail ? (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail)) : `HTTP ${res.status}`);
  return body;
}

/** Stepper compacto: concluídos verdes, estágio atual azul (processando), falha vermelha no próximo, futuros tracejados. */
function stepper(item, { label = true } = {}) {
  const idx = item.stage_index;
  const failIdx = item.status === "failed" ? Math.min(idx + 1, STAGES.length - 1) : -1;
  const cells = STAGES.map((s, i) => {
    let cls = "";
    if (s === "drafted") cls = "future";
    else if (i === failIdx) cls = "fail";
    else if (i < idx || (i === idx && item.status !== "processing")) cls = "done";
    else if (i === idx + 1 && item.status === "processing") cls = "current";
    return `<i class="${cls}" title="${STAGE_LABEL[s]}"></i>`;
  }).join("");
  const text = item.status === "failed" ? `falhou em ${STAGE_LABEL[STAGES[failIdx]]}` : STAGE_LABEL[item.stage];
  return `<span class="stepper">${cells}${label ? `<span class="lbl">${esc(text)}</span>` : ""}</span>`;
}

function stepsLarge(item) {
  const idx = item.stage_index;
  const failIdx = item.status === "failed" ? Math.min(idx + 1, STAGES.length - 1) : -1;
  return `<div class="steps-lg">${STAGES.map((s, i) => {
    const cls = s === "drafted" ? "future" : i === failIdx ? "fail" : i <= idx ? "done" : i === idx + 1 && item.status === "processing" ? "current" : "";
    return `<div class="${cls}">${STAGE_LABEL[s]}</div>`;
  }).join("")}</div>`;
}

/** Markdown mínimo e seguro: escapa tudo antes de aplicar a formatação. */
function renderMarkdown(src) {
  const lines = esc(src).split("\n");
  const out = [];
  let list = null, table = null, para = [], code = null;
  const inline = (t) => t
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>")
    .replace(/\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (_, a, b) => `<span class="wikilink">${b || a}</span>`)
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
    .replace(/&lt;small&gt;(.*?)&lt;\/small&gt;/g, "<small>$1</small>");
  const flush = () => {
    if (para.length) { out.push(`<p>${inline(para.join(" "))}</p>`); para = []; }
    if (list) { out.push(`<${list.tag}>${list.items.map((i) => `<li>${inline(i)}</li>`).join("")}</${list.tag}>`); list = null; }
    if (table) { out.push(`<table>${table.map((r, i) => `<tr>${r.map((c) => (i === 0 ? `<th>${inline(c)}</th>` : `<td>${inline(c)}</td>`)).join("")}</tr>`).join("")}</table>`); table = null; }
  };
  for (const raw of lines) {
    const line = raw.trimEnd();
    if (code !== null) {
      if (line.startsWith("```")) { out.push(`<pre><code>${code.join("\n")}</code></pre>`); code = null; } else code.push(raw);
      continue;
    }
    if (line.startsWith("```")) { flush(); code = []; continue; }
    let m;
    if ((m = line.match(/^(#{1,6})\s+(.*)$/))) { flush(); out.push(`<h${m[1].length}>${inline(m[2])}</h${m[1].length}>`); continue; }
    if (/^\|.*\|$/.test(line)) {
      if (list || para.length) flush();
      if (/^\|[\s-:|]+\|$/.test(line)) continue;
      (table ??= []).push(line.slice(1, -1).split(/(?<!\\)\|/).map((c) => c.trim()));
      continue;
    }
    if ((m = line.match(/^\s*(?:[-*]|(\d+)\.)\s+(.*)$/))) {
      if (para.length || table) flush();
      const tag = m[1] ? "ol" : "ul";
      if (!list || list.tag !== tag) { flush(); list = { tag, items: [] }; }
      list.items.push(m[2]);
      continue;
    }
    if ((m = line.match(/^&gt;\s?(.*)$/))) { flush(); out.push(`<blockquote>${inline(m[1])}</blockquote>`); continue; }
    if (/^---+$/.test(line)) { flush(); out.push("<hr />"); continue; }
    if (!line.trim()) { flush(); continue; }
    para.push(line.trim());
  }
  flush();
  return out.join("\n");
}

// ------------------------------------------------------------------ routing
function route() {
  const [path, query] = (location.hash.replace(/^#/, "") || "/dashboard").split("?");
  return { view: path.replace(/^\//, "") || "dashboard", params: new URLSearchParams(query || "") };
}
function go(view, params) {
  const q = params && params.toString();
  location.hash = `#/${view}${q ? `?${q}` : ""}`;
}

async function render() {
  const { view, params } = route();
  document.querySelectorAll(".nav a").forEach((a) => a.classList.toggle("active", a.dataset.view === view));
  // Entrar numa tela (não o polling) mostra skeleton se demorar e anima a chegada do conteúdo.
  const key = view === "settings" ? `settings:${params.get("tab") || ""}` : view;
  const entering = state.viewKey !== key;
  state.viewKey = key;
  const skel = entering ? setTimeout(() => { $("#view").innerHTML = skeleton(view); }, 90) : null;
  try {
    if (view === "items") await renderItems(params);
    else if (view === "runs") await renderRuns();
    else if (view === "academic") await renderAcademic();
    else if (view === "settings") await renderSettings(params);
    else await renderDashboard();
  } catch (e) {
    $("#view").innerHTML = `<div class="panel"><div class="empty">Erro ao carregar: ${esc(e.message)}</div></div>`;
  } finally {
    clearTimeout(skel);
  }
  if (entering) animateEnter($("#view"));
}

// ------------------------------------------------------------------ movimento (skeletons, entrada, contadores)
const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const sk = (w, h = 12, extra = "") => `<span class="sk" style="width:${w};height:${h}px;${extra}"></span>`;
const skRows = (n, cols = 3) => Array.from({ length: n }, (_, i) => `<div class="sk-row">${sk("18px", 18, "border-radius:50%")}<div class="sk-col">${sk(`${70 - ((i * 13) % 30)}%`)}${cols > 1 ? sk(`${40 - ((i * 7) % 15)}%`, 9) : ""}</div>${cols > 2 ? sk("64px", 18, "border-radius:9px") : ""}</div>`).join("");
const skPanel = (rows, cols) => `<section class="panel"><div class="panel-head">${sk("120px", 13)}</div>${skRows(rows, cols)}</section>`;

function skeleton(view) {
  const head = `<div class="pagehead"><div>${sk("220px", 26)}<div style="margin-top:8px">${sk("320px", 11)}</div></div></div>`;
  const stats = (n) => `<div class="stats${n === 5 ? " five" : ""}">${Array.from({ length: n }, () => `<div class="stat">${sk("60%", 11)}<div style="margin:10px 0 8px">${sk("44px", 26)}</div>${sk("50%", 9)}</div>`).join("")}</div>`;
  const hero = `<section class="panel hero">${sk("160px", 12)}<div style="margin:10px 0 14px">${sk("90px", 38)}</div>${sk("100%", 26, "border-radius:7px")}</section>`;
  let body;
  if (view === "academic") body = hero + stats(5) + `<div class="grid-2">${skPanel(5, 3)}${skPanel(4, 2)}</div>`;
  else if (view === "items") body = `<div class="filters">${sk("100%", 30, "border-radius:8px")}</div>` + skPanel(10, 3);
  else if (view === "runs") body = skPanel(8, 3);
  else if (view === "settings") body = `<div class="settings"><div class="settings-nav">${Array.from({ length: 5 }, () => sk("80%", 14, "margin:9px 10px")).join("")}</div><div class="settings-main">${skPanel(3, 2)}${skPanel(4, 2)}</div></div>`;
  else body = hero + stats(4) + `<div class="grid-3">${skPanel(4, 2)}${skPanel(7, 3)}${skPanel(7, 2)}</div>`;
  return `<div class="skeleton" aria-busy="true" aria-label="Carregando">${head}${body}</div>`;
}

function animateEnter(root) {
  if (reducedMotion()) return;
  root.classList.remove("enter");
  void root.offsetWidth; // reinicia a animação
  root.classList.add("enter");
  setTimeout(() => root.classList.remove("enter"), 900);
  // Barras crescem do zero até o valor.
  root.querySelectorAll(".hero-bar .fill, .mini .fill, .grade-bar .fill").forEach((el) => {
    const target = el.style.width;
    el.style.transition = "none";
    el.style.width = "0";
    void el.offsetWidth;
    el.style.transition = "";
    requestAnimationFrame(() => { el.style.width = target; });
  });
  // Números contam até o valor final (mesmo formato: "7,5", "12").
  root.querySelectorAll(".stat .v, .hero-num").forEach((el) => countUp(el));
}

function countUp(el, ms = 650) {
  const raw = el.textContent.trim();
  if (!/^\d+(,\d+)?$/.test(raw)) return;
  const decimals = raw.includes(",") ? raw.split(",")[1].length : 0;
  const target = Number(raw.replace(",", "."));
  if (!target) return;
  const t0 = performance.now();
  const step = (t) => {
    const k = Math.min(1, (t - t0) / ms);
    const v = target * (1 - (1 - k) ** 3);
    el.textContent = k < 1 ? v.toFixed(decimals).replace(".", ",") : raw;
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

// ------------------------------------------------------------------ shared data
async function refreshShared() {
  const [health, stats, courses] = await Promise.all([api("/api/health"), api("/api/stats"), api("/api/courses")]);
  state.health = health;
  state.stats = stats;
  state.courses = courses;
  const h = $("#health");
  h.className = `health ${health.status === "ok" ? "ok" : "bad"}`;
  const sch = health.scheduler || {};
  const next = sch.next_run_at ? ` · próxima em ${Math.max(0, Math.round((new Date(sch.next_run_at) - Date.now()) / 1000))}s` : "";
  $(".label", h).textContent = health.status === "ok" ? `Conectado · ${sch.mode === "scheduler" ? "agendado" : "sob demanda"}${next}` : "Banco indisponível";
  h.title = health.error || `pgvector ${health.database?.pgvector} · coletor ${health.collector} · embeddings ${health.embeddings}`;
  try {
    state.academic = await api("/api/academic");
    renderSidebar(state.academic);
  } catch {
    state.academic = null;
  }
}

function renderSidebar(a) {
  const box = $("#side-courses");
  $("#side-term").textContent = a.term || "";
  const overdue = a.summary.overdue;
  const badgeEl = $("#nav-pending");
  badgeEl.textContent = overdue || "";
  badgeEl.classList.toggle("on", overdue > 0);
  badgeEl.title = overdue ? `${overdue} atrasada(s)` : "";
  if (!a.courses.length) {
    box.innerHTML = state.courses.slice(0, 14).map((c) => `<a href="#/items?course_id=${c.id}" title="${esc(c.name)}"><span class="dot-c" style="background:${courseColor(c.id)}"></span><span class="nm">${esc(shortCourse(c.name))}</span><span class="ct">${c.items}</span></a>`).join("");
    return;
  }
  box.innerHTML = a.courses.map((c) => {
    const o = c.official;
    const tail = c.overdue ? `<span class="ct" style="color:var(--red)">${c.overdue}!</span>` : c.pending ? `<span class="ct">${c.pending}</span>` : o.partial != null ? `<span class="ct">${fmtN(o.partial)}</span>` : "";
    return `<a href="#/academic" data-course="${c.course_id}" title="${esc(c.name)}"><span class="dot-c" style="background:${courseColor(c.course_id)}"></span><span class="nm">${esc(shortCourse(c.name))}</span>${tail}</a>`;
  }).join("");
}

// ------------------------------------------------------------------ dashboard
function itemRow(it, { compact = false } = {}) {
  return `<tr class="row ${state.drawerItem === it.id ? "selected" : ""}" data-item="${it.id}">
    <td class="muted nowrap" title="${esc(fmtDate(it.collected_at))}">${age(it.collected_at)}</td>
    <td class="title-cell"><div class="t1">${esc(it.title)}</div><div class="t2">${esc(it.source_id)}</div></td>
    ${compact ? "" : `<td class="muted hide-sm">${esc(it.module)}</td>`}
    <td class="hide-sm"><span class="type">${esc(it.item_type)}</span></td>
    <td>${stepper(it)}</td>
    <td>${badge(STATUS[it.status])}</td>
    <td class="hide-sm">${badge(REVIEW[it.review_status])}</td>
  </tr>`;
}

const EVENT_STYLE = {
  item_discovered: ["plus", "blue"], item_changed: ["refresh", "yellow"], item_completed: ["check", "green"],
  item_failed: ["alert", "red"], item_duplicate: ["copy", "gray"], item_reviewed: ["eye", "purple"],
  item_retry: ["refresh", "yellow"], item_requeued: ["refresh", "gray"], stage_completed: ["layers", "gray"],
  grade_posted: ["star", "purple"], official_grade: ["star", "purple"], assignment_graded: ["star", "purple"],
  deadline_new: ["calendar", "yellow"], deadline_done: ["check", "green"], academic_synced: ["cap", "blue"],
};
const clock = (iso) => new Date(iso).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });

function eventRow(e, fresh) {
  const [icon, color] = e.level === "error" ? ["alert", "red"] : EVENT_STYLE[e.kind] || ["activity", "gray"];
  const where = e.item_title ? `${shortCourse(e.course_name)} › ${e.item_title}` : shortCourse((e.data && e.data.course) || "");
  const today = new Date(e.created_at).toDateString() === new Date().toDateString();
  return `<div class="ev ${color} ${fresh ? "fresh" : ""}" data-item="${e.item_id ?? ""}" title="${esc(fmtDate(e.created_at))}">
    <div class="age">${today ? clock(e.created_at) : age(e.created_at)}</div>
    <div class="ico">${ic(icon)}</div>
    <div><div class="m">${esc(e.message)}</div>${where ? `<div class="s">${esc(where)}${e.stage ? ` · ${STAGE_LABEL[e.stage]}` : ""}</div>` : ""}</div>
  </div>`;
}

function heroBar(value, scale, passing, color) {
  const w = value == null ? 0 : Math.max(0, Math.min(100, (value / scale) * 100));
  const mark = (passing / scale) * 100;
  return `<div class="hero-bar"><div class="fill" style="width:${w}%;background:${color}"></div>
    <div class="mark" style="left:${mark}%"><span>${fmtN(passing, 0)}</span></div></div>`;
}

async function renderDashboard() {
  await refreshShared();
  const [recent, events] = await Promise.all([api("/api/items?limit=12"), api("/api/events?limit=40")]);
  const prevMax = state.lastEventId;
  state.lastEventId = events[0]?.id || prevMax;
  const st = state.stats.stats, a = state.academic;
  const sorted = [...recent.items].sort((x, y) => new Date(y.updated_at) - new Date(x.updated_at));
  const avg = a?.summary.average ?? null;
  const pass = a?.passing_grade ?? 7, scale = a?.grade_scale ?? 10;
  const avgColor = avg == null ? "var(--line-2)" : avg >= pass ? "var(--green)" : "var(--yellow)";
  const last = st.last_run ? `última coleta ${age(st.last_run.started_at)} atrás` : "nenhuma coleta ainda";

  const hero = a ? `<section class="panel hero">
      <div class="hero-top">
        <div><div class="hero-label">Média geral · notas oficiais</div><div class="hero-num" style="color:${avg == null ? "var(--subtle)" : avgColor}">${avg == null ? "—" : fmtN(avg)}</div></div>
        <div class="hero-title">${a.summary.at_risk ? `<span style="color:var(--red)">${a.summary.at_risk} disciplina(s) em risco</span>` : avg == null ? "Lance P1/P2 na aba Acadêmico" : "Tudo dentro da média"}
          <small>Semestre ${esc(a.term || "—")} · aprovação com ${fmtN(pass, 0)}</small></div>
      </div>
      ${heroBar(avg, scale, pass, avgColor)}
      <div class="hero-foot"><span><b>${a.summary.pending}</b> pendências</span><span style="color:${a.summary.overdue ? "var(--red)" : "inherit"}"><b>${a.summary.overdue}</b> atrasadas</span>
        <span><b>${a.summary.due_7d}</b> vencem em 7 dias</span><span><b>${a.courses.length}</b> disciplinas</span></div>
    </section>` : "";

  const cards = [
    ["Materiais", st.items, `${state.courses.length} disciplinas`, ""],
    ["Arquivos .md", st.documents, `${st.chunks} trechos indexados`, "green"],
    ["Para revisar", st.by_review.unreviewed || 0, `${st.by_review.approved || 0} aprovados`, "yellow"],
    ["Falhas", st.by_status.failed || 0, (st.by_status.queued || 0) + (st.by_status.processing || 0) ? "há itens na fila" : "fila vazia", (st.by_status.failed || 0) ? "red" : ""],
  ];

  const courses = a ? a.courses.map((c) => {
    const o = c.official, m = c.standing;
    const value = o.final ?? o.partial ?? m.partial_average;
    const label = o.final != null ? "média final" : o.partial != null ? "parcial oficial" : "atividades Moodle";
    const status = o.status === "abaixo_da_media" ? ["Abaixo", "red"] : STANDING[o.status] || [o.status, ""];
    const color = value == null ? "var(--line-2)" : value >= pass ? "var(--green)" : value >= pass * 0.75 ? "var(--yellow)" : "var(--red)";
    const need = o.final == null && o.needed != null && o.status !== "aprovado" && o.status !== "sem_notas" ? ` · precisa ${fmtN(o.needed)}` : "";
    return `<div class="proj" data-course="${c.course_id}">
      <div class="top"><span class="dot-c" style="background:${courseColor(c.course_id)}"></span><span class="nm" title="${esc(c.name)}">${esc(shortCourse(c.name))}</span><span class="val">${value == null ? "—" : fmtN(value)}</span></div>
      <div class="mini"><div class="fill" style="width:${value == null ? 0 : Math.min(100, (value / scale) * 100)}%;background:${color}"></div><div class="pass" style="left:${(pass / scale) * 100}%"></div></div>
      <div class="sub">${badge(status)} <span>${label}${need}${c.pending ? ` · ${c.pending} pend.` : ""}</span></div>
    </div>`;
  }).join("") : "";

  $("#view").innerHTML = `
    ${pageHead("Visão geral", `${new Date().toLocaleDateString("pt-BR", { weekday: "long", day: "numeric", month: "long" })} · ${last}`)}
    ${hero}
    <div class="stats">${cards.map(([k, v, sub, c]) => `<div class="stat ${c}"><div class="k">${k}</div><div class="v">${v}</div><div class="s">${esc(sub)}</div></div>`).join("")}</div>
    <div class="grid-3">
      <section class="panel">
        <div class="panel-head"><span class="title">Disciplinas</span><span class="meta"><a href="#/academic">detalhes →</a></span></div>
        ${courses || '<div class="empty">Sem dados acadêmicos (modo Moodle).</div>'}
      </section>
      <section class="panel">
        <div class="panel-head"><span class="title">Atividade recente</span><span class="meta"><a href="#/items">ver todos →</a></span></div>
        ${sorted.length ? `<div class="acts">${sorted.map((it) => `<div class="act ${state.drawerItem === it.id ? "selected" : ""}" data-item="${it.id}" title="${esc(it.title)}">
            <div class="t1">${esc(it.title)}</div>
            <div class="side">${badge(STATUS[it.status])}<span class="age" title="${esc(fmtDate(it.collected_at))}">${age(it.collected_at)}</span></div>
            <div class="t2">${stepper(it, { label: false })}<span class="where">${esc(shortCourse(it.course))} · ${esc(it.module)}</span></div>
          </div>`).join("")}</div>`
          : `<div class="empty">Nenhum material ainda. Clique em <b>Executar agora</b>.</div>`}
      </section>
      <section class="panel">
        <div class="panel-head"><span class="title">Últimas atualizações</span><span class="meta">ao vivo</span></div>
        <div class="feed">${events.map((e) => eventRow(e, prevMax && e.id > prevMax)).join("") || '<div class="empty">Sem eventos.</div>'}</div>
      </section>
    </div>`;
}

// ------------------------------------------------------------------ items
async function renderItems(params) {
  await refreshShared();
  const q = new URLSearchParams();
  for (const k of ["course_id", "stage", "status", "review_status", "item_type", "q", "offset"]) if (params.get(k)) q.set(k, params.get(k));
  q.set("limit", "100");
  const page = await api(`/api/items?${q}`);
  const grouped = params.get("group") !== "0";
  const opt = (pairs, cur) => pairs.map(([v, l]) => `<option value="${esc(v)}" ${String(cur ?? "") === String(v) ? "selected" : ""}>${esc(l)}</option>`).join("");
  const offset = Number(params.get("offset") || 0);

  let body = "";
  if (!page.items.length) body = `<tr><td colspan="7"><div class="empty">Nenhum item com esses filtros.</div></td></tr>`;
  else if (grouped) {
    let course = null;
    for (const it of page.items) {
      if (it.course !== course) {
        course = it.course;
        const n = page.items.filter((x) => x.course === course).length;
        body += `<tr class="group"><td colspan="7">${esc(course)}<span class="count">${n}</span></td></tr>`;
      }
      body += itemRow(it);
    }
  } else body = page.items.map((i) => itemRow(i)).join("");

  const by = state.stats.stats.by_stage;
  const funnel = `<div class="funnel">${STAGES.map((st) => `<a href="#/items?stage=${st}" class="${st === "drafted" ? "future" : ""}"><div class="n">${by[st] || 0}</div><div class="l">${STAGE_LABEL[st]}</div></a>`).join("")}</div>`;
  $("#view").innerHTML = `
    ${pageHead("Materiais", `${page.total} itens · Second Brain em Markdown`)}
    ${funnel}
    <section class="panel">
      <form class="filters" id="filters">
        <input class="input" name="q" placeholder="Buscar título, módulo ou arquivo…" value="${esc(params.get("q") || "")}" />
        <select class="select" name="course_id"><option value="">Todas as matérias</option>${opt(state.courses.map((c) => [c.id, `${c.name} (${c.items})`]), params.get("course_id"))}</select>
        <select class="select" name="stage"><option value="">Todos os estágios</option>${opt(STAGES.map((s) => [s, STAGE_LABEL[s]]), params.get("stage"))}</select>
        <select class="select" name="status"><option value="">Todos os status</option>${opt(Object.entries(STATUS).map(([k, v]) => [k, v[0]]), params.get("status"))}</select>
        <select class="select" name="review_status"><option value="">Revisão: todas</option>${opt(Object.entries(REVIEW).map(([k, v]) => [k, v[0]]), params.get("review_status"))}</select>
        <select class="select" name="item_type"><option value="">Tipo</option>${opt([["pdf", "PDF"], ["pptx", "PPTX"], ["html", "HTML"]], params.get("item_type"))}</select>
        <label class="toggle"><input type="checkbox" name="group" ${grouped ? "checked" : ""} /> Agrupar por matéria</label>
        <span class="spacer"></span>
        <button type="button" class="btn btn-ghost" id="clear-filters">Limpar</button>
      </form>
      <table class="t"><thead><tr><th>Idade</th><th>Item</th><th class="hide-sm">Módulo / aula</th><th class="hide-sm">Tipo</th><th>Estágio</th><th>Status</th><th class="hide-sm">Revisão</th></tr></thead>
        <tbody>${body}</tbody></table>
      <div class="pager"><span>${page.total} itens</span><span class="spacer" style="flex:1"></span>
        <button class="btn" data-page="-1" ${offset <= 0 ? "disabled" : ""}>‹ Anterior</button>
        <span>${page.total ? offset + 1 : 0}–${Math.min(offset + page.limit, page.total)}</span>
        <button class="btn" data-page="1" ${offset + page.limit >= page.total ? "disabled" : ""}>Próxima ›</button></div>
    </section>`;

  const form = $("#filters");
  const apply = () => {
    const p = new URLSearchParams();
    for (const [k, v] of new FormData(form).entries()) if (v && k !== "group") p.set(k, v);
    if (!form.group.checked) p.set("group", "0");
    go("items", p);
  };
  form.addEventListener("change", apply);
  form.addEventListener("submit", (e) => { e.preventDefault(); apply(); });
  let debounce;
  form.q.addEventListener("input", () => { clearTimeout(debounce); debounce = setTimeout(apply, 350); });
  $("#clear-filters").addEventListener("click", () => go("items"));
  document.querySelectorAll("[data-page]").forEach((b) => b.addEventListener("click", () => {
    const p = new URLSearchParams(params);
    p.set("offset", String(Math.max(0, offset + Number(b.dataset.page) * page.limit)));
    go("items", p);
  }));
  if (document.activeElement?.name !== "q" && params.get("q")) { form.q.focus(); form.q.setSelectionRange(form.q.value.length, form.q.value.length); }
}

// ------------------------------------------------------------------ runs
async function renderRuns() {
  await refreshShared();
  const runs = state.stats.runs;
  const st = { running: ["Rodando", "blue pulse"], succeeded: ["Sucesso", "green"], failed: ["Falhou", "red"], skipped: ["Ignorada", "gray"] };
  $("#view").innerHTML = `${pageHead("Execuções", "Histórico de coletas do pipeline")}<section class="panel">
    <div class="panel-head"><span class="title">Execuções do pipeline</span><span class="meta">${esc(state.health?.scheduler?.mode || "")}${state.health?.scheduler?.interval_seconds ? ` · a cada ${state.health.scheduler.interval_seconds}s` : ""}</span></div>
    ${runs.length ? `<table class="t"><thead><tr><th>#</th><th>Início</th><th>Gatilho</th><th>Status</th><th>Descobertos</th><th>Processados</th><th>Falhas</th><th>Duração</th><th>Erro</th></tr></thead><tbody>
      ${runs.map((r) => {
        const d = r.stats.discovered || {};
        const disc = Object.entries(d).map(([k, v]) => `${k}: ${v}`).join(" · ") || "—";
        return `<tr><td class="mono">${r.id}</td><td class="nowrap">${fmtDate(r.started_at)}</td><td>${esc(r.trigger)}</td><td>${badge(st[r.status] || [r.status, ""])}</td>
          <td class="muted">${esc(disc)}</td><td>${r.stats.processed ?? "—"}</td><td>${r.stats.failed ?? "—"}</td><td class="mono">${r.stats.duration_s != null ? r.stats.duration_s + "s" : "—"}</td><td class="muted">${esc(r.error || "")}</td></tr>`;
      }).join("")}</tbody></table>` : '<div class="empty">Nenhuma execução ainda.</div>'}</section>`;
}

// ------------------------------------------------------------------ acadêmico
const STANDING = {
  aprovado: ["Aprovado", "green"], em_andamento: ["Em andamento", "blue"], em_risco: ["Em risco", "yellow"],
  reprovado: ["Sem chance", "red"], abaixo_da_media: ["Abaixo da média", "red"], sem_notas: ["Sem notas", "gray"],
};
const SUBMISSION = {
  graded: ["Avaliado", "green"], submitted: ["Enviado", "blue"], draft: ["Rascunho", "yellow"],
  not_submitted: ["Não enviado", "red"], unknown: ["—", "gray"],
};
const fmtN = (n, d = 1) => (n == null ? "—" : Number(n).toLocaleString("pt-BR", { minimumFractionDigits: d, maximumFractionDigits: 2 }));
const pct = (f) => (f == null ? "—" : `${Math.round(f * 100)}%`);

function dueBadge(iso) {
  const ms = new Date(iso) - Date.now();
  const h = ms / 3600000;
  if (h < 0) {
    const d = Math.ceil(-h / 24);
    return badge([d <= 1 ? "Atrasada" : `Atrasada ${d}d`, "red"]);
  }
  if (h < 24) return badge([`${Math.max(1, Math.round(h))}h`, "red"]);
  if (h < 72) return badge([`${Math.round(h / 24)}d`, "yellow"]);
  return badge([`${Math.round(h / 24)}d`, "gray"]);
}

function gradeBar(value, scale, passing) {
  if (value == null) return '<span class="muted">—</span>';
  const w = Math.max(0, Math.min(100, (value / scale) * 100));
  const p = (passing / scale) * 100;
  const color = value >= passing ? "var(--green)" : "var(--blue)";
  return `<div class="grade-bar"><div class="track"><div class="fill" style="width:${w}%;background:${color}"></div><div class="pass" style="left:${p}%"></div></div><span class="val">${fmtN(value)}</span></div>`;
}

function deadlineRow(d) {
  const when = new Date(d.due_at).toLocaleString("pt-BR", { weekday: "short", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  return `<div class="deadline" ${d.course_id ? `data-course="${d.course_id}"` : ""}>
    <div class="n" title="${esc(d.name)}">${esc(d.name)}</div>
    <div class="right">${d.completed_at ? badge(["Concluída", "green"]) : dueBadge(d.due_at)}${d.url ? `<a class="go" href="${esc(d.url)}" target="_blank" rel="noopener" data-external>abrir ↗</a>` : ""}</div>
    <div class="c">${esc(d.course_name || "")} · ${esc(when)}${d.action ? ` · ${esc(d.action)}` : ""}</div>
  </div>`;
}

function neededCell(o, a) {
  if (o.final != null) return '<span class="muted">—</span>';
  if (o.needed == null) return '<span class="muted">—</span>';
  if (o.status === "aprovado") return '<span class="muted">garantido</span>';
  const missing = o.periods.map((p, i) => (p == null ? `P${i + 1}` : null)).filter(Boolean);
  const target = missing.length === 1 ? `na ${missing[0]}` : "em cada";
  const color = o.status === "reprovado" ? "var(--red)" : o.status === "em_risco" ? "var(--yellow)" : "inherit";
  const exam = o.exam_needed_estimate != null ? `<div class="muted" style="font-size:11px" title="Estimativa supondo nota = ${Math.round((1 - a.activities_weight) * 100)}% prova + ${Math.round(a.activities_weight * 100)}% atividades do Moodle">≈ ${fmtN(o.exam_needed_estimate)} na prova</div>` : "";
  return `<span class="num" style="color:${color}">${fmtN(o.needed)} ${target}</span>${exam}`;
}

function periodInputs(c, a) {
  return c.official.periods.map((v, i) => `<td><input class="pin input" type="text" inputmode="decimal" autocomplete="off" maxlength="5"
    value="${v == null ? "" : String(v).replace(".", ",")}" placeholder="P${i + 1}" data-course-id="${c.course_id}" data-period="${i + 1}" aria-label="P${i + 1} de ${esc(c.name)}" /></td>`).join("");
}

async function renderAcademic() {
  await refreshShared();
  const term = state.academicTerm ?? "";
  const a = await api(`/api/academic${term ? `?term=${encodeURIComponent(term)}` : ""}`);
  const s = a.summary;
  const cards = [
    ["Pendências", s.pending, "na linha do tempo do Moodle", "blue"],
    ["Atrasadas", s.overdue, "prazo já passou", s.overdue ? "red" : ""],
    ["Próximos 7 dias", s.due_7d, "entregas a vencer", s.due_7d ? "yellow" : ""],
    ["Aprovadas", a.courses.filter((c) => c.official.status === "aprovado").length, `de ${a.courses.length} disciplinas`, "green"],
    ["Em risco", s.at_risk, "disciplinas", s.at_risk ? "red" : ""],
  ];
  const chips = [...a.terms.map((t) => [t, t === a.current_term ? `${t} · atual` : t]), ["all", "Todos"]]
    .map(([v, l]) => `<button class="btn chip ${((a.term ?? "all") === v) ? "on" : ""}" data-term="${esc(v)}">${esc(l)}</button>`).join("");
  const heads = Array.from({ length: a.official_periods }, (_, i) => `<th>P${i + 1}</th>`).join("");
  const rows = a.courses.map((c) => {
    const o = c.official;
    const label = o.status === "abaixo_da_media" ? ["Abaixo da média", "red"] : STANDING[o.status] || [o.status, ""];
    return `<tr class="row" data-course="${c.course_id}">
      <td class="title-cell"><div class="t1" title="${esc(c.name)}"><span class="dot-c" style="display:inline-block;margin-right:7px;background:${courseColor(c.course_id)}"></span>${esc(shortCourse(c.name))}</div><div class="t2">${c.graded_items}/${c.total_items} atividades no Moodle</div></td>
      ${periodInputs(c, a)}
      <td class="num"><b>${o.final != null ? fmtN(o.final) : o.partial != null ? `<span class="muted">${fmtN(o.partial)}</span>` : "—"}</b></td>
      <td>${neededCell(o, a)}</td>
      <td>${badge(label)}</td>
      <td class="num hide-sm" title="Média nas atividades corrigidas do Moodle">${c.standing.partial_average == null ? '<span class="muted">—</span>' : fmtN(c.standing.partial_average)}</td>
      <td class="num">${c.pending ? `${c.pending}${c.overdue ? ` <span style="color:var(--red)">(${c.overdue}!)</span>` : ""}` : '<span class="muted">0</span>'}</td>
    </tr>`;
  }).join("");
  const avgColor = s.average == null ? "var(--line-2)" : s.average >= a.passing_grade ? "var(--green)" : "var(--yellow)";
  $("#view").innerHTML = `
    ${pageHead("Acadêmico", `Média final = média de P1…P${a.official_periods} ≥ ${fmtN(a.passing_grade, 0)} · notas oficiais do portal do aluno`, chips)}
    <section class="panel hero"><div class="hero-top"><div><div class="hero-label">Média geral</div><div class="hero-num" style="color:${s.average == null ? "var(--subtle)" : avgColor}">${s.average == null ? "—" : fmtN(s.average)}</div></div>
      <div class="hero-title">${s.at_risk ? `<span style="color:var(--red)">${s.at_risk} em risco</span>` : "Sem disciplinas em risco"}<small>${a.term ? `Semestre ${esc(a.term)}` : "Todos os semestres"}</small></div></div>
      ${heroBar(s.average, a.grade_scale, a.passing_grade, avgColor)}</section>
    <div class="stats five">${cards.map(([k, v, sub, cl]) => `<div class="stat ${cl}"><div class="k">${k}</div><div class="v">${v}</div><div class="s">${esc(sub)}</div></div>`).join("")}</div>
    <div class="grid-2">
      <section class="panel">
        <div class="panel-head"><span class="title">Disciplinas</span><span class="meta">${a.courses.length}</span></div>
        ${a.courses.length ? `<table class="t academic"><thead><tr><th>Disciplina</th>${heads}<th>Média</th><th>Precisa</th><th>Situação</th><th class="hide-sm">Moodle</th><th>Pend.</th></tr></thead><tbody>${rows}</tbody></table>`
          : '<div class="empty">Sem dados acadêmicos para este semestre.</div>'}
        <div class="note">Média final = (${Array.from({ length: a.official_periods }, (_, i) => `P${i + 1}`).join(" + ")}) / ${a.official_periods} ≥ ${fmtN(a.passing_grade, 0)}. Digite as notas do portal do aluno nos campos P1/P2 (salva ao sair do campo).
          "≈ na prova" estima a nota de prova supondo ${Math.round((1 - a.activities_weight) * 100)}% prova + ${Math.round(a.activities_weight * 100)}% atividades do Moodle (MT_ACTIVITIES_WEIGHT).</div>
      </section>
      <section class="panel">
        <div class="panel-head"><span class="title">Próximas entregas</span><span class="meta">${a.deadlines.length}</span></div>
        <div class="feed">${a.deadlines.map(deadlineRow).join("") || '<div class="empty">Nada pendente 🎉</div>'}
          ${a.recently_done.length ? `<div class="panel-head"><span class="title">Concluídas recentemente</span></div>${a.recently_done.map(deadlineRow).join("")}` : ""}
        </div>
      </section>
    </div>`;
}

async function saveOfficial(input) {
  const raw = input.value.trim().replace(",", ".");
  const value = raw === "" ? null : Number(raw);
  if (value != null && (Number.isNaN(value) || value < 0)) { toast("Nota inválida — use números como 8,5"); input.focus(); return; }
  try {
    await api(`/api/academic/courses/${input.dataset.courseId}/official`, { method: "PUT", body: JSON.stringify({ period: Number(input.dataset.period), value }) });
    toast(value == null ? `P${input.dataset.period} removida` : `P${input.dataset.period} salva`);
    await render();
  } catch (err) {
    toast(`Erro: ${err.message}`);
  }
}

async function openCourseDrawer(courseId) {
  state.drawerItem = null;
  state.drawerSig = null;
  const d = await api(`/api/academic/courses/${courseId}`);
  const c = d.course, st = c.standing;
  const grades = d.grades.filter((g) => !g.is_total);
  const total = d.grades.find((g) => g.is_total);
  $("#drawer-body").innerHTML = `
    <div class="d-head">
      <div style="flex:1;min-width:0"><h3 id="drawer-title">${esc(c.name)}</h3>
        <div style="display:flex;gap:6px;margin-top:8px">${badge(c.official.status === "abaixo_da_media" ? ["Abaixo da média", "red"] : STANDING[c.official.status] || [c.official.status, ""])}${c.pending ? badge([`${c.pending} pendência(s)`, c.overdue ? "red" : "yellow"]) : ""}</div></div>
      <button class="btn btn-ghost" data-close aria-label="Fechar">✕</button>
    </div>
    <div class="d-sec"><h2 class="section">Notas oficiais (portal do aluno)</h2><dl class="kv">
      ${c.official.periods.map((v, i) => `<dt>P${i + 1}</dt><dd class="num">${v == null ? '<span class="muted">não lançada</span>' : fmtN(v)}</dd>`).join("")}
      <dt>Média</dt><dd class="num">${c.official.final != null ? `<b>${fmtN(c.official.final)}</b> (final)` : c.official.partial != null ? `${fmtN(c.official.partial)} (parcial)` : "—"}</dd>
      ${c.official.needed != null && c.official.final == null ? `<dt>Precisa</dt><dd class="num">${fmtN(c.official.needed)} nas notas que faltam${c.official.exam_needed_estimate != null ? ` · ≈ ${fmtN(c.official.exam_needed_estimate)} na prova` : ""}</dd>` : ""}
    </dl></div>
    <div class="d-sec"><h2 class="section">Atividades no Moodle</h2><dl class="kv">
      <dt>Desempenho</dt><dd class="num">${fmtN(st.partial_average)} <span class="muted">média nas atividades corrigidas</span></dd>
      <dt>Corrigidas</dt><dd class="num">${c.graded_items}/${c.total_items}${st.weighted ? ` · ${pct(st.graded_weight)} do peso` : ""}</dd>
      ${total ? `<dt>Total no Moodle</dt><dd class="num">${esc(total.grade_text || "—")}</dd>` : ""}
    </dl></div>
    <div class="d-sec"><h2 class="section">Notas (${grades.filter((g) => g.grade_text).length}/${grades.length})</h2>
      ${grades.length ? `<table class="t"><thead><tr><th>Item</th><th>Peso</th><th>Nota</th><th>%</th></tr></thead><tbody>
        ${grades.map((g) => `<tr><td><div>${esc(g.name)}</div>${g.feedback ? `<div class="feedback">“${esc(g.feedback)}”</div>` : ""}</td>
          <td class="num">${pct(g.weight)}</td><td class="num">${g.grade_text ? esc(g.grade_text) : '<span class="muted">—</span>'}${g.grade_max ? `<span class="muted"> / ${fmtN(g.grade_max, 0)}</span>` : ""}</td>
          <td class="num">${pct(g.percentage)}</td></tr>`).join("")}</tbody></table>` : '<span class="muted">Relatório de notas vazio.</span>'}
    </div>
    <div class="d-sec"><h2 class="section">Tarefas</h2>
      ${d.activities.length ? `<table class="t"><tbody>${d.activities.map((t) => `<tr><td><div>${esc(t.name)}</div><div class="muted" style="font-size:11px">${esc(t.time_remaining || t.due_text || "")}</div></td>
        <td>${badge(SUBMISSION[t.state] || [t.state, ""])}${t.overdue && t.state === "not_submitted" ? " " + badge(["Atrasada", "red"]) : ""}</td>
        <td class="num">${esc(t.grade_text || "")}</td><td>${t.url ? `<a href="${esc(t.url)}" target="_blank" rel="noopener" data-external>abrir ↗</a>` : ""}</td></tr>`).join("")}</tbody></table>`
        : '<span class="muted">Nenhuma tarefa com status lido.</span>'}
    </div>
    <div class="d-sec"><h2 class="section">Prazos</h2>
      <div class="panel">${d.deadlines.map(deadlineRow).join("") || '<div class="empty">Sem prazos.</div>'}</div></div>`;
  $("#drawer").classList.add("open");
  $("#drawer").setAttribute("aria-hidden", "false");
}

// ------------------------------------------------------------------ drawer
async function openDrawer(id, { keepDoc = false, poll = false } = {}) {
  if (!poll && !keepDoc && state.drawerItem !== id) {
    $("#drawer-body").innerHTML = `<div class="skeleton" style="padding:18px">${sk("60%", 20)}<div style="margin:10px 0 18px">${sk("40%", 11)}</div>${sk("100%", 34, "border-radius:8px")}<div style="height:18px"></div>${Array.from({ length: 6 }, (_, i) => `<div style="margin:10px 0">${sk(`${90 - i * 9}%`, 11)}</div>`).join("")}</div>`;
    $("#drawer").classList.add("open");
    $("#drawer").setAttribute("aria-hidden", "false");
  }
  state.drawerItem = id;
  const d = await api(`/api/items/${id}`);
  const it = d.item;
  const sig = `${id}|${it.updated_at}|${it.status}|${it.stage}|${d.events.length}|${d.chunks}|${d.embedded_chunks}`;
  if (poll && sig === state.drawerSig) return; // nada mudou: não redesenha (preserva rolagem do .md)
  state.drawerSig = sig;
  const activeDoc = keepDoc ? $(".docs a.active")?.dataset.doc : null;
  $("#drawer-body").innerHTML = `
    <div class="d-head">
      <div style="flex:1;min-width:0"><h3 id="drawer-title">${esc(it.title)}</h3><div class="sub">${esc(it.course)} › ${esc(it.module)}</div>
        <div style="display:flex;gap:6px;margin-top:8px">${badge(STATUS[it.status])}${badge(REVIEW[it.review_status])}<span class="type">${esc(it.item_type)}</span></div></div>
      <button class="btn btn-ghost" data-close aria-label="Fechar">✕</button>
    </div>
    <div class="d-sec"><h2 class="section">Pipeline</h2>${stepsLarge(it)}
      ${it.error ? `<div class="err" style="margin-top:10px">${esc(it.error)}</div>` : ""}
      ${it.duplicate_of_id ? `<p class="muted">Conteúdo idêntico ao <a href="#" data-open="${it.duplicate_of_id}">item #${it.duplicate_of_id}</a>.</p>` : ""}
      <div style="margin-top:10px"><button class="btn" id="reprocess" ${it.status === "duplicate" ? "disabled" : ""}>↻ Reprocessar</button></div></div>
    <div class="d-sec"><dl class="kv">
      <dt>Arquivo</dt><dd class="mono">${esc(it.source_id)}</dd>
      <dt>Tamanho</dt><dd>${fmtBytes(it.size_bytes)}</dd>
      <dt>Hash</dt><dd class="mono">${esc(it.content_hash.slice(0, 16))}…</dd>
      <dt>Coletado</dt><dd>${fmtDate(it.collected_at)}</dd>
      <dt>Processado</dt><dd>${fmtDate(it.processed_at)}</dd>
      <dt>Chunks</dt><dd>${d.chunks} (${d.embedded_chunks} com embedding)</dd>
      <dt>Tentativas</dt><dd>${it.attempts}</dd></dl></div>
    <div class="d-sec"><h2 class="section">Revisão</h2>
      <textarea id="review-note" placeholder="Observação (opcional)">${esc(it.review_note || "")}</textarea>
      <div class="review-actions">
        <button class="btn btn-green" data-review="approved">✓ Aprovar</button>
        <button class="btn btn-yellow" data-review="needs_changes">✎ Precisa de ajustes</button>
        <button class="btn btn-ghost" data-review="unreviewed">Limpar</button>
        ${it.reviewed_at ? `<span class="muted" style="align-self:center">revisado ${fmtDate(it.reviewed_at)}</span>` : ""}
      </div>
      <p class="muted" style="margin:10px 0 0">Rascunho/resumo do agente: disponível na próxima fase (estágio <b>Rascunho</b>).</p></div>
    <div class="d-sec"><h2 class="section">Partições .md (${d.documents.length})</h2>
      <div class="docs">${d.documents.map((doc) => `<a href="#" data-doc="${doc.id}"><span class="ord">${String(doc.ordinal).padStart(2, "0")}</span><span>${esc(doc.title)}</span><span class="loc">${esc(doc.locator)}</span></a>`).join("") || '<span class="muted">Nenhuma partição gerada ainda.</span>'}</div>
      <div id="doc-view" style="margin-top:10px"></div></div>
    <div class="d-sec"><h2 class="section">Linha do tempo</h2><ul class="timeline">
      ${d.events.map((e) => `<li><span class="when" title="${esc(fmtDate(e.created_at))}">${age(e.created_at)}</span><span class="${esc(e.level)}">${e.stage ? `<b>${STAGE_LABEL[e.stage]}</b> · ` : ""}${esc(e.message)}</span></li>`).join("")}
    </ul></div>`;
  $("#drawer").classList.add("open");
  $("#drawer").setAttribute("aria-hidden", "false");
  document.querySelectorAll("tr.row, .act").forEach((r) => r.classList.toggle("selected", Number(r.dataset.item) === id));
  const first = activeDoc || d.documents[0]?.id;
  if (first) await showDoc(first);
}

async function showDoc(docId) {
  document.querySelectorAll(".docs a").forEach((a) => a.classList.toggle("active", a.dataset.doc === String(docId)));
  const view = $("#doc-view");
  try {
    const doc = await api(`/api/documents/${docId}`);
    const fm = Object.entries(doc.frontmatter).filter(([k]) => k !== "tags").map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : v}`).join("\n");
    view.innerHTML = `<div class="fm">${esc(fm)}</div><div class="md">${renderMarkdown(doc.markdown)}</div><div class="muted mono" style="margin-top:6px">${esc(doc.path)}</div>`;
  } catch (e) {
    view.innerHTML = `<div class="err">${esc(e.message)}</div>`;
  }
}

function closeDrawer() {
  state.drawerItem = null;
  state.drawerSig = null;
  $("#drawer").classList.remove("open");
  $("#drawer").setAttribute("aria-hidden", "true");
  document.querySelectorAll("tr.row.selected, .act.selected").forEach((r) => r.classList.remove("selected"));
}

// ------------------------------------------------------------------ events
document.addEventListener("click", async (e) => {
  if (e.target.closest("[data-external]")) return; // links para o Moodle abrem normalmente
  if (e.target.closest("input.pin")) return; // edição de nota não abre o painel
  const termBtn = e.target.closest("[data-term]");
  if (termBtn) { state.academicTerm = termBtn.dataset.term; render(); return; }
  const course = e.target.closest("[data-course]");
  if (course && !e.target.closest("[data-close]")) { openCourseDrawer(Number(course.dataset.course)).catch((err) => toast(`Erro: ${err.message}`)); return; }
  const t = e.target.closest("[data-item],[data-close],[data-doc],[data-review],[data-open],#reprocess,#run-now");
  if (!t) return;
  if (t.matches("[data-close]")) return closeDrawer();
  if (t.matches("[data-doc]")) { e.preventDefault(); return showDoc(t.dataset.doc); }
  if (t.matches("[data-open]")) { e.preventDefault(); return openDrawer(Number(t.dataset.open)); }
  if (t.matches("[data-item]")) { if (t.dataset.item) openDrawer(Number(t.dataset.item)); return; }
  try {
    if (t.matches("[data-review]")) {
      await api(`/api/items/${state.drawerItem}/review`, { method: "PATCH", body: JSON.stringify({ status: t.dataset.review, note: $("#review-note").value || null }) });
      toast("Revisão registrada");
      await Promise.all([openDrawer(state.drawerItem, { keepDoc: true }), render()]);
    } else if (t.id === "reprocess") {
      const r = await api(`/api/items/${state.drawerItem}/reprocess`, { method: "POST" });
      toast(r.detail);
      await openDrawer(state.drawerItem, { keepDoc: true });
    } else if (t.id === "run-now") {
      t.disabled = true;
      const r = await api("/api/pipeline/run", { method: "POST" });
      toast(r.detail);
      setTimeout(() => { t.disabled = false; render(); }, 1200);
    }
  } catch (err) {
    toast(`Erro: ${err.message}`);
  }
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if ($("#drawer").classList.contains("open")) closeDrawer();
  else if (isChatOpen()) toggleChat(false);
});
window.addEventListener("hashchange", render);
function smoothTheme() {
  if (reducedMotion()) return;
  const root = document.documentElement;
  root.classList.add("theme-anim");
  clearTimeout(smoothTheme._t);
  smoothTheme._t = setTimeout(() => root.classList.remove("theme-anim"), 350);
}

function setSidebar(collapsed) {
  const root = document.documentElement;
  if (collapsed) root.dataset.sidebar = "collapsed";
  else delete root.dataset.sidebar;
  const btn = $("#side-toggle");
  btn.title = collapsed ? "Expandir barra lateral ( [ )" : "Recolher barra lateral ( [ )";
  btn.setAttribute("aria-label", btn.title);
  btn.setAttribute("aria-expanded", String(!collapsed));
  try { collapsed ? localStorage.setItem("mt-sidebar", "collapsed") : localStorage.removeItem("mt-sidebar"); } catch {}
}
$("#side-toggle").addEventListener("click", () => setSidebar(document.documentElement.dataset.sidebar !== "collapsed"));
document.addEventListener("keydown", (e) => {
  const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName) || e.target.isContentEditable;
  if (e.key === "[" && !typing && !e.ctrlKey && !e.metaKey && !e.altKey) setSidebar(document.documentElement.dataset.sidebar !== "collapsed");
});

function applyThemeIcon() {
  const btn = $("#theme-toggle");
  if (btn) btn.innerHTML = ic(document.documentElement.dataset.theme === "light" ? "moon" : "sun");
}
$("#theme-toggle")?.addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  smoothTheme();
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem("mt-theme", next); } catch {}
  applyThemeIcon();
});
document.addEventListener("change", (e) => { if (e.target.matches("input.pin")) saveOfficial(e.target); });
document.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches("input.pin")) e.target.blur(); });

function schedulePoll() {
  clearTimeout(state.timer);
  state.timer = setTimeout(async () => {
    const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName);
    // Configurações não são redesenhadas pelo polling (preserva o que está sendo editado).
    if (!document.hidden && !typing && route().view !== "settings") {
      await render();
      if (state.drawerItem) await openDrawer(state.drawerItem, { keepDoc: true, poll: true }).catch(() => {});
    }
    schedulePoll();
  }, POLL_MS);
}

hydrateIcons();
applyThemeIcon();
setSidebar(document.documentElement.dataset.sidebar === "collapsed");
initAgent();
render().then(schedulePoll);
