"use strict";
/* MoodleTracker — Configurações + Assistente (chat com streaming).
   Carregado antes de app.js: só define funções; tudo que usa utilitários de app.js roda depois (initAgent). */

const AG = {
  providers: null, // catálogo + status das chaves
  status: null, // /api/agent/status
  draft: null, // configuração em edição na aba Assistente
  models: {}, // modelos carregados ao vivo por provedor
  convId: null,
  messages: [],
  abort: null,
  historyOpen: false,
};

const EFFORTS = [["low", "Baixo"], ["medium", "Médio"], ["high", "Alto"], ["xhigh", "Muito alto"], ["max", "Máximo"]];
const STYLES = [["conciso", "Conciso"], ["equilibrado", "Equilibrado"], ["detalhado", "Detalhado"]];
const SUGGESTIONS = [
  "Quais são minhas pendências desta semana?",
  "Quanto preciso tirar na P2 em cada disciplina?",
  "Resuma o conteúdo mais recente de Banco de Dados",
  "Monte 5 questões de revisão com gabarito sobre normalização",
];

function plogo(p, cls = "") {
  if (!p || !p.icon) return `<span class="plogo blank ${cls}">${ic("sparkle")}</span>`;
  const src = `/static/providers/${p.icon}`;
  return p.mono
    ? `<span class="plogo mono ${cls}" style="--src:url('${src}')" aria-hidden="true"></span>`
    : `<img class="plogo ${cls}" src="${src}" alt="" />`;
}
const providerById = (id) => (AG.providers || []).find((p) => p.id === id);
const modelLabel = (m) => {
  const parts = String(m || "").split("-");
  if (parts.length >= 3 && parts[0] === "claude" && parts.slice(2).every((x) => /^\d+$/.test(x)))
    return `${parts[1][0].toUpperCase()}${parts[1].slice(1)} ${parts.slice(2).join(".")}`;
  return m || "";
};

async function loadAgentMeta(force = false) {
  const [providers, status] = await Promise.all([
    !force && AG.providers ? AG.providers : api("/api/agent/providers"),
    api("/api/agent/status"),
  ]);
  AG.providers = providers;
  AG.status = status;
  if (force) AG.providers = await api("/api/agent/providers");
  updateChatHeader();
  return status;
}

// =================================================================== Configurações

const TABS = [
  ["assistant", "Assistente", "sparkle"],
  ["collect", "Coleta", "refresh"],
  ["academic", "Acadêmico", "cap"],
  ["interface", "Interface", "palette"],
  ["system", "Sistema", "server"],
];

async function renderSettings(params) {
  const tab = TABS.some(([k]) => k === params.get("tab")) ? params.get("tab") : "assistant";
  await loadAgentMeta(true);
  const nav = TABS.map(([k, label, icon]) => `<a href="#/settings?tab=${k}" class="${k === tab ? "on" : ""}">${ic(icon)}${label}</a>`).join("");
  let body = "";
  if (tab === "assistant") body = assistantTab();
  else if (tab === "collect" || tab === "academic") body = prefsTab(tab, await api("/api/settings"));
  else if (tab === "interface") body = interfaceTab();
  else body = await systemTab();
  $("#view").innerHTML = `${pageHead("Configurações", "Preferências salvas neste computador · chaves de API nunca saem daqui, exceto para o provedor escolhido")}
    <div class="settings"><nav class="settings-nav">${nav}</nav><div class="settings-main" id="settings-main">${body}</div></div>`;
  if (tab === "assistant") bindAssistantTab();
  if (tab === "collect" || tab === "academic") bindPrefsTab();
  if (tab === "interface") bindInterfaceTab();
}

const row = (label, desc, ctl, cls = "") =>
  `<div class="srow ${cls}"><div><div class="lbl">${label}</div>${desc ? `<div class="desc">${desc}</div>` : ""}</div><div class="ctl">${ctl}</div></div>`;
const sw = (id, on) => `<label class="switch"><input type="checkbox" id="${id}" ${on ? "checked" : ""}/><span></span></label>`;
const seg = (id, opts, value) =>
  `<div class="seg" id="${id}">${opts.map(([v, l]) => `<button type="button" data-v="${v}" class="${v === value ? "on" : ""}">${l}</button>`).join("")}</div>`;

