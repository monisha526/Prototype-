/* BriefReady v2.1 — Plain JS Frontend (no React, no API keys in client code) */

const $ = (id) => document.getElementById(id);

let currentAnalysis = null;
let currentUser = null;
let presets = [];

function getApiToken() {
  return sessionStorage.getItem("briefready_api_token") || "";
}

function getSessionToken() {
  return localStorage.getItem("briefready_session_token") || "";
}

function setSessionToken(tok) {
  if (tok) localStorage.setItem("briefready_session_token", tok);
  else localStorage.removeItem("briefready_session_token");
}

function getLastRole() {
  return localStorage.getItem("briefready_last_role") || "user";
}

function setLastRole(role) {
  if (role) localStorage.setItem("briefready_last_role", role);
  else localStorage.removeItem("briefready_last_role");
}

function authHeaders(extra = {}) {
  const headers = { ...extra };
  const apiToken = getApiToken();
  if (apiToken) headers.Authorization = `Bearer ${apiToken}`;
  const sessionToken = getSessionToken();
  if (sessionToken) headers["X-Session-Token"] = sessionToken;
  return headers;
}

function handleAuthFailure(message, { openModal = true } = {}) {
  const msg = String(message || "Your session has expired. Please sign in again.");
  if (msg.toLowerCase().includes("bearer")) {
    $("authBar")?.classList.remove("hidden");
    return;
  }
  setSessionToken("");
  if (typeof applyUserRoleUI === "function" && currentUser) {
    applyUserRoleUI(null);
  }
  if ($("authError")) $("authError").textContent = msg;
  if (openModal) $("loginModal")?.classList.remove("hidden");
}
window.handleAuthFailure = handleAuthFailure;