// ------------------------------------------------------------------ aba Assistente

function assistantTab() {
  const cfg = AG.status.config;
  AG.draft = AG.draft && AG.draft._fresh ? AG.draft : { ...cfg, provider: cfg.provider || "anthropic", _fresh: true };
  const d = AG.draft;
  const p = providerById(d.provider) || AG.providers[0];
  const grid = AG.providers.map((x) => `<button type="button" class="prov ${x.id === d.provider ? "on" : ""}" data-prov="${x.id}">
      ${plogo(x)}<div><div class="nm">${esc(x.label)}</div><div class="vd">${esc(x.vendor)}</div></div>${x.key.configured && x.key_required ? '<span class="ok" title="Chave configurada"></span>' : ""}</button>`).join("");
  const key = p.key;
  const keyState = !p.key_required
    ? `<span class="pill">${ic("check")}Não precisa de chave</span>`
    : key.configured
      ? `<span class="pill">${ic("key")}${key.source === "local" ? "Salva neste computador" : `Da variável ${esc(key.source)}`} ${esc(key.hint || "")}</span>${key.source === "local" ? '<a href="#" id="key-del">remover</a>' : ""}`
      : `<span class="pill warn">${ic("alert")}Nenhuma chave configurada</span>`;
  const models = [...new Set([...(AG.models[p.id] || []), ...p.models])];
  const isClaude = p.protocol === "anthropic";
  const active = AG.status.provider && AG.status.provider.id === p.id;
  return `
    <section class="panel sgroup">
      <div class="panel-head"><span class="title">Provedor de IA</span><span class="meta">${AG.status.ready ? `ativo: ${esc(AG.status.provider.label)} · ${esc(AG.status.model_label)}` : esc(AG.status.reason || "")}</span></div>
      <div class="providers">${grid}</div>
    </section>
    <section class="panel sgroup">
      <div class="panel-head">${plogo(p)}<span class="title">${esc(p.label)}</span><span class="muted">${esc(p.vendor)}</span>
        ${active ? '<span class="badge green" style="margin-left:6px">em uso</span>' : ""}
        <span class="meta">${p.key_url ? `<a href="${esc(p.key_url)}" target="_blank" rel="noopener" data-external>Obter chave ${ic("ext")}</a>` : ""}</span></div>
      <div class="panel-body">
        ${p.note ? `<div class="srow stack"><div class="desc">${esc(p.note)}</div></div>` : ""}
        ${p.key_required ? row("Chave de API", `<div class="keyline">${keyState}</div>`,
          `<input class="input" id="key-input" type="password" autocomplete="off" spellcheck="false" placeholder="${key.configured ? "Substituir chave…" : "Cole a chave aqui"}" />
           <button class="btn" type="button" id="key-save">Salvar chave</button>`) : row("Chave de API", `<div class="keyline">${keyState}</div>`, "")}
        ${row("Modelo", `Sugestões do catálogo; use <b>Carregar</b> para listar os modelos disponíveis na sua conta.`,
          `<input class="input" id="f-model" list="model-list" value="${esc(d.model || p.default_model)}" placeholder="nome do modelo" spellcheck="false" />
           <datalist id="model-list">${models.map((m) => `<option value="${esc(m)}">${esc(modelLabel(m))}</option>`).join("")}</datalist>
           <button class="btn" type="button" id="models-load" title="Listar modelos da conta">${ic("refresh")}Carregar</button>`)}
        ${isClaude ? row("Esforço de raciocínio", "Quanto o Claude pensa antes de responder. Médio equilibra qualidade, tempo e custo.", seg("f-effort", EFFORTS, d.effort || "medium"))
          : row("Temperatura", "Vazio = padrão do provedor. Valores baixos deixam as respostas mais previsíveis.", `<input class="input num" id="f-temp" type="number" min="0" max="2" step="0.1" value="${d.temperature ?? ""}" placeholder="padrão" />`)}
        <details class="adv"><summary>Avançado</summary>
          ${row("Endpoint (base URL)", `Padrão: <span class="mono">${esc(p.base_url)}</span>`, `<input class="input" id="f-base" value="${esc(d.base_url || "")}" placeholder="${esc(p.base_url)}" spellcheck="false" />`)}
          ${row("Máximo de tokens na resposta", "Limite de tamanho de cada resposta.", `<input class="input num" id="f-max" type="number" min="256" max="64000" step="256" value="${d.max_tokens}" />`)}
        </details>
      </div>
      <div class="sactions"><span id="test-out" class="test-out"></span><span class="grow"></span>
        <button class="btn" type="button" id="agent-test">${ic("activity")}Testar conexão</button>
        <button class="btn btn-primary" type="button" id="agent-save">Salvar e usar</button></div>
    </section>
    <section class="panel sgroup">
      <div class="panel-head"><span class="title">Comportamento</span></div>
      <div class="panel-body">
        ${row("Estilo das respostas", "", seg("f-style", STYLES, d.style))}
        ${row("Usar o painel acadêmico", "Envia notas, médias e prazos do semestre como contexto (para perguntas como “quanto preciso na P2?”).", sw("f-academic", d.use_academic))}
        ${row("Buscar nos materiais", "Procura trechos relevantes no Second Brain e pede para o modelo citar as fontes [n].",
          `${sw("f-materials", d.use_materials)}<input class="input num" id="f-k" type="number" min="1" max="20" value="${d.materials_k}" title="Trechos por pergunta" style="width:70px" /><span class="muted">trechos</span>`)}
        ${row("Instruções personalizadas", "Ex.: “sou do 4º semestre de Ciência da Computação; explique com exemplos em Python”.", `<textarea id="f-instr" maxlength="4000" placeholder="Opcional">${esc(d.instructions || "")}</textarea>`, "stack")}
      </div>
      <div class="sactions"><span class="muted">O contexto enviado vai apenas para o provedor escolhido.</span><span class="grow"></span>
        <button class="btn btn-primary" type="button" data-save-agent>Salvar</button></div>
    </section>`;
}

function readDraft() {
  const d = AG.draft;
  const p = providerById(d.provider);
  const val = (id) => $(id)?.value.trim();
  d.model = val("#f-model") || p.default_model || null;
  d.base_url = val("#f-base") || null;
  d.max_tokens = Number(val("#f-max")) || 4096;
  if ($("#f-temp")) d.temperature = val("#f-temp") === "" ? null : Number(val("#f-temp"));
  d.effort = $("#f-effort .on")?.dataset.v || d.effort;
  d.style = $("#f-style .on")?.dataset.v || d.style;
  d.use_academic = $("#f-academic").checked;
  d.use_materials = $("#f-materials").checked;
  d.materials_k = Number(val("#f-k")) || 6;
  d.instructions = $("#f-instr").value;
  const { _fresh, ...cfg } = d;
  return cfg;
}

function bindAssistantTab() {
  const main = $("#settings-main");
  main.addEventListener("click", async (e) => {
    const prov = e.target.closest("[data-prov]");
    if (prov) {
      readDraft();
      const id = prov.dataset.prov;
      if (id !== AG.draft.provider) {
        const p = providerById(id);
        AG.draft.provider = id;
        AG.draft.model = p.default_model || null;
        AG.draft.base_url = null;
      }
      main.innerHTML = assistantTab();
      animateEnter(main);
      return;
    }
    const segBtn = e.target.closest(".seg button");
    if (segBtn) { segBtn.parentElement.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b === segBtn)); return; }
    const out = $("#test-out");
    try {
      if (e.target.closest("#key-save")) {
        const v = $("#key-input").value.trim();
        if (v.length < 8) return toast("Cole uma chave válida");
        readDraft();
        await api(`/api/agent/keys/${AG.draft.provider}`, { method: "PUT", body: JSON.stringify({ api_key: v }) });
        toast("Chave salva neste computador");
        await loadAgentMeta(true);
        main.innerHTML = assistantTab();
      } else if (e.target.closest("#key-del")) {
        e.preventDefault();
        readDraft();
        await api(`/api/agent/keys/${AG.draft.provider}`, { method: "DELETE" });
        toast("Chave removida");
        await loadAgentMeta(true);
        main.innerHTML = assistantTab();
      } else if (e.target.closest("#models-load")) {
        const btn = e.target.closest("#models-load");
        btn.disabled = true;
        readDraft();
        const q = new URLSearchParams({ provider: AG.draft.provider });
        if (AG.draft.base_url) q.set("base_url", AG.draft.base_url);
        try {
          const r = await api(`/api/agent/models?${q}`);
          AG.models[AG.draft.provider] = r.models;
          main.innerHTML = assistantTab();
          toast(`${r.models.length} modelo(s) disponíveis`);
        } finally { btn.disabled = false; }
      } else if (e.target.closest("#agent-test")) {
        const btn = e.target.closest("#agent-test");
        btn.disabled = true;
        out.className = "test-out";
        out.textContent = "Testando…";
        try {
          const r = await api("/api/agent/test", { method: "POST", body: JSON.stringify(readDraft()) });
          out.className = "test-out ok";
          out.textContent = `✓ Respondeu em ${(r.latency_ms / 1000).toFixed(1)} s · ${r.model}`;
        } catch (err) {
          out.className = "test-out bad";
          out.textContent = err.message;
        } finally { btn.disabled = false; }
      } else if (e.target.closest("#agent-save, [data-save-agent]")) {
        await api("/api/agent/config", { method: "PUT", body: JSON.stringify(readDraft()) });
        AG.draft = null;
        await loadAgentMeta(true);
        main.innerHTML = assistantTab();
        toast(AG.status.ready ? `Assistente usando ${AG.status.provider.label} · ${AG.status.model_label}` : "Configuração salva");
      }
    } catch (err) {
      toast(`Erro: ${err.message}`);
    }
  });
  main.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.id === "key-input") { e.preventDefault(); $("#key-save").click(); } });
}