async function apiFetch(url, options = {}) {
  const opts = {
    ...options,
    credentials: "include",
    headers: authHeaders(options.headers || {}),
  };
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (res.status === 401) {
    const detail = data.detail || "Unauthorized — please sign in to continue.";
    handleAuthFailure(detail, { openModal: true });
    throw new Error(detail);
  }
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status}).`);
  }
  return data;
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function safeUrl(raw) {
  const s = String(raw ?? "").trim();
  if (!s) return "";
  if (s.startsWith("/api/files/") || s.startsWith("/static/")) return s;
  try {
    const parsed = new URL(s, window.location.origin);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") return parsed.href;
  } catch (_) {}
  return "";
}

async function downloadAuthenticatedFile(url, fallbackName = "download") {
  const cleanUrl = safeUrl(url);
  if (!cleanUrl) {
    alert("Invalid file link blocked for security.");
    return;
  }
  try {
    const res = await fetch(cleanUrl, { credentials: "include", headers: authHeaders() });
    if (res.status === 401) {
      const err = await res.json().catch(() => ({}));
      const msg = err.detail || "Please sign in to download this file.";
      handleAuthFailure(msg, { openModal: true });
      throw new Error(msg);
    }
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || `Download failed (HTTP ${res.status})`);
    }
    const blob = await res.blob();
    const objUrl = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = objUrl;
    a.download = String(fallbackName || "download").replace(/[\/\\]+/g, "_");
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(objUrl), 5000);
  } catch (err) {
    alert(err.message);
  }
}

function copyText(text, btn, defaultLabel) {
  const done = () => {
    btn.textContent = "✓ Copied";
    setTimeout(() => (btn.textContent = defaultLabel), 1500);
  };
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(done).catch(() => fallbackCopy(text, done));
  } else {
    fallbackCopy(text, done);
  }
}

function fallbackCopy(text, cb) {
  const ta = document.createElement("textarea");
  ta.value = text;
  document.body.appendChild(ta);
  ta.select();
  document.execCommand("copy");
  document.body.removeChild(ta);
  cb();
}

/* ---------- Navigation & Tabs ---------- */

function dashboardForRole(role) {
  if (role === "user") return "team_dash";
  if (role === "freelancer") return "freelancer_dash";
  if (role === "client") return "client_dash";
  if (role === "project_owner") return "owner_dash";
  if (role === "admin") return "admin_dash";
  return "marketplace";
}
window.dashboardForRole = dashboardForRole;

function showView(view) {
  const roleGuards = {
    team_dash: "user",
    freelancer_dash: "freelancer",
    client_dash: "client",
    owner_dash: "project_owner",
    admin_dash: "admin",
  };
  const requiredRole = roleGuards[view];
  if (requiredRole) {
    if (!currentUser || currentUser.role !== requiredRole) {
      const msg = window.BriefReadyI18n?.t("auth.err.roleDenied", "You do not have permission to open this dashboard.")
        || "You do not have permission to open this dashboard.";
      if (requiredRole === "admin") {
        openAdminLoginModal();
        if ($("adminAuthError")) $("adminAuthError").textContent = currentUser ? msg : "Administrator sign-in required.";
      } else {
        openLoginModal(requiredRole);
        if ($("authError")) $("authError").textContent = currentUser ? msg : "Please sign in with the matching account role.";
      }
      return false;
    }
  }
  if ((view === "history" || view === "workflow" || view === "messages") && !currentUser) {
    openLoginModal("user");
    if ($("authError")) $("authError").textContent = "Please sign in to access this workspace.";
    return false;
  }

  const views = {
    analyze: ["viewAnalyze", "navAnalyze"],
    workflow: ["viewWorkflow", "navWorkflow"],
    history: ["viewHistory", "navHistory"],
    marketplace: ["viewMarketplace", "navMarketplace"],
    team_dash: ["viewTeamDash", "navTeamDash"],
    freelancer_dash: ["viewFreelancerDash", "navFreelancerDash"],
    client_dash: ["viewClientDash", "navClientDash"],
    owner_dash: ["viewOwnerDash", "navOwnerDash"],
    messages: ["viewMessages", "navMessages"],
    admin_dash: ["viewAdminDash", "navAdminDash"],
  };
  Object.entries(views).forEach(([key, [vid, nid]]) => {
    $(vid)?.classList.toggle("hidden", view !== key);
    $(nid)?.classList.toggle("active", view === key);
  });
  if (view === "history") loadProjectHistory();
  if (view === "workflow") window.BriefReadyWorkflow?.load();
  if (view === "marketplace") window.BriefReadyMarketplace?.loadMarketplace();
  if (view === "team_dash") window.BriefReadyMarketplace?.loadTeamDashboard();
  if (view === "freelancer_dash") window.BriefReadyMarketplace?.loadFreelancerDashboard();
  if (view === "client_dash") window.BriefReadyMarketplace?.loadClientDashboard();
  if (view === "owner_dash") window.BriefReadyMarketplace?.loadOwnerDashboard();
  if (view === "messages") window.BriefReadyMarketplace?.loadConversations();
  if (view === "admin_dash") window.BriefReadyMarketplace?.loadAdminDashboard();
  closeMobileNav();
  return true;
}

function openMobileNav() {
  const sidebar = $("appSidebar");
  const backdrop = $("sidebarBackdrop");
  const btn = $("mobileMenuBtn");
  if (!sidebar) return;
  sidebar.classList.add("open");
  backdrop?.classList.add("open");
  backdrop?.setAttribute("aria-hidden", "false");
  btn?.setAttribute("aria-expanded", "true");
  document.body.classList.add("nav-drawer-open");
}

function closeMobileNav() {
  const sidebar = $("appSidebar");
  const backdrop = $("sidebarBackdrop");
  const btn = $("mobileMenuBtn");
  if (!sidebar) return;
  sidebar.classList.remove("open");
  backdrop?.classList.remove("open");
  backdrop?.setAttribute("aria-hidden", "true");
  btn?.setAttribute("aria-expanded", "false");
  document.body.classList.remove("nav-drawer-open");
}

$("mobileMenuBtn")?.addEventListener("click", () => {
  const isOpen = $("appSidebar")?.classList.contains("open");
  if (isOpen) closeMobileNav();
  else openMobileNav();
});
$("sidebarCloseBtn")?.addEventListener("click", closeMobileNav);
$("sidebarBackdrop")?.addEventListener("click", closeMobileNav);
$("mobileAiBtn")?.addEventListener("click", () => {
  closeMobileNav();
  $("aiFab")?.click();
});
$("mobileAccountBtn")?.addEventListener("click", () => {
  closeMobileNav();
  $("topbarAccountBtn")?.click();
});

function activateTab(tabId) {
  document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabId));
  document.querySelectorAll(".tab-pane").forEach((p) => p.classList.toggle("active", p.id === tabId));
}

$("navAnalyze").addEventListener("click", () => showView("analyze"));
$("navWorkflow")?.addEventListener("click", () => showView("workflow"));
$("navHistory").addEventListener("click", () => showView("history"));
$("navMarketplace")?.addEventListener("click", () => showView("marketplace"));
$("navTeamDash")?.addEventListener("click", () => showView("team_dash"));
$("navFreelancerDash")?.addEventListener("click", () => showView("freelancer_dash"));
$("navClientDash")?.addEventListener("click", () => showView("client_dash"));
$("navOwnerDash")?.addEventListener("click", () => showView("owner_dash"));
$("navMessages")?.addEventListener("click", () => showView("messages"));
$("navAdminDash")?.addEventListener("click", () => showView("admin_dash"));
$("navAssistant")?.addEventListener("click", closeMobileNav);
$("refreshHistoryBtn").addEventListener("click", loadProjectHistory);

document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => activateTab(btn.dataset.tab));
});

document.querySelectorAll("[data-jump-tab]").forEach((link) => {
  link.addEventListener("click", (e) => {
    showView("analyze");
    activateTab(link.dataset.jumpTab);
  });
});

$("saveTokenBtn").addEventListener("click", () => {
  const val = $("apiTokenInput").value.trim();
  sessionStorage.setItem("briefready_api_token", val);
  $("authStatus").textContent = val ? "Token saved in session." : "Token cleared.";
  initApp();
});

/* ---------- Startup: Health + Presets ---------- */

async function initApp() {
  let demoAccountsPromise = Promise.resolve();
  try {
    const resp = await fetch("/api/health");
    if (!resp.ok) throw new Error(`Health check returned ${resp.status}`);
    const h = await resp.json();
    if (h.auth_required) {
      $("authBar").classList.remove("hidden");
      if (getApiToken()) $("apiTokenInput").value = getApiToken();
    }
    const isLlm = Boolean(h.llm_configured);
    window.__briefreadyWsSupported = h.websocket_supported !== false;
    window.__briefreadyDbLabel = h.db_backend === "postgresql" ? "Neon PostgreSQL" : "SQLite";
    const dbBadge = $("historyDbBadge");
    if (dbBadge) {
      dbBadge.textContent = h.db_backend === "postgresql"
        ? "NEON POSTGRESQL PERSISTENCE"
        : "SQLITE PERSISTENCE";
    }
    demoAccountsPromise = loadDemoAccountsIfEnabled(Boolean(h.demo_mode));
    $("modeBanner").classList.toggle("llm", isLlm);
    $("modeDot").classList.toggle("warn", !isLlm);
    if (isLlm) {
      const modelSuffix = h.llm_model ? ` · ${h.llm_model}` : "";
      $("modeBannerTitle").textContent = `LLM-Assisted Mode (${h.llm_provider}${modelSuffix})`;
      $("modeBannerText").textContent = " — Verbatim quote verification always runs before confirming any requirement.";
      $("sidebarMode").textContent = `LLM: ${h.llm_provider}`;
    } else {
      $("modeBannerTitle").textContent = "Heuristic Fallback Mode";
      $("modeBannerText").textContent = " — Rule-based deterministic analysis (no LLM API key configured). Never presented as AI.";
      $("sidebarMode").textContent = "Fallback Mode";
    }
  } catch (e) {
    console.warn("Health check failed:", e);
  }

  const presetsPromise = fetch("/api/presets")
    .then((r) => {
      if (!r.ok) throw new Error(`Presets returned ${r.status}`);
      return r.json();
    })
    .then((data) => {
      presets = data;
      renderPresets();
    })
    .catch((e) => {
      console.warn("Preset load failed:", e);
    });

  await Promise.allSettled([demoAccountsPromise, presetsPromise]);
}

async function loadDemoAccountsIfEnabled(isDemo) {
  const box = $("demoCredsBox");
  const grid = $("demoCredGrid");
  const note = $("demoCredsNote");
  if (!box || !grid) return;
  if (!isDemo) {
    grid.innerHTML = "";
    if (note) {
      note.textContent = "Demo accounts are disabled on this server (set BRIEFREADY_DEMO_MODE=1 in environment variables to enable and seed User / Team, Freelancer, and Client demo accounts).";
    }
    box.classList.add("hidden");
    return;
  }
  try {
    const res = await fetch("/api/auth/demo-accounts");
    if (!res.ok) {
      grid.innerHTML = "";
      box.classList.add("hidden");
      return;
    }
    const rawDemos = await res.json();
    // Defense-in-depth: never render admin credentials even if an older backend returned them
    const demos = Array.isArray(rawDemos)
      ? rawDemos.filter((d) => d && d.role !== "admin" && d.email && d.password)
      : [];
    if (!demos.length) {
      grid.innerHTML = "";
      box.classList.add("hidden");
      return;
    }
    if (note) {
      note.textContent = "Click Autofill to populate the login form, or copy an account's email and password.";
    }
    grid.innerHTML = demos.map((d, idx) => `
      <div class="demo-cred-card" data-demo-idx="${idx}">
        <div class="demo-cred-info">
          <strong>${esc(d.label)}</strong>
          <div class="demo-cred-row">
            <span class="demo-cred-lbl">Email</span>
            <code class="demo-cred-email">${esc(d.email)}</code>
          </div>
          <div class="demo-cred-row">
            <span class="demo-cred-lbl">Password</span>
            <code class="demo-cred-pass">${esc(d.password)}</code>
          </div>
        </div>
        <div class="demo-cred-actions">
          <button class="btn-sm demo-autofill-btn" type="button" data-demo-idx="${idx}">Autofill</button>
          <button class="btn-sm demo-copy-email-btn" type="button" data-demo-idx="${idx}">Copy Email</button>
          <button class="btn-sm demo-copy-pass-btn" type="button" data-demo-idx="${idx}">Copy Password</button>
        </div>
      </div>
    `).join("");

    grid.querySelectorAll(".demo-autofill-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const d = demos[Number(btn.dataset.demoIdx)];
        if (!d) return;
        selectedAuthRole = d.role;
        selectedAuthMode = "login";
        syncLoginModalText();
        $("authEmail").value = d.email;
        $("authPassword").value = d.password;
        clearAuthErrors();
        btn.textContent = "✓ Filled";
        setTimeout(() => { btn.textContent = "Autofill"; }, 1200);
        $("authSubmitBtn")?.focus();
      });
    });
    grid.querySelectorAll(".demo-copy-email-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const d = demos[Number(btn.dataset.demoIdx)];
        if (d) copyText(d.email, btn, "Copy Email");
      });
    });
    grid.querySelectorAll(".demo-copy-pass-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const d = demos[Number(btn.dataset.demoIdx)];
        if (d) copyText(d.password, btn, "Copy Password");
      });
    });
    box.classList.remove("hidden");
  } catch (_) {
    grid.innerHTML = "";
    box.classList.add("hidden");
  }
}

function renderPresets() {
  $("presetGrid").innerHTML = presets.map((p) => `
    <button type="button" class="preset-card" data-preset="${esc(p.id)}">
      <span class="p-title">${esc(p.title)}</span>
      <span class="p-meta">${esc(p.language)} · ${esc(p.category)}</span>
    </button>
  `).join("");
  document.querySelectorAll(".preset-card").forEach((el) => {
    el.addEventListener("click", () => {
      const found = presets.find((p) => p.id === el.dataset.preset);
      if (!found) return;
      $("projectName").value = found.project_name;
      $("requestText").value = found.text;
      $("error").textContent = "";
      $("fileName").textContent = `Preset: ${found.title}`;
    });
  });
}

/* ---------- Upload & Analyze ---------- */

$("clearBtn").addEventListener("click", () => {
  $("requestText").value = "";
  $("fileName").textContent = "";
  $("error").textContent = "";
  $("fileInput").value = "";
});

$("fileInput").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  $("fileName").textContent = `Reading ${file.name}…`;
  $("error").textContent = "";
  const fd = new FormData();
  fd.append("file", file);
  try {
    const result = await apiFetch("/api/extract", { method: "POST", body: fd });
    $("requestText").value = result.text;
    $("fileName").textContent = `Loaded ${result.filename} (${result.file_type.toUpperCase()}, ${result.char_count} chars)`;
  } catch (err) {
    $("fileName").textContent = "";
    $("error").textContent = err.message;
  }
});

async function runAnalysis() {
  const text = $("requestText").value.trim();
  $("error").textContent = "";
  $("llmWarningBanner").classList.add("hidden");
  if (text.length < 20) {
    const msg = "Please enter a client request with at least 20 characters.";
    $("error").textContent = msg;
    return { ok: false, error: msg };
  }
  const btn = $("analyseBtn");
  btn.disabled = true;
  btn.textContent = "Analysing…";
  try {
    const data = await apiFetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text,
        project_name: $("projectName").value.trim() || "Untitled project",
        save_project: $("saveToHistory").checked,
      }),
    });
    currentAnalysis = data;
    renderAnalysis(data, []);
    if (data.project_id) {
      loadBriefVersions(data.project_id);
      updateShareClientBar(data.project_id, "");
    } else {
      updateShareClientBar(null, "");
    }
    window.BriefReadyAI?.refreshContext();
    $("results").classList.remove("hidden");
    $("results").scrollIntoView({ behavior: "smooth", block: "start" });
    return { ok: true, data };
  } catch (err) {
    $("error").textContent = err.message;
    return { ok: false, error: err.message };
  } finally {
    btn.disabled = false;
    btn.innerHTML = 'Analyse request <span>→</span>';
  }
}

$("analyseBtn").addEventListener("click", () => { runAnalysis(); });

/* ---------- Render All 17 Features ---------- */

function renderSourceHighlights(sourceText, highlights) {
  if (!highlights || !highlights.length) {
    return esc(sourceText);
  }
  const sorted = [...highlights].sort((a, b) => a.start - b.start);
  let cursor = 0;
  let html = "";
  for (const h of sorted) {
    if (h.start < cursor || h.end > sourceText.length || h.end <= h.start) continue;
    html += esc(sourceText.slice(cursor, h.start));
    const tip = `${h.requirement_item} [${h.label.toUpperCase()}] — ${h.note || ""}`;
    html += `<mark class="hl hl-${esc(h.label)}" title="${esc(tip)}">${esc(sourceText.slice(h.start, h.end))}</mark>`;
    cursor = h.end;
  }
  html += esc(sourceText.slice(cursor));
  return html;
}

function updateReadinessUI(r) {
  $("score").textContent = `${r.score}%`;
  $("progress").style.width = `${r.score}%`;
  $("scoreBreakdownText").textContent =
    `Answered: ${r.answered_questions} · Open Qs: ${r.open_questions} · Conflict penalty: -${r.conflict_penalty} · Open-Q penalty: -${r.open_question_penalty}`;
  $("formulaNote").textContent = r.formula_note;
  $("confirmedCount").textContent = r.confirmed_count;
  $("unclearCount").textContent = r.unclear_count;
  $("conflictCount").textContent = r.conflict_count;
  $("missingCount").textContent = r.missing_count;
}

function renderAnalysis(d, briefVersions = []) {
  $("resultTitle").textContent = `${d.project_name} — analysis`;
  $("langBadge").textContent = `${d.language.name.toUpperCase()} (${d.language.code})`;
  $("resultSubtitle").textContent = d.analysis_mode_label;
  $("contraCount").textContent = d.contradictions.length;

  if (d.llm_warning) {
    $("llmWarningBanner").textContent = `⚠ ${d.llm_warning}`;
    $("llmWarningBanner").classList.remove("hidden");
  } else {
    $("llmWarningBanner").classList.add("hidden");
  }

  updateReadinessUI(d.readiness);

  // Feature 5: Source Highlights
  $("sourceHighlights").innerHTML = renderSourceHighlights(d.source_text, d.highlights);

  const excludedList = d.excluded_requirements || [];
  if ($("excludedCount")) $("excludedCount").textContent = excludedList.length;

  // Feature 4: Evidence-based Requirements + Explicit Exclusions
  const groups = [
    ["Confirmed", d.confirmed, "confirmed"],
    ["Conflict", d.conflict, "conflict"],
    ["Unclear", d.unclear, "unclear"],
    ["Missing", d.missing, "missing"],
  ];
  let reqHtml = groups.map(([title, items, cls]) => {
    if (!items.length) return "";
    return `<div class="eyebrow" style="margin:12px 0 6px">${title.toUpperCase()} (${items.length})</div>` +
      items.map((x) => `
        <div class="panel-item">
          <div class="item-top">
            <span class="item-name">${esc(x.item)}</span>
            <span class="status ${cls}">${title.toUpperCase()}</span>
          </div>
          ${x.evidence_quote ? `<div class="item-evidence">“${esc(x.evidence_quote)}” <span class="muted">(${x.verified_quote ? `verified · chars ${x.start_offset}–${x.end_offset}` : "unverified"})</span></div>` : ""}
          <div class="item-reason">${esc(x.reason)}</div>
          <div class="item-clarify">→ ${esc(x.clarification_needed)}</div>
        </div>
      `).join("");
  }).join("");

  if (excludedList.length) {
    reqHtml += `<div class="eyebrow" style="margin:14px 0 6px;color:#7dd3fc">EXPLICITLY EXCLUDED / OUT OF SCOPE (${excludedList.length})</div>` +
      excludedList.map((ex) => `
        <div class="panel-item">
          <div class="item-top">
            <span class="item-name">${esc(ex.item)}</span>
            <span class="status excluded">EXCLUDED</span>
          </div>
          ${ex.evidence_quote ? `<div class="item-evidence" style="border-left-color:#38bdf8">“${esc(ex.evidence_quote)}”</div>` : ""}
          <div class="item-reason">${esc(ex.reason)}</div>
        </div>
      `).join("");
  }
  $("requirementLists").innerHTML = reqHtml || '<p class="muted small">No requirements found.</p>';

  // Feature 3: Client Intent Decoder
  $("intentDecoder").innerHTML = `
    <div class="notice">${esc(d.intent.interpretation_warning)}</div>
    <div class="panel-item">
      <div class="eyebrow">LIKELY GOAL</div>
      <p style="margin:5px 0 0;font-size:13px">${esc(d.intent.likely_goal)}</p>
    </div>
    ${d.intent.client_references.length ? `
      <div class="panel-item">
        <div class="eyebrow">REFERENCE PRODUCTS MENTIONED</div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:6px">
          ${d.intent.client_references.map((r) => `<span class="tag warn">${esc(r)}</span>`).join("")}
        </div>
      </div>` : ""}
    <div class="panel-item">
      <div class="eyebrow">NOT ACTUALLY SPECIFIED</div>
      <ul style="margin:6px 0 0;padding-left:18px;font-size:12px;color:#c8c0d3">
        ${d.intent.unspecified_details.map((u) => `<li style="margin-bottom:4px">${esc(u)}</li>`).join("")}
      </ul>
    </div>
  `;

  // Feature 6: Contradictions & Dependencies
  $("contradictionList").innerHTML = d.contradictions.length
    ? d.contradictions.map((c) => `
      <div class="panel-item">
        <div class="item-top"><span class="item-name">${esc(c.title)}</span><span class="status ${esc(c.severity)}">${esc(String(c.severity || "").toUpperCase())}</span></div>
        <div class="item-reason">${esc(c.detail)}</div>
        <div class="item-clarify">Resolution: ${esc(c.resolution_needed)}</div>
      </div>`).join("")
    : '<p class="muted small">No major contradictions detected.</p>';

  $("dependencyList").innerHTML = d.dependencies.length
    ? d.dependencies.map((dep) => `
      <div class="panel-item">
        <div class="item-top"><span class="item-name">${esc(dep.requirement)} → ${esc(dep.suggested_dependency)}</span><span class="status ai_suggested">SUGGESTION</span></div>
        <div class="item-reason">${esc(dep.reason)}</div>
        <div class="small muted">${esc(dep.status_label)}</div>
      </div>`).join("")
    : '<p class="muted small">No extra dependency suggestions.</p>';

  // Feature 7: Tone Meter
  $("toneBadge").textContent = `${d.tone_meter.overall_risk_level.toUpperCase()} (${d.tone_meter.risk_score}/100)`;
  $("toneMeterBar").style.width = `${Math.max(8, d.tone_meter.risk_score)}%`;
  $("toneSignals").innerHTML = d.tone_meter.signals.length
    ? d.tone_meter.signals.map((s) => `
      <div class="panel-item">
        <div class="item-top"><span class="item-name">${esc(s.category)} — ${esc(s.signal)}</span><span class="status ${esc(s.level)}">${esc(String(s.level || "").toUpperCase())}</span></div>
        <div class="item-reason">${esc(s.collaboration_note)}</div>
        <div class="item-clarify">Suggested approach: ${esc(s.suggested_approach)}</div>
      </div>`).join("")
    : '<p class="muted small">No high-pressure or open-ended collaboration risk signals detected.</p>';

  // Feature 8: Scope Creep
  $("scopeCreepList").innerHTML = d.scope_creep_risks.length
    ? d.scope_creep_risks.map((sc) => `
      <div class="panel-item">
        <div class="item-top"><span class="item-name">${esc(sc.title)}</span><span class="status ${esc(sc.level)}">${esc(String(sc.level || "").toUpperCase())}</span></div>
        <div class="small muted">Trigger: ${esc(sc.trigger_gap)}</div>
        <div class="item-reason">${esc(sc.impact)}</div>
        <div class="item-clarify">Mitigation: ${esc(sc.mitigation)}</div>
      </div>`).join("")
    : '<p class="muted small">No major scope-creep gaps flagged.</p>';

  // Feature 16: What Could Go Wrong?
  $("failureScenariosList").innerHTML = d.failure_scenarios.map((fs) => `
    <div class="panel-item">
      <div class="item-top"><span class="item-name">${esc(fs.title)}</span><span class="status ${esc(fs.likelihood)}">${esc(String(fs.likelihood || "").toUpperCase())}</span></div>
      <div class="item-reason"><strong>Possible cause:</strong> ${esc(fs.cause)}</div>
      <div class="item-reason"><strong>Potential impact:</strong> ${esc(fs.impact)}</div>
      <div class="item-clarify"><strong>Preventive action:</strong> ${esc(fs.preventive_action)}</div>
    </div>`).join("");

  // Feature 9: Guardrail Clauses
  $("guardrailList").innerHTML = d.guardrail_clauses.map((gc) => `
    <div class="panel-item">
      <div class="item-top">
        <span class="item-name">${esc(gc.title)} <span class="muted small">(${esc(gc.linked_gap)})</span></span>
        <button class="btn-sm copy-clause-btn" type="button" data-clause="${esc(gc.clause_text)}">Copy clause</button>
      </div>
      <div class="item-reason" style="color:#e7e0f5">${esc(gc.clause_text)}</div>
    </div>`).join("");
  document.querySelectorAll(".copy-clause-btn").forEach((b) => {
    b.addEventListener("click", () => copyText(b.dataset.clause, b, "Copy clause"));
  });

  // Feature 10: Budget & Hidden Effort
  const b = d.budget_effort;
  $("budgetSummary").innerHTML = `
    <div class="kv-tile"><small>BUDGET AMOUNT</small><strong>${esc(b.amount)}</strong></div>
    <div class="kv-tile"><small>CURRENCY</small><strong>${esc(b.currency)}</strong></div>
    <div class="kv-tile"><small>ADVANCE</small><strong>${esc(b.advance)}</strong></div>
    <div class="kv-tile"><small>DEADLINE</small><strong>${esc(b.deadline)}</strong></div>
  `;
  $("budgetMilestones").innerHTML = b.milestones.map((m) =>
    `<div class="small muted"><strong>${esc(m.label)}:</strong> ${esc(m.detail)}</div>`
  ).join("");
  $("effortDrivers").innerHTML = b.effort_drivers.map((e) => `<li style="margin-bottom:5px">${esc(e)}</li>`).join("");
  $("budgetNote").textContent = b.budget_note;

  // Feature 11: Integrations
  $("integrationList").innerHTML = d.integrations.length
    ? d.integrations.map((i) => `
      <div class="panel-item">
        <div class="item-top">
          <span class="item-name">${esc(i.name)} <span class="muted small">· ${esc(i.category)}</span></span>
          <span class="status ${esc(i.source)}">${i.source === "client_stated" ? "CLIENT STATED" : "AI SUGGESTED"}</span>
        </div>
        <div class="item-reason">${esc(i.reason)}</div>
        <div class="item-clarify">${esc(i.details_to_confirm)}</div>
      </div>`).join("")
    : '<p class="muted small">No third-party integrations detected.</p>';

  // Feature 2: Multilingual details
  $("languageDetectedTag").textContent = `${d.language.name} · ${Math.round(d.language.confidence * 100)}%`;
  $("languageDetails").innerHTML = `Script: <strong>${esc(d.language.script_detected)}</strong> · Reply language: <strong>${esc(d.language.reply_language)}</strong> — ${esc(d.language.note)}`;

  // Features 14 & 15: Prioritised Questions + Decision Tracker
  renderQuestionTracker(d);

  // Feature 14: Reply Pack
  $("waLang").textContent = d.reply_pack.language;
  $("emLang").textContent = d.reply_pack.language;
  $("emSubject").textContent = d.reply_pack.email_subject;
  $("waDraft").value = d.reply_pack.whatsapp_draft;
  $("emDraft").value = d.reply_pack.email_draft;

  // Feature 12: Optional Recommendations
  renderRecommendations(d);

  // Feature 13: Expectation Simulator
  $("expectationList").innerHTML = d.expectations.map((ex) => `
    <div class="panel-item">
      <div class="item-top">
        <span class="item-name">${esc(ex.title)}</span>
        <span class="tag">${esc(ex.dimension.toUpperCase())}</span>
      </div>
      <div class="item-reason"><strong>Current state:</strong> ${esc(ex.current_state)}</div>
      <div class="item-reason"><strong>Misalignment risk:</strong> ${esc(ex.gap_risk)}</div>
      <div class="item-clarify"><strong>Confirm assumption:</strong> ${esc(ex.aligned_assumption_to_confirm)}</div>
    </div>`).join("");

  // Feature 17: Brief Output
  $("briefOutput").value = d.brief;
  updateBriefCharCount();
  $("briefMsg").textContent = "";
  renderBriefVersions(briefVersions);
  $("compareResults").classList.add("hidden");
  $("compareSummary").textContent = "";
}

function updateBriefCharCount() {
  const el = $("briefCharCount");
  if (!el) return;
  const len = ($("briefOutput")?.value || "").length;
  el.textContent = `${len.toLocaleString()} chars`;
}
$("briefOutput")?.addEventListener("input", updateBriefCharCount);

function renderQuestionTracker(d) {
  $("questionTracker").innerHTML = d.questions.map((q) => `
    <div class="q-card" data-qid="${esc(q.id)}">
      <div class="item-top">
        <span class="item-name">${esc(q.topic)}</span>
        <div style="display:flex;gap:6px">
          <span class="status ${esc(q.priority)}">${esc(String(q.priority || "").toUpperCase())}</span>
          <span class="status ${esc(q.status)}" id="qstat-${esc(q.id)}">${esc(String(q.status || "").replace("_", " ").toUpperCase())}</span>
        </div>
      </div>
      <div style="font-size:13px;margin-top:6px;color:#f5f1ff">${esc(q.question)}</div>
      ${q.question_english && q.question_english !== q.question ? `<div class="small muted" style="margin-top:3px">EN: ${esc(q.question_english)}</div>` : ""}
      <div class="q-controls">
        <select class="q-status-sel" data-qid="${esc(q.id)}">
          <option value="pending" ${q.status === "pending" ? "selected" : ""}>pending</option>
          <option value="answered" ${q.status === "answered" ? "selected" : ""}>answered</option>
          <option value="needs_clarification" ${q.status === "needs_clarification" ? "selected" : ""}>needs_clarification</option>
        </select>
        <input class="q-reply-input" data-qid="${esc(q.id)}" value="${esc(q.client_reply || "")}" placeholder="Save client's reply here...">
        <button class="btn-sm q-save-btn" type="button" data-qid="${esc(q.id)}">Save &amp; Update</button>
      </div>
    </div>
  `).join("");

  document.querySelectorAll(".q-save-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const qid = btn.dataset.qid;
      const card = btn.closest(".q-card");
      const status = card.querySelector(".q-status-sel").value;
      const reply = card.querySelector(".q-reply-input").value.trim();

      const target = currentAnalysis.questions.find((x) => x.id === qid);
      if (target) {
        target.status = status;
        target.client_reply = reply;
      }

      const badge = $(`qstat-${qid}`);
      badge.className = `status ${status}`;
      badge.textContent = status.replace("_", " ").toUpperCase();

      btn.textContent = "Saving…";
      try {
        if (currentAnalysis.project_id) {
          const detail = await apiFetch(`/api/projects/${currentAnalysis.project_id}/decisions`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ question_id: qid, status, client_reply: reply }),
          });
          currentAnalysis = detail.analysis;
          updateReadinessUI(detail.analysis.readiness);
          $("briefMsg").textContent = "Question updated — click '↻ Sync Latest' in the Brief tab to refresh brief text.";
        } else {
          const r = await apiFetch("/api/readiness", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              requirements: currentAnalysis.requirements,
              contradictions_count: currentAnalysis.contradictions.length,
              questions: currentAnalysis.questions,
            }),
          });
          currentAnalysis.readiness = r;
          currentAnalysis.score = r.score;
          updateReadinessUI(r);
        }
        btn.textContent = "✓ Updated";
      } catch (err) {
        btn.textContent = "Error";
        $("error").textContent = err.message;
      }
      setTimeout(() => (btn.textContent = "Save & Update"), 1200);
    });
  });
}

function renderRecommendations(d) {
  $("recommendationList").innerHTML = d.recommendations.map((rec) => `
    <div class="panel-item" data-rec="${esc(rec.id)}">
      <div class="item-top">
        <span class="item-name">${esc(rec.title)} <span class="muted small">(${esc(rec.effort_hint)})</span></span>
        <span class="status ${esc(rec.decision)}">${esc(String(rec.decision || "").toUpperCase())}</span>
      </div>
      <div class="item-reason">${esc(rec.reason)}</div>
      <div style="display:flex;gap:6px;margin-top:8px;flex-wrap:wrap;align-items:center">
        <button class="btn-sm rec-btn ${rec.decision === "accept" ? "active-accept" : ""}" data-rec="${esc(rec.id)}" data-dec="accept" type="button">Accept</button>
        <button class="btn-sm rec-btn ${rec.decision === "discuss" ? "active-discuss" : ""}" data-rec="${esc(rec.id)}" data-dec="discuss" type="button">Discuss</button>
        <button class="btn-sm rec-btn ${rec.decision === "reject" ? "active-reject" : ""}" data-rec="${esc(rec.id)}" data-dec="reject" type="button">Reject</button>
        <span class="small muted">${esc(rec.separation_note)}</span>
      </div>
    </div>
  `).join("");

  document.querySelectorAll(".rec-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const recId = btn.dataset.rec;
      const decision = btn.dataset.dec;
      const target = currentAnalysis.recommendations.find((r) => r.id === recId);
      if (target) target.decision = decision;
      renderRecommendations(currentAnalysis);

      if (currentAnalysis.project_id) {
        try {
          const detail = await apiFetch(`/api/projects/${currentAnalysis.project_id}/recommendations`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ rec_id: recId, decision }),
          });
          currentAnalysis = detail.analysis;
        } catch (err) {
          console.warn("Could not persist recommendation decision:", err);
        }
      }
    });
  });
}

/* ---------- Brief Actions, PDF Export, Versions & Scope Diff ---------- */

function downloadTextFile(text, filename) {
  const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
  const a = document.createElement("a");
  const objUrl = URL.createObjectURL(blob);
  a.href = objUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(objUrl), 4000);
}
window.downloadTextFile = downloadTextFile;

async function exportBriefPdf(projectName, markdown, approvalStatus, subtitle = "") {
  const res = await fetch("/api/briefs/export-pdf", {
    method: "POST",
    credentials: "include",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({
      project_name: projectName || "BriefReady Project Brief",
      markdown,
      approval_status: approvalStatus || "Draft — Human Review Required",
      subtitle: subtitle || "Actionable & Traceable Project Brief",
    }),
  });
  if (res.status === 401) {
    handleAuthFailure("Please sign in to export PDF briefs.", { openModal: true });
    throw new Error("Please sign in to export PDF briefs.");
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || `PDF export failed (HTTP ${res.status})`);
  }
  const blob = await res.blob();
  const objUrl = URL.createObjectURL(blob);
  const slug = (projectName || "brief").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "brief";
  const a = document.createElement("a");
  a.href = objUrl;
  a.download = `${slug}-brief.pdf`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(objUrl), 5000);
}

$("copyWaBtn").addEventListener("click", () => copyText($("waDraft").value, $("copyWaBtn"), "Copy WhatsApp"));
$("copyEmailBtn").addEventListener("click", () => copyText(`Subject: ${$("emSubject").textContent}\n\n${$("emDraft").value}`, $("copyEmailBtn"), "Copy Email"));
$("copyBriefBtn").addEventListener("click", () => copyText($("briefOutput").value, $("copyBriefBtn"), "Copy Brief"));

$("syncBriefBtn")?.addEventListener("click", () => {
  if (!currentAnalysis || !currentAnalysis.brief) return;
  $("briefOutput").value = currentAnalysis.brief;
  updateBriefCharCount();
  $("briefMsg").textContent = "✓ Synced brief with latest requirements, exclusions, and clarification history.";
});

$("downloadTxtBtn").addEventListener("click", () => {
  const name = ($("projectName").value.trim() || "brief").toLowerCase().replace(/[^a-z0-9]+/g, "-");
  downloadTextFile($("briefOutput").value, `${name}-brief.txt`);
});

$("downloadPdfBtn")?.addEventListener("click", async () => {
  const btn = $("downloadPdfBtn");
  const content = $("briefOutput").value.trim();
  if (!content) return;
  const orig = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Generating PDF…";
  try {
    await exportBriefPdf(
      $("projectName").value.trim() || currentAnalysis?.project_name || "Project Brief",
      content,
      currentAnalysis?.approval_status || "Draft — Human Review Required",
      `Readiness: ${currentAnalysis?.score ?? 0}% · BriefReady v3.0`,
    );
    $("briefMsg").textContent = "✓ Exported styled PDF brief.";
  } catch (err) {
    $("briefMsg").textContent = err.message;
  } finally {
    btn.disabled = false;
    btn.textContent = orig;
  }
});

$("saveVersionBtn").addEventListener("click", async () => {
  if (!currentAnalysis || !currentAnalysis.project_id) {
    $("briefMsg").textContent = "Run with 'Save to Project History' checked to store version history.";
    return;
  }
  const content = $("briefOutput").value.trim();
  if (!content) return;
  const note = ($("versionNoteInput")?.value || "").trim() || "Edited in BriefReady UI";
  try {
    const saved = await apiFetch(`/api/projects/${currentAnalysis.project_id}/brief-versions`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content, note }),
    });
    if ($("versionNoteInput")) $("versionNoteInput").value = "";
    $("briefMsg").textContent = `✓ Saved brief version v${saved.version_number} to ${window.__briefreadyDbLabel || "database"}.`;
    loadBriefVersions(currentAnalysis.project_id);
  } catch (err) {
    $("briefMsg").textContent = err.message;
  }
});

async function loadBriefVersions(projectId) {
  try {
    const detail = await apiFetch(`/api/projects/${projectId}`);
    renderBriefVersions(detail.brief_versions);
  } catch (e) {
    console.warn("Could not load versions:", e);
  }
}

function renderBriefVersions(versions) {
  if (!versions || !versions.length) {
    $("versionHistory").innerHTML = '<p class="muted small">No saved versions yet.</p>';
    return;
  }
  $("versionHistory").innerHTML = versions.map((v) => `
    <div class="version-item">
      <div><strong>v${v.version_number}</strong> — ${esc(v.note)} <span class="muted small">(${esc(v.created_at)})</span></div>
      <div style="display:flex;gap:6px;flex-wrap:wrap">
        <button class="btn-sm load-ver-btn" type="button" data-content="${esc(v.content)}">Load</button>
        <button class="btn-sm txt-ver-btn" type="button" data-ver="${v.version_number}" data-content="${esc(v.content)}">TXT</button>
        <button class="btn-sm pdf-ver-btn" type="button" data-pid="${esc(v.project_id)}" data-vid="${v.id}" data-ver="${v.version_number}">PDF</button>
      </div>
    </div>
  `).join("");
  document.querySelectorAll(".load-ver-btn").forEach((b) => {
    b.addEventListener("click", () => {
      $("briefOutput").value = b.dataset.content;
      updateBriefCharCount();
      $("briefMsg").textContent = "Loaded selected version into editor.";
    });
  });
  document.querySelectorAll(".txt-ver-btn").forEach((b) => {
    b.addEventListener("click", () => {
      const slug = ($("projectName").value.trim() || "brief").toLowerCase().replace(/[^a-z0-9]+/g, "-");
      downloadTextFile(b.dataset.content, `${slug}-v${b.dataset.ver}.txt`);
    });
  });
  document.querySelectorAll(".pdf-ver-btn").forEach((b) => {
    b.addEventListener("click", () => {
      const slug = ($("projectName").value.trim() || "brief").toLowerCase().replace(/[^a-z0-9]+/g, "-");
      downloadAuthenticatedFile(
        `/api/projects/${encodeURIComponent(b.dataset.pid)}/brief-versions/${encodeURIComponent(b.dataset.vid)}/export-pdf`,
        `${slug}-v${b.dataset.ver}.pdf`,
      );
    });
  });
}

$("compareBtn").addEventListener("click", async () => {
  $("compareError").textContent = "";
  const newMsg = $("newMessageText").value.trim();
  if (!currentAnalysis) {
    $("compareError").textContent = "Run an initial analysis first.";
    return;
  }
  if (newMsg.length < 20) {
    $("compareError").textContent = "Enter at least 20 characters for the new client message.";
    return;
  }
  try {
    const res = await apiFetch("/api/compare", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        previous_text: currentAnalysis.source_text,
        new_text: newMsg,
        project_name: currentAnalysis.project_name,
      }),
    });
    $("compareSummary").textContent = `${res.summary} (Score: ${res.previous_score}% → ${res.new_score}%)`;
    const cols = [
      ["ADDED", res.added, "added"],
      ["CHANGED", res.changed, "changed"],
      ["REMOVED", res.removed, "removed"],
      ["UNCHANGED", res.unchanged, "unchanged"],
    ];
    $("compareResults").innerHTML = cols.map(([label, list, cls]) => `
      <div class="diff-col">
        <h4><span class="status ${cls}">${label} (${list.length})</span></h4>
        ${list.length ? list.map((x) => `
          <div class="panel-item">
            <strong style="font-size:12px">${esc(x.item)}</strong>
            <div class="small muted">${esc(x.note)}</div>
          </div>`).join("") : '<p class="small muted">None</p>'}
      </div>
    `).join("");
    $("compareResults").classList.remove("hidden");
  } catch (err) {
    $("compareError").textContent = err.message;
  }
});

/* ---------- SQLite Project History ---------- */

async function loadProjectHistory() {
  try {
    const list = await apiFetch("/api/projects");
    if (!list.length) {
      $("historyList").innerHTML = '<div class="panel"><p class="muted">No saved projects yet. Analyse a brief with "Save to Project History" checked.</p></div>';
      return;
    }
    $("historyList").innerHTML = list.map((p) => {
      const canDelete = !currentUser || currentUser.role !== "client" || p.owner_id === currentUser.id;
      const sharedBadge = currentUser && currentUser.role === "client" && p.owner_id !== currentUser.id
        ? ' · <span class="role-pill role-client">SHARED</span>'
        : (p.client_email ? ` · Shared w/ ${esc(p.client_email)}` : "");
      return `
      <div class="history-row">
        <div>
          <strong style="font-size:14px">${esc(p.project_name)}</strong>
          <div class="history-meta">
            ${esc(p.language_name)} · Score: <strong>${p.readiness_score}%</strong> · Mode: ${esc(p.analysis_mode)} ·
            ✓ ${p.confirmed_count} | ? ${p.unclear_count} | ! ${p.conflict_count} | ⊘ ${p.missing_count} ·
            Updated ${esc(p.updated_at)}${sharedBadge}
          </div>
        </div>
        <div class="history-actions">
          <button class="btn-sm open-proj-btn" data-id="${esc(p.id)}" type="button">Open</button>
          ${canDelete ? `<button class="btn-sm btn-danger del-proj-btn" data-id="${esc(p.id)}" type="button">Delete</button>` : ""}
        </div>
      </div>
    `;
    }).join("");

    document.querySelectorAll(".open-proj-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        try {
          const detail = await apiFetch(`/api/projects/${b.dataset.id}`);
          currentAnalysis = detail.analysis;
          $("projectName").value = detail.project_name;
          $("requestText").value = detail.source_text;
          showView("analyze");
          renderAnalysis(detail.analysis, detail.brief_versions);
          updateShareClientBar(detail.id, detail.client_email || "");
          window.BriefReadyAI?.refreshContext();
          $("results").classList.remove("hidden");
          $("results").scrollIntoView({ behavior: "smooth" });
        } catch (err) {
          alert(err.message);
        }
      });
    });

    document.querySelectorAll(".del-proj-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        if (!confirm("Delete this project and all related requirements, decisions, and brief versions?")) return;
        try {
          await apiFetch(`/api/projects/${b.dataset.id}`, { method: "DELETE" });
          loadProjectHistory();
        } catch (err) {
          alert(err.message);
        }
      });
    });
  } catch (err) {
    $("historyList").innerHTML = `<div class="panel"><p class="error">${esc(err.message)}</p></div>`;
  }
}

/* ---------- Individual User & Client Auth + Role Portal UI ---------- */

let selectedAuthRole = "user"; // "user" | "freelancer" | "client" | "project_owner"
let selectedAuthMode = "login"; // "login" | "register"

function _t(key, fallback) {
  return window.BriefReadyI18n?.t(key, fallback) || fallback;
}

function clearAuthErrors() {
  if ($("authError")) $("authError").textContent = "";
  ["authNameErr", "authEmailErr", "authPwdErr"].forEach((id) => {
    if ($(id)) $(id).textContent = "";
  });
  ["authFullName", "authEmail", "authPassword"].forEach((id) => {
    $(id)?.removeAttribute("aria-invalid");
  });
}

function setFieldError(inputId, errId, msg) {
  const inp = $(inputId);
  const err = $(errId);
  if (inp) inp.setAttribute("aria-invalid", "true");
  if (err) err.textContent = msg;
}

function setBtnLoading(btn, loading, loadingText, idleHtml) {
  if (!btn) return;
  btn.disabled = Boolean(loading);
  btn.classList.toggle("btn-loading", Boolean(loading));
  if (loading && loadingText) btn.textContent = loadingText;
  else if (!loading && idleHtml !== undefined) btn.innerHTML = idleHtml;
}

function _validEmail(email) {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(String(email || "").trim());
}

function updateShareClientBar(projectId, clientEmail) {
  const bar = $("shareClientBar");
  if (!bar) return;
  const isTeamOrAdmin = Boolean(
    currentUser && (currentUser.role === "user" || currentUser.role === "freelancer" || currentUser.role === "admin")
  );
  if (projectId && isTeamOrAdmin) {
    bar.classList.remove("hidden");
    $("assignClientEmail").value = clientEmail || "";
    $("assignClientStatus").textContent = clientEmail
      ? `Shared with ${clientEmail}`
      : "Not shared with a client yet.";
  } else {
    bar.classList.add("hidden");
  }
}

function getInitials(name) {
  const parts = String(name || "BR").trim().split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return (parts[0] || "BR").slice(0, 2).toUpperCase();
}

function applyUserRoleUI(user) {
  currentUser = user || null;
  const role = user ? user.role : null;
  const isUser = role === "user";
  const isFreelancer = role === "freelancer";
  const isClient = role === "client";
  const isOwner = role === "project_owner";
  const isAdmin = role === "admin";
  const isClientLike = isClient || isOwner;

  document.body.classList.toggle("role-is-client", isClientLike);
  $("clientPortalBanner")?.classList.toggle("hidden", !isClientLike);
  $("navTeamDash")?.classList.toggle("hidden", !isUser);
  $("navFreelancerDash")?.classList.toggle("hidden", !isFreelancer);
  $("navClientDash")?.classList.toggle("hidden", !isClient);
  $("navOwnerDash")?.classList.toggle("hidden", !isOwner);
  $("navAdminDash")?.classList.toggle("hidden", !isAdmin);

  if ($("accAvatar")) $("accAvatar").textContent = user ? getInitials(user.full_name) : "GU";
  if ($("topbarAccountBtn")) $("topbarAccountBtn").textContent = user ? getInitials(user.full_name) : "BR";
  if ($("mobileAccountBtn")) $("mobileAccountBtn").textContent = user ? getInitials(user.full_name) : "BR";
  if ($("accName")) $("accName").textContent = user ? user.full_name : "Guest Preview";

  const roleBadge = $("accRoleBadge");
  if (roleBadge) {
    if (!user) {
      roleBadge.textContent = "GUEST";
      roleBadge.className = "role-pill role-guest";
    } else if (isClient) {
      roleBadge.textContent = "CLIENT";
      roleBadge.className = "role-pill role-client";
    } else if (isOwner) {
      roleBadge.textContent = "PROJECT OWNER";
      roleBadge.className = "role-pill role-client";
    } else if (isAdmin) {
      roleBadge.textContent = "ADMIN";
      roleBadge.className = "role-pill role-user";
    } else if (isFreelancer) {
      roleBadge.textContent = "FREELANCER";
      roleBadge.className = "role-pill role-user";
    } else {
      roleBadge.textContent = "USER / TEAM";
      roleBadge.className = "role-pill role-user";
    }
  }

  $("openLoginBtn")?.classList.toggle("hidden", Boolean(user));
  $("logoutBtn")?.classList.toggle("hidden", !user);

  if ($("navAnalyzeLabel")) $("navAnalyzeLabel").textContent = isClientLike ? "Submit / Review Brief" : "New Analysis";
  if ($("navHistoryLabel")) $("navHistoryLabel").textContent = isClientLike ? "Shared Projects" : "Project History";
  if ($("historyTitle")) {
    $("historyTitle").innerHTML = isClientLike
      ? 'Shared <span class="gradient">Projects.</span>'
      : 'Project <span class="gradient">History.</span>';
  }
  if ($("historySub")) {
    $("historySub").textContent = isClientLike
      ? "Projects shared with your account (and briefs you created). Open any project to answer questions or review scope."
      : "Stored with parameterised SQL and cascade deletes across requirements, decisions, and brief versions.";
  }
  if ($("workspaceEyebrow")) {
    $("workspaceEyebrow").textContent = isOwner
      ? "PROJECT OWNER PORTAL / SCOPE CLARITY"
      : isClient
        ? "CLIENT PORTAL / SHARED CLARITY"
        : "WORKSPACE / 17-FEATURE INTELLIGENCE";
  }
  if ($("workspaceSub")) {
    $("workspaceSub").textContent = isClientLike
      ? "Review confirmed requirements, reply to open questions, and approve optional suggestions."
      : "Separate verbatim client evidence, interpretation, and optional suggestions before writing code.";
  }

  if (isClientLike) {
    const activeTab = document.querySelector(".tab-btn.active");
    if (activeTab && activeTab.dataset.tab === "tab-risks") {
      activateTab("tab-evidence");
    }
  }

  updateShareClientBar(currentAnalysis?.project_id || null, "");
  window.BriefReadyAI?.refreshContext();
  if (user) {
    window.BriefReadyWorkflow?.refreshBadge();
    window.BriefReadyMarketplace?.loadConversations();
  }
}

const ROLE_MODAL_META = {
  user: {
    label: "User / Team",
    loginTitle: "Sign in to User / Team Workspace",
    regTitle: "Create a User / Team Account",
    sub: "Analyze client briefs, track clarification history, and collaborate with your team.",
  },
  freelancer: {
    label: "Freelancer",
    loginTitle: "Sign in to Freelancer Hub",
    regTitle: "Create a Freelancer Account",
    sub: "Browse open projects, submit proposals, deliver milestones, and manage your portfolio.",
  },
  client: {
    label: "Client",
    loginTitle: "Sign in to Client Portal",
    regTitle: "Create a Client Account",
    sub: "Review shared briefs, answer clarification questions, hire talent, and approve deliverables.",
  },
  project_owner: {
    label: "Project Owner",
    loginTitle: "Sign in to Project Owner Portal",
    regTitle: "Create a Project Owner Account",
    sub: "Publish marketplace listings, compare proposals, manage workflows, and oversee milestones.",
  },
};

function syncLoginModalText() {
  const safeRole = ROLE_MODAL_META[selectedAuthRole] ? selectedAuthRole : "user";
  selectedAuthRole = safeRole;
  const meta = ROLE_MODAL_META[safeRole];
  const isReg = selectedAuthMode === "register";
  const isClientGroup = safeRole === "client" || safeRole === "project_owner";

  const userTab = $("roleTabUser");
  const clientTab = $("roleTabClient");
  if (userTab) {
    userTab.classList.toggle("active", !isClientGroup);
    userTab.setAttribute("aria-selected", !isClientGroup ? "true" : "false");
  }
  if (clientTab) {
    clientTab.classList.toggle("active", isClientGroup);
    clientTab.setAttribute("aria-selected", isClientGroup ? "true" : "false");
  }

  $("subroleGroupUser")?.classList.toggle("hidden", isClientGroup);
  $("subroleGroupClient")?.classList.toggle("hidden", !isClientGroup);

  const chipMap = {
    user: "subroleUserBtn",
    freelancer: "roleTabFreelancer",
    client: "subroleClientBtn",
    project_owner: "roleTabOwner",
  };
  Object.entries(chipMap).forEach(([r, id]) => {
    const el = $(id);
    if (!el) return;
    el.classList.toggle("active", r === safeRole);
    el.setAttribute("aria-pressed", r === safeRole ? "true" : "false");
  });

  $("authModeLogin")?.classList.toggle("active", !isReg);
  $("authModeRegister")?.classList.toggle("active", isReg);
  $("authModeRegister")?.classList.remove("hidden");
  $("authNameField")?.classList.toggle("hidden", !isReg);
  if ($("authPassword")) {
    $("authPassword").setAttribute("autocomplete", isReg ? "new-password" : "current-password");
  }
  if ($("loginModalTitle")) {
    $("loginModalTitle").textContent = isReg ? meta.regTitle : meta.loginTitle;
  }
  if ($("loginModalSub")) {
    $("loginModalSub").textContent = meta.sub;
  }
  if ($("authSubmitBtn") && !$("authSubmitBtn").classList.contains("btn-loading")) {
    $("authSubmitBtn").innerHTML = `${isReg ? "Create" : "Sign in as"} ${meta.label} <span>→</span>`;
  }
}

function openLoginModal(role = "user") {
  $("adminLoginModal")?.classList.add("hidden");
  selectedAuthRole = ROLE_MODAL_META[role] ? role : "user";
  selectedAuthMode = "login";
  clearAuthErrors();
  syncLoginModalText();
  $("loginModal")?.classList.remove("hidden");
  setTimeout(() => $("authEmail")?.focus(), 20);
}
window.openLoginModal = openLoginModal;

function openAdminLoginModal() {
  $("loginModal")?.classList.add("hidden");
  if ($("adminAuthError")) $("adminAuthError").textContent = "";
  if ($("adminPassword")) $("adminPassword").value = "";
  $("adminLoginModal")?.classList.remove("hidden");
  setTimeout(() => $("adminEmail")?.focus(), 20);
}
window.openAdminLoginModal = openAdminLoginModal;

function closeAuthModals() {
  $("loginModal")?.classList.add("hidden");
  $("adminLoginModal")?.classList.add("hidden");
}

function wirePwdToggle(btnId, inputId) {
  const btn = $(btnId);
  const inp = $(inputId);
  if (!btn || !inp) return;
  btn.addEventListener("click", () => {
    const show = inp.type === "password";
    inp.type = show ? "text" : "password";
    btn.textContent = show ? "Hide" : "Show";
    btn.setAttribute("aria-pressed", show ? "true" : "false");
    btn.setAttribute("aria-label", show ? "Hide password" : "Show password");
  });
}
wirePwdToggle("authPwdToggle", "authPassword");
wirePwdToggle("adminPwdToggle", "adminPassword");

[
  ["authFullName", "authNameErr"],
  ["authEmail", "authEmailErr"],
  ["authPassword", "authPwdErr"],
].forEach(([inputId, errId]) => {
  $(inputId)?.addEventListener("input", () => {
    $(inputId)?.removeAttribute("aria-invalid");
    if ($(errId)) $(errId).textContent = "";
    if ($("authError")) $("authError").textContent = "";
  });
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (!$("adminLoginModal")?.classList.contains("hidden")) $("adminLoginModal").classList.add("hidden");
    else if (!$("loginModal")?.classList.contains("hidden")) $("loginModal").classList.add("hidden");
    else if (!$("mpDetailModal")?.classList.contains("hidden")) $("mpDetailModal").classList.add("hidden");
    else if ($("appSidebar")?.classList.contains("open")) closeMobileNav();
  }
});

$("roleTabUser")?.addEventListener("click", () => {
  if (selectedAuthRole !== "user" && selectedAuthRole !== "freelancer") selectedAuthRole = "user";
  clearAuthErrors();
  syncLoginModalText();
});
$("subroleUserBtn")?.addEventListener("click", () => {
  selectedAuthRole = "user";
  clearAuthErrors();
  syncLoginModalText();
});
$("roleTabFreelancer")?.addEventListener("click", () => {
  selectedAuthRole = "freelancer";
  clearAuthErrors();
  syncLoginModalText();
});
$("roleTabClient")?.addEventListener("click", () => {
  if (selectedAuthRole !== "client" && selectedAuthRole !== "project_owner") selectedAuthRole = "client";
  clearAuthErrors();
  syncLoginModalText();
});
$("subroleClientBtn")?.addEventListener("click", () => {
  selectedAuthRole = "client";
  clearAuthErrors();
  syncLoginModalText();
});
$("roleTabOwner")?.addEventListener("click", () => {
  selectedAuthRole = "project_owner";
  clearAuthErrors();
  syncLoginModalText();
});
$("authModeLogin")?.addEventListener("click", () => {
  selectedAuthMode = "login";
  clearAuthErrors();
  syncLoginModalText();
});
$("authModeRegister")?.addEventListener("click", () => {
  selectedAuthMode = "register";
  clearAuthErrors();
  syncLoginModalText();
});

$("openLoginBtn")?.addEventListener("click", () => openLoginModal("user"));
$("topbarAccountBtn")?.addEventListener("click", () => {
  if (currentUser?.role === "admin") openAdminLoginModal();
  else openLoginModal(currentUser?.role || "user");
});
$("closeLoginModalBtn")?.addEventListener("click", () => $("loginModal")?.classList.add("hidden"));
$("openAdminLoginBtn")?.addEventListener("click", openAdminLoginModal);
$("modalOpenAdminBtn")?.addEventListener("click", openAdminLoginModal);
$("closeAdminLoginBtn")?.addEventListener("click", () => $("adminLoginModal")?.classList.add("hidden"));
$("backToStandardLoginBtn")?.addEventListener("click", () => openLoginModal("user"));
$("continueGuestBtn")?.addEventListener("click", () => {
  sessionStorage.setItem("briefready_guest_dismissed", "1");
  $("loginModal")?.classList.add("hidden");
});

$("forgotPwdToggleBtn")?.addEventListener("click", () => {
  $("forgotPwdBox")?.classList.toggle("hidden");
  $("resetPwdBox")?.classList.add("hidden");
  if ($("forgotPwdMsg")) $("forgotPwdMsg").textContent = "";
});
$("resetTokenToggleBtn")?.addEventListener("click", () => {
  $("resetPwdBox")?.classList.toggle("hidden");
  $("forgotPwdBox")?.classList.add("hidden");
  if ($("resetPwdMsg")) $("resetPwdMsg").textContent = "";
});

$("forgotPwdSubmitBtn")?.addEventListener("click", async () => {
  const email = ($("forgotEmailInput")?.value || "").trim();
  const msgEl = $("forgotPwdMsg");
  const btn = $("forgotPwdSubmitBtn");
  if (!msgEl) return;
  if (!_validEmail(email)) {
    msgEl.className = "small error";
    msgEl.textContent = _t("auth.err.emailRequired", "Please enter a valid email address.");
    return;
  }
  const idle = btn?.innerHTML;
  setBtnLoading(btn, true, "Sending…");
  msgEl.className = "small muted";
  msgEl.textContent = "Preparing reset instructions…";
  try {
    const resp = await fetch("/api/auth/forgot-password", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email }),
    });
    const res = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(res.detail || `Request failed (HTTP ${resp.status}).`);
    }
    msgEl.className = res.email_configured ? "small success-msg" : "small muted";
    msgEl.textContent = res.message || "If an account exists for that email address, password reset instructions have been prepared.";
    if (res.email_configured === false) {
      msgEl.textContent += " (Email provider is not configured on this server; paste a reset token manually if testing locally.)";
    }
  } catch (err) {
    msgEl.className = "small error";
    msgEl.textContent = err.message || "Unable to request password reset right now.";
  } finally {
    setBtnLoading(btn, false, null, idle);
  }
});

$("resetPwdSubmitBtn")?.addEventListener("click", async () => {
  const token = ($("resetTokenInput")?.value || "").trim();
  const newPassword = $("resetNewPwdInput")?.value || "";
  const msgEl = $("resetPwdMsg");
  const btn = $("resetPwdSubmitBtn");
  if (!msgEl) return;
  if (!token) {
    msgEl.className = "small error";
    msgEl.textContent = "Please paste the reset token from your email.";
    return;
  }
  if (newPassword.length < 8) {
    msgEl.className = "small error";
    msgEl.textContent = _t("auth.err.passwordShort", "Password must be at least 8 characters long.");
    return;
  }
  const idle = btn?.innerHTML;
  setBtnLoading(btn, true, "Updating…");
  try {
    const resp = await fetch("/api/auth/reset-password", {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token, new_password: newPassword }),
    });
    const res = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(res.detail || `Password reset failed (HTTP ${resp.status}).`);
    // Backend revokes all sessions on reset — clear local session state too.
    setSessionToken("");
    window.BriefReadyMarketplace?.onLogout?.();
    applyUserRoleUI(null);
    msgEl.className = "small success-msg";
    msgEl.textContent = res.message || "Password updated. You can sign in now.";
    $("resetNewPwdInput").value = "";
    $("resetTokenInput").value = "";
  } catch (err) {
    msgEl.className = "small error";
    msgEl.textContent = err.message || "Password reset failed.";
  } finally {
    setBtnLoading(btn, false, null, idle);
  }
});

$("authForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  clearAuthErrors();
  const email = ($("authEmail")?.value || "").trim();
  const password = $("authPassword")?.value || "";
  const fullName = ($("authFullName")?.value || "").trim();
  const isReg = selectedAuthMode === "register";

  let hasErr = false;
  if (isReg && fullName.length < 2) {
    setFieldError("authFullName", "authNameErr", _t("auth.err.nameShort", "Please enter your full name (at least 2 characters)."));
    hasErr = true;
  }
  if (!_validEmail(email)) {
    setFieldError("authEmail", "authEmailErr", _t("auth.err.emailRequired", "Please enter a valid email address."));
    hasErr = true;
  }
  if (!password) {
    setFieldError("authPassword", "authPwdErr", _t("auth.err.passwordRequired", "Please enter your password."));
    hasErr = true;
  } else if (isReg && password.length < 8) {
    setFieldError("authPassword", "authPwdErr", _t("auth.err.passwordShort", "Password must be at least 8 characters long."));
    hasErr = true;
  }
  if (hasErr) return;

  const btn = $("authSubmitBtn");
  const idleHtml = btn?.innerHTML;
  setBtnLoading(btn, true, isReg ? _t("auth.status.creating", "Creating account…") : _t("auth.status.signingIn", "Signing in…"));

  try {
    const endpoint = isReg ? "/api/auth/register" : "/api/auth/login";
    const body = isReg
      ? { full_name: fullName, email, password, role: selectedAuthRole }
      : { email, password, expected_role: selectedAuthRole };
    const res = await fetch(endpoint, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || `Authentication failed (HTTP ${res.status}).`);
    }
    setSessionToken(data.token);
    setLastRole(data.user.role);
    sessionStorage.removeItem("briefready_guest_dismissed");
    applyUserRoleUI(data.user);
    closeAuthModals();
    $("authPassword").value = "";
    showView(dashboardForRole(data.user.role));
  } catch (err) {
    if ($("authError")) $("authError").textContent = err.message || "Authentication failed.";
  } finally {
    setBtnLoading(btn, false, null, idleHtml);
    syncLoginModalText();
  }
});

$("adminAuthForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const errEl = $("adminAuthError");
  if (errEl) errEl.textContent = "";
  const email = ($("adminEmail")?.value || "").trim();
  const password = $("adminPassword")?.value || "";
  if (!_validEmail(email) || !password) {
    if (errEl) errEl.textContent = "Please enter a valid admin email and password.";
    return;
  }
  const btn = $("adminSubmitBtn");
  const idleHtml = btn?.innerHTML;
  setBtnLoading(btn, true, _t("auth.status.signingIn", "Signing in…"));
  try {
    const res = await fetch("/api/auth/login", {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password, expected_role: "admin" }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || `Admin login failed (HTTP ${res.status}).`);
    }
    if (data.user?.role !== "admin") {
      throw new Error("Administrator role required.");
    }
    setSessionToken(data.token);
    setLastRole(data.user.role);
    sessionStorage.removeItem("briefready_guest_dismissed");
    applyUserRoleUI(data.user);
    closeAuthModals();
    $("adminPassword").value = "";
    showView("admin_dash");
  } catch (err) {
    if (errEl) errEl.textContent = err.message || "Admin login failed.";
  } finally {
    setBtnLoading(btn, false, null, idleHtml);
  }
});

$("logoutBtn")?.addEventListener("click", async () => {
  const prevRole = currentUser?.role || "user";
  try {
    await fetch("/api/auth/logout", {
      method: "POST",
      credentials: "include",
      headers: authHeaders(),
    });
  } catch (_) {}
  setSessionToken("");
  sessionStorage.removeItem("briefready_guest_dismissed");
  window.BriefReadyMarketplace?.onLogout?.();
  if ($("historyList")) $("historyList").innerHTML = "";
  if ($("wfList")) $("wfList").innerHTML = "";
  if ($("forgotPwdMsg")) $("forgotPwdMsg").textContent = "";
  if ($("resetPwdMsg")) $("resetPwdMsg").textContent = "";
  $("forgotPwdBox")?.classList.add("hidden");
  $("resetPwdBox")?.classList.add("hidden");
  if ($("authInfo")) { $("authInfo").textContent = ""; $("authInfo").classList.add("hidden"); }
  applyUserRoleUI(null);
  showView("marketplace");
  if (prevRole === "admin") openAdminLoginModal();
  else openLoginModal(ROLE_MODAL_META[prevRole] ? prevRole : "user");
});

$("assignClientBtn")?.addEventListener("click", async () => {
  if (!currentAnalysis || !currentAnalysis.project_id) return;
  const email = ($("assignClientEmail")?.value || "").trim();
  $("assignClientStatus").textContent = "Sharing…";
  try {
    const detail = await apiFetch(`/api/projects/${currentAnalysis.project_id}/assign-client`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ client_email: email }),
    });
    $("assignClientStatus").textContent = detail.client_email
      ? `✓ Shared with ${detail.client_email}`
      : "Client access removed.";
  } catch (err) {
    $("assignClientStatus").textContent = err.message;
  }
});

let emailActionModalHandled = false;

async function fetchAuthMeWithRetry() {
  let lastErr = null;
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      const res = await fetch("/api/auth/me", {
        credentials: "include",
        headers: authHeaders(),
      });
      if (res.status >= 500 && attempt === 0) {
        await new Promise((r) => setTimeout(r, 600));
        continue;
      }
      return res;
    } catch (err) {
      lastErr = err;
      if (attempt === 0) {
        await new Promise((r) => setTimeout(r, 600));
        continue;
      }
    }
  }
  throw lastErr || new Error("Network error while restoring session.");
}

async function restoreSessionOnLoad() {
  const hadStoredToken = Boolean(getSessionToken());
  const prevRole = getLastRole();
  try {
    const res = await fetchAuthMeWithRetry();
    if (res.ok) {
      const user = await res.json();
      setLastRole(user.role);
      applyUserRoleUI(user);
      if (!emailActionModalHandled) {
        showView(dashboardForRole(user.role));
      }
      return;
    }
    if (res.status === 401) {
      const errData = await res.json().catch(() => ({}));
      setSessionToken("");
      applyUserRoleUI(null);
      if (emailActionModalHandled) return;
      if (hadStoredToken) {
        const msg = errData.detail || _t("auth.err.sessionExpired", "Your session has expired. Please sign in again.");
        if (prevRole === "admin") {
          openAdminLoginModal();
          if ($("adminAuthError")) $("adminAuthError").textContent = msg;
        } else {
          openLoginModal(ROLE_MODAL_META[prevRole] ? prevRole : "user");
          if ($("authError")) $("authError").textContent = msg;
        }
        return;
      }
      if (!sessionStorage.getItem("briefready_guest_dismissed")) {
        openLoginModal("user");
      }
      return;
    }
    // Non-401 error (e.g., transient 502/503/504): keep stored session token intact.
    applyUserRoleUI(null);
    return;
  } catch (err) {
    // Transient network/cold-start error: do NOT erase a potentially valid session token.
    console.warn("Session restore temporarily unavailable:", err);
    applyUserRoleUI(null);
    return;
  }
}

async function handleEmailActionTokensOnLoad() {
  const params = new URLSearchParams(window.location.search);
  const verifyTok = params.get("verify_token");
  const resetTok = params.get("reset_token");
  if (!verifyTok && !resetTok) return;
  window.history.replaceState({}, document.title, window.location.pathname);

  if (verifyTok) {
    openLoginModal("user");
    try {
      const resp = await fetch("/api/auth/verify-email", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: verifyTok }),
      });
      const res = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(res.detail || "Verification failed.");
      const info = $("authInfo");
      if (info) {
        info.textContent = res.message || "Email verified!";
        info.className = "notice";
        info.classList.remove("hidden");
      }
    } catch (err) {
      if ($("authError")) $("authError").textContent = err.message;
    }
  } else if (resetTok) {
    openLoginModal("user");
    $("resetPwdBox")?.classList.remove("hidden");
    if ($("resetTokenInput")) $("resetTokenInput").value = resetTok;
  }
}

// Do not block session restoration on /api/health, demo-account seeding, or /api/presets.
initApp().catch((e) => console.warn("App initialization failed:", e));
handleEmailActionTokensOnLoad()
  .catch((e) => console.warn("Email action token handling failed:", e))
  .finally(() => restoreSessionOnLoad());