// ------------------------------------------------------------------ abas Coleta / Acadêmico

const PREF_UI = {
  collect: {
    title: "Coleta automática",
    fields: {
      schedule_interval_seconds: { unit: "min", scale: 60, step: 1, desc: "De quanto em quanto tempo o Moodle é verificado (vale na hora, sem reiniciar)." },
      moodle_page_refresh_minutes: { unit: "min", step: 1, desc: "Páginas e arquivos sem data de modificação são revalidados nesse intervalo." },
      moodle_external_refresh_hours: { unit: "h", step: 0.5, desc: "Google Slides, Docs e Drive são reexportados no máximo nessa frequência." },
    },
  },
  academic: {
    title: "Regras de nota",
    fields: {
      academic_enabled: { desc: "Lê notas, prazos e status de envio do Moodle a cada coleta." },
      passing_grade: { step: 0.1, desc: "Média final mínima para aprovação." },
      official_periods: { step: 1, desc: "Quantas notas oficiais (P1, P2…) compõem a média final." },
      activities_weight: { unit: "%", scale: 0.01, step: 5, desc: "Peso presumido das atividades do Moodle em cada nota de período (usado na estimativa “≈ X na prova”)." },
      deadlines_days_back: { unit: "dias", step: 1, desc: "Prazos vencidos mostrados como atrasados até esse limite." },
      deadlines_days_ahead: { unit: "dias", step: 1, desc: "Horizonte de prazos futuros consultados no calendário." },
    },
  },
};
const fmtPref = (v, ui) => (typeof v === "boolean" ? (v ? "ligado" : "desligado") : `${+(v / (ui.scale || 1)).toFixed(2)}${ui.unit ? ` ${ui.unit}` : ""}`);

function prefsTab(tab, snap) {
  const ui = PREF_UI[tab];
  const rows = snap.fields.filter((f) => f.key in ui.fields).map((f) => {
    const u = ui.fields[f.key];
    const reset = f.overridden ? ` · <span class="reset" data-reset="${f.key}">restaurar padrão (${esc(fmtPref(f.default, u))})</span>` : "";
    const ctl = typeof f.value === "boolean" ? sw(`p-${f.key}`, f.value)
      : `<input class="input num" type="number" step="${u.step}" data-key="${f.key}" data-scale="${u.scale || 1}" value="${+(f.value / (u.scale || 1)).toFixed(4)}" />${u.unit ? `<span class="muted">${u.unit}</span>` : ""}`;
    return row(esc(f.label), `${esc(u.desc)}${reset}`, ctl);
  }).join("");
  return `<section class="panel sgroup"><div class="panel-head"><span class="title">${ui.title}</span><span class="meta">sobrepõe o .env</span></div>
    <div class="panel-body">${rows}</div>
    <div class="sactions"><span class="muted">Valores iguais ao .env deixam de ser personalizados.</span><span class="grow"></span><button class="btn btn-primary" type="button" id="prefs-save">Salvar</button></div></section>`;
}

function bindPrefsTab() {
  const main = $("#settings-main");
  const save = async (values) => {
    try {
      await api("/api/settings", { method: "PUT", body: JSON.stringify({ values }) });
      toast("Preferências salvas");
      render();
    } catch (err) { toast(`Erro: ${err.message}`); }
  };
  main.addEventListener("click", (e) => {
    const reset = e.target.closest("[data-reset]");
    if (reset) {
      const f = reset.dataset.reset;
      api("/api/settings").then((s) => save({ [f]: s.fields.find((x) => x.key === f).default }));
      return;
    }
    if (!e.target.closest("#prefs-save")) return;
    const values = {};
    main.querySelectorAll("input[data-key]").forEach((i) => { if (i.value !== "") values[i.dataset.key] = Number(i.value) * Number(i.dataset.scale); });
    main.querySelectorAll(".switch input").forEach((i) => { values[i.id.replace(/^p-/, "")] = i.checked; });
    if ("schedule_interval_seconds" in values) values.schedule_interval_seconds = Math.round(values.schedule_interval_seconds);
    save(values);
  });
}

// ------------------------------------------------------------------ abas Interface / Sistema

function interfaceTab() {
  let pref = "system";
  try { pref = localStorage.getItem("mt-theme") || "system"; } catch {}
  return `<section class="panel sgroup"><div class="panel-head"><span class="title">Aparência</span></div><div class="panel-body">
    ${row("Tema", "“Sistema” acompanha o modo claro/escuro do seu computador.", seg("f-theme", [["dark", "Escuro"], ["light", "Claro"], ["system", "Sistema"]], pref))}
    ${row("Assistente", "Abra e feche o chat de qualquer tela.", '<span class="muted"><kbd class="mono">Ctrl</kbd> + <kbd class="mono">J</kbd> · Esc fecha</span>')}
  </div></section>`;
}

function bindInterfaceTab() {
  $("#f-theme").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    $("#f-theme").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
    setTheme(b.dataset.v);
  });
}

function setTheme(pref) {
  const dark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  smoothTheme();
  document.documentElement.dataset.theme = pref === "system" ? (dark ? "dark" : "light") : pref;
  try { pref === "system" ? localStorage.removeItem("mt-theme") : localStorage.setItem("mt-theme", pref); } catch {}
  applyThemeIcon();
}

async function systemTab() {
  const h = await api("/api/health");
  const st = AG.status;
  const db = h.database || {};
  return `<section class="panel sgroup"><div class="panel-head"><span class="title">Sistema</span><span class="meta">${h.status === "ok" ? "tudo certo" : "atenção"}</span></div><div class="panel-body">
    ${row("Banco de dados", h.error ? `<span style="color:var(--red)">${esc(h.error)}</span>` : `pgvector ${esc(db.pgvector || "—")} · schema v${esc(db.schema_version || "—")}`, "")}
    ${row("Coleta", `origem <b>${esc(h.collector)}</b> · ${h.scheduler.mode === "scheduler" ? `a cada ${Math.round(h.scheduler.interval_seconds / 60)} min · próxima ${h.scheduler.next_run_at ? fmtDate(h.scheduler.next_run_at) : "—"}` : "sob demanda"}`, "")}
    ${row("Embeddings (busca semântica)", h.embeddings === "desativado" ? "desativado — o assistente usa busca por palavras nos materiais" : esc(h.embeddings), "")}
    ${row("Assistente", st.ready ? `${esc(st.provider.label)} · ${esc(st.model)}` : esc(st.reason || "não configurado"), st.ready ? plogo(st.provider) : "")}
  </div></section>`;
}

// =================================================================== Assistente (chat)

const isChatOpen = () => $("#chat").classList.contains("open");

function toggleChat(open = !isChatOpen()) {
  $("#chat").classList.toggle("open", open);
  $("#chat").setAttribute("aria-hidden", String(!open));
  $("#agent-toggle").classList.toggle("on", open);
  if (open) {
    loadAgentMeta().then(() => { fillScope(); renderChat(); }).catch((err) => toast(`Erro: ${err.message}`));
    setTimeout(() => $("#chat-input").focus(), 120);
  }
}

function updateChatHeader() {
  const st = AG.status;
  const chip = $("#chat-model");
  if (!chip || !st) return;
  chip.innerHTML = st.provider ? `${plogo(st.provider)}<span>${esc(st.provider.label)} · ${esc(st.model_label)}</span>` : `${ic("gear")}<span>Configurar</span>`;
  $("#chat-title").innerHTML = `${ic("sparkle")}<span>Assistente</span>`;
}

function fillScope() {
  const sel = $("#chat-scope");
  const current = sel.value;
  const courses = state.academic?.courses?.length
    ? state.academic.courses.map((c) => [c.course_id, c.name])
    : state.courses.map((c) => [c.id, c.name]);
  sel.innerHTML = `<option value="">Todas as disciplinas</option>${courses.map(([id, n]) => `<option value="${id}">${esc(shortCourse(n))}</option>`).join("")}`;
  sel.value = current;
}

function citeLinks(html, sources) {
  if (!sources || !sources.length) return html;
  return html.replace(/\[(\d{1,2})\]/g, (m, n) => (Number(n) >= 1 && Number(n) <= sources.length ? `<sup class="cite" data-src="${n}" title="${esc(sources[n - 1].title)}">${n}</sup>` : m));
}

function fmtDuration(ms) {
  const s = Math.max(1, Math.round(ms / 1000));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`;
}

function aiMessageHtml(m, i) {
  const p = providerById(m.provider) || (m.icon ? { icon: m.icon, mono: m.mono } : null);
  const label = m.provider_label || p?.label || "Assistente";
  const tokens = m.usage && m.usage.output_tokens ? ` <span class="dotsep"></span> ${m.usage.input_tokens + m.usage.output_tokens} tokens` : "";
  const worked = m.streaming ? "" : m.duration_ms ? `<div class="worked">Trabalhou por ${fmtDuration(m.duration_ms)}${tokens}</div>` : "";
  const body = m.content ? `<div class="md ${m.streaming ? "caret" : ""}">${citeLinks(renderMarkdown(m.content), m.sources)}</div>`
    : m.streaming ? '<div class="typing"><i></i><i></i><i></i><span style="margin-left:6px">Pensando…</span></div>' : "";
  const err = m.error ? `<div class="err">${esc(m.error)} ${/Configura|chave|provedor|modelo/i.test(m.error) ? '<a href="#/settings?tab=assistant" data-chat-settings>Abrir configurações</a>' : ""}</div>` : "";
  const srcs = !m.streaming && m.sources && m.sources.length
    ? `<div class="sources">${m.sources.map((s) => `<button type="button" class="src" data-src-item="${s.item_id}" title="${esc(s.course)} › ${esc(s.title)} · ${esc(s.locator)}"><b>${s.n}</b><span>${esc(shortCourse(s.course))} › ${esc(s.title)}${s.locator ? ` · ${esc(s.locator)}` : ""}</span>${s.date ? `<i class="dt">${esc(s.date)}</i>` : ""}</button>`).join("")}</div>`
    : "";
  return `<div class="msg-ai" data-msg="${i}">
    <div class="who">${plogo(p)}<span>${esc(label)}</span><span class="model">${esc(modelLabel(m.model))}</span></div>
    ${m.focus ? `<div class="focus">${ic("calendar")}<span>${esc(m.focus)}</span></div>` : ""}${worked}${body}${m.note ? `<div class="note">${esc(m.note)}</div>` : ""}${err}${srcs}</div>`;
}

function renderChat() {
  const body = $("#chat-body");
  const st = AG.status;
  if (!AG.messages.length) {
    const p = st?.provider;
    body.innerHTML = `<div class="chat-empty">
      <div class="big">${p ? plogo(p) : ic("sparkle")}</div>
      <h3>${st && st.ready ? "Como posso ajudar nos estudos?" : "Configure o assistente"}</h3>
      <p>${st && st.ready ? `Respondo com base nos seus materiais do Moodle e no painel acadêmico, citando as fontes. Usando <b>${esc(p.label)} · ${esc(st.model_label)}</b>.`
        : `${esc(st?.reason || "Escolha um provedor")} — Claude, ChatGPT, Gemini, DeepSeek, Kimi, Qwen, Grok e outros.`}</p>
      ${st && st.ready ? `<div class="suggest">${SUGGESTIONS.map((s) => `<button type="button" data-suggest>${esc(s)}</button>`).join("")}</div>`
        : '<a class="btn btn-primary" href="#/settings?tab=assistant" data-chat-settings>Abrir configurações</a>'}
    </div>`;
  } else {
    body.innerHTML = AG.messages.map((m, i) => (m.role === "user" ? `<div class="msg-user">${esc(m.content)}</div>` : aiMessageHtml(m, i))).join("");
    [...body.children].slice(AG.shown || 0).forEach((el) => el.classList.add("new")); // só as mensagens novas animam
  }
  AG.shown = AG.messages.length;
  body.scrollTop = body.scrollHeight;
  syncComposer();
}

function patchMessage(i) {
  const el = $(`#chat-body [data-msg="${i}"]`);
  if (!el) return renderChat();
  const body = $("#chat-body");
  const stick = body.scrollHeight - body.scrollTop - body.clientHeight < 80;
  el.outerHTML = aiMessageHtml(AG.messages[i], i);
  if (stick) body.scrollTop = body.scrollHeight;
}

function syncComposer() {
  const btn = $("#chat-send");
  const busy = !!AG.abort;
  btn.classList.toggle("stop", busy);
  btn.innerHTML = ic(busy ? "stop" : "arrow-up");
  btn.title = busy ? "Parar" : "Enviar (Enter)";
  btn.disabled = !busy && !$("#chat-input").value.trim();
}

async function sendChat(text) {
  text = text.trim();
  if (!text || AG.abort) return;
  const input = $("#chat-input");
  input.value = "";
  autosize();
  AG.historyOpen = false;
  $("#chat-history").classList.remove("open");
  const st = AG.status;
  AG.messages.push({ role: "user", content: text });
  const ai = { role: "assistant", content: "", streaming: true, provider: st?.provider?.id, model: st?.model, sources: [] };
  AG.messages.push(ai);
  const idx = AG.messages.length - 1;
  AG.abort = new AbortController();
  renderChat();
  let frame = 0;
  const schedule = () => { if (!frame) frame = requestAnimationFrame(() => { frame = 0; patchMessage(idx); }); };
  try {
    const scope = $("#chat-scope").value;
    const res = await fetch("/api/agent/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text, conversation_id: AG.convId, course_id: scope ? Number(scope) : null }),
      signal: AG.abort.signal,
    });
    if (!res.ok || !res.body) {
      const b = await res.json().catch(() => ({}));
      throw new Error(typeof b.detail === "string" ? b.detail : `HTTP ${res.status}`);
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let cut;
      while ((cut = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, cut);
        buf = buf.slice(cut + 2);
        const line = chunk.split("\n").find((l) => l.startsWith("data:"));
        if (!line) continue;
        const ev = JSON.parse(line.slice(5));
        if (ev.type === "meta") {
          AG.convId = ev.conversation_id;
          Object.assign(ai, { provider: ev.provider, provider_label: ev.provider_label, icon: ev.icon, mono: ev.mono, model: ev.model, sources: ev.sources, focus: ev.focus });
        } else if (ev.type === "delta") {
          ai.content += ev.text;
        } else if (ev.type === "done") {
          Object.assign(ai, { model: ev.model, usage: ev.usage, duration_ms: ev.duration_ms, note: ev.note });
        } else if (ev.type === "error") {
          ai.error = ev.message;
          if (ev.conversation_id) AG.convId = ev.conversation_id;
        }
        schedule();
      }
    }
  } catch (err) {
    ai.error = err.name === "AbortError" ? "Interrompido." : err.message;
  } finally {
    ai.streaming = false;
    AG.abort = null;
    cancelAnimationFrame(frame);
    patchMessage(idx);
    syncComposer();
  }
}

async function toggleHistory() {
  const box = $("#chat-history");
  AG.historyOpen = !AG.historyOpen;
  box.classList.toggle("open", AG.historyOpen);
  if (!AG.historyOpen) return;
  const list = await api("/api/agent/conversations");
  box.innerHTML = list.length
    ? list.map((c) => `<a href="#" data-conv="${c.id}" class="${c.id === AG.convId ? "on" : ""}">${ic("sparkle")}<span class="nm">${esc(c.title)}</span><span class="when">${age(c.updated_at)}</span><span class="del" data-conv-del="${c.id}" title="Apagar">${ic("x")}</span></a>`).join("")
    : '<div class="empty">Nenhuma conversa ainda.</div>';
}

async function openConversation(id) {
  const r = await api(`/api/agent/conversations/${id}`);
  AG.convId = id;
  AG.shown = 0;
  AG.messages = r.messages.map((m) => (m.role === "user" ? { role: "user", content: m.content } : { ...m }));
  AG.historyOpen = false;
  $("#chat-history").classList.remove("open");
  if (r.conversation.course_id) $("#chat-scope").value = String(r.conversation.course_id);
  renderChat();
}

function newChat() {
  if (AG.abort) AG.abort.abort();
  AG.convId = null;
  AG.messages = [];
  AG.shown = 0;
  $("#chat-scope").value = "";
  renderChat();
  $("#chat-input").focus();
}

function autosize() {
  const t = $("#chat-input");
  t.style.height = "auto";
  t.style.height = `${Math.min(t.scrollHeight, 180)}px`;
}

function initAgent() {
  const mac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
  const kbd = $("#agent-toggle kbd");
  if (kbd) kbd.textContent = mac ? "⌘J" : "Ctrl J";
  $("#agent-toggle").addEventListener("click", () => toggleChat());
  $("#chat-close").addEventListener("click", () => toggleChat(false));
  $("#chat-new").addEventListener("click", newChat);
  $("#chat-history-btn").addEventListener("click", () => toggleHistory().catch((err) => toast(`Erro: ${err.message}`)));
  $("#chat-model").addEventListener("click", () => { go("settings", new URLSearchParams({ tab: "assistant" })); });
  const input = $("#chat-input");
  input.addEventListener("input", () => { autosize(); syncComposer(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); sendChat(input.value); }
  });
  $("#chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    if (AG.abort) AG.abort.abort();
    else sendChat(input.value);
  });
  $("#chat").addEventListener("click", async (e) => {
    const sug = e.target.closest("[data-suggest]");
    if (sug) return sendChat(sug.textContent);
    if (e.target.closest("[data-chat-settings]")) { if (window.innerWidth < 820) toggleChat(false); return; }
    const del = e.target.closest("[data-conv-del]");
    if (del) {
      e.preventDefault();
      e.stopPropagation();
      const id = Number(del.dataset.convDel);
      await api(`/api/agent/conversations/${id}`, { method: "DELETE" }).catch(() => {});
      if (id === AG.convId) newChat();
      AG.historyOpen = false;
      return toggleHistory();
    }
    const conv = e.target.closest("[data-conv]");
    if (conv) { e.preventDefault(); return openConversation(Number(conv.dataset.conv)).catch((err) => toast(`Erro: ${err.message}`)); }
    const cite = e.target.closest("[data-src],[data-src-item]");
    if (cite) {
      let item = cite.dataset.srcItem;
      if (!item) {
        const msg = AG.messages[Number(cite.closest("[data-msg]").dataset.msg)];
        item = msg.sources[Number(cite.dataset.src) - 1]?.item_id;
      }
      if (item) openDrawer(Number(item));
    }
  });
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "j") { e.preventDefault(); toggleChat(); }
  });
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    let pref = null;
    try { pref = localStorage.getItem("mt-theme"); } catch {}
    if (!pref) setTheme("system");
  });
  loadAgentMeta().catch(() => {});
}
