/* BriefReady v3.0 — AI-Powered Freelance Marketplace UI Controller
 * Covers: Marketplace Browse/Filter, Project Detail Modal (Proposals, Hiring, AI Match,
 * Milestones, Honest Sandbox Payments, Reviews, Reports), Client Dashboard,
 * Freelancer Hub & Profile, Real-Time WebSocket Messaging + AI Drafting, Admin Panel,
 * and Live AI Provider Connection Verification.
 */
(function () {
  "use strict";

  let categories = [];
  let activeConvId = null;
  let activeWs = null;
  let pendingAttachment = null;
  let msgPollTimer = null;
  let wsReconnectTimer = null;
  let wsReconnectAttempts = 0;
  let seenMsgIds = new Set();
  const MAX_WS_RECONNECTS = 3;
  const MSG_POLL_INTERVAL_MS = 5000;

  function isFreelancerLike() {
    return currentUser && (currentUser.role === "freelancer" || currentUser.role === "user");
  }

  function isClientLike() {
    return currentUser && (currentUser.role === "client" || currentUser.role === "project_owner");
  }

  function isAdmin() {
    return currentUser && currentUser.role === "admin";
  }

  function fmtMoney(amount, currency = "INR") {
    const sym = { INR: "₹", USD: "$", EUR: "€", GBP: "£" }[currency] || `${currency} `;
    return `${sym}${Number(amount || 0).toLocaleString("en-IN")}`;
  }

  async function ensureCategories() {
    if (categories.length) return categories;
    try {
      categories = await fetch("/api/marketplace/categories", { credentials: "include" }).then((r) => r.json());
    } catch (_) {
      categories = ["Web Development", "Mobile App", "UI/UX Design", "E-commerce", "AI & Automation"];
    }
    const fill = (id, withAll) => {
      const el = $(id);
      if (!el) return;
      el.innerHTML = (withAll ? '<option value="">All Categories</option>' : "") +
        categories.map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
    };
    fill("mpCatFilter", true);
    fill("cdCategory", false);
    fill("odCategory", false);
    fill("fpCategory", false);
    return categories;
  }

  /* ---------- AI Connectivity Check ---------- */

  $("verifyAiBtn")?.addEventListener("click", async () => {
    const box = $("aiVerifyResult");
    const btn = $("verifyAiBtn");
    if (!box) return;
    btn.disabled = true;
    btn.textContent = "Checking…";
    try {
      const resp = await fetch("/api/ai/verify", {
        method: "POST",
        credentials: "include",
        headers: typeof authHeaders === "function" ? authHeaders() : {},
      });
      const res = await resp.json().catch(() => ({}));
      if (resp.status === 401) {
        const msg = res.detail || "Please sign in to verify AI connectivity.";
        if (typeof window.handleAuthFailure === "function") {
          window.handleAuthFailure(msg, { openModal: false });
        }
        box.innerHTML =
          `<strong>⚠ Sign In Required</strong><br>${esc(msg)} ` +
          `<button class="btn-sm" id="verifySignInBtn" type="button" style="margin-left:8px">Sign in</button>`;
        box.className = "notice warn";
        box.classList.remove("hidden");
        $("verifySignInBtn")?.addEventListener("click", () => {
          if (typeof window.openLoginModal === "function") window.openLoginModal("freelancer");
          else $("loginModal")?.classList.remove("hidden");
        });
        return;
      }
      if (!resp.ok && !res.message) {
        throw new Error(res.detail || `Server returned HTTP ${resp.status}`);
      }
      if (res.ok) {
        const meta = [res.provider, res.model, res.api_version].filter(Boolean).join(" / ");
        box.innerHTML =
          `<strong>✓ Live AI Connected (${esc(meta || "LLM")})</strong> — ${esc(res.message || "OK")}` +
          (res.troubleshooting ? `<br><span class="muted">${esc(res.troubleshooting)}</span>` : "");
        box.className = "notice";
      } else {
        const statusParts = [];
        if (res.http_status) statusParts.push(`HTTP ${res.http_status}`);
        if (res.error_status) statusParts.push(res.error_status);
        if (res.error_reason && res.error_reason !== res.error_status) statusParts.push(res.error_reason);
        const header = res.configured
          ? `⚠ AI Verification Failed (${esc(res.provider || "LLM")}${res.model ? ` / ${esc(res.model)}` : ""}${statusParts.length ? ` · ${esc(statusParts.join(" / "))}` : ""})`
          : "ℹ Rule-Based Fallback Active (No LLM Key Configured)";
        const mainText = res.provider_message || res.message || "Verification failed.";
        const diag = res.diagnostics || null;
        let diagHtml = "";
        if (diag) {
          const rStatus = diag.runtime_key_status || {};
          const gemStat = rStatus.GEMINI_API_KEY && rStatus.GEMINI_API_KEY !== "missing"
            ? rStatus.GEMINI_API_KEY
            : (rStatus.GOOGLE_API_KEY && rStatus.GOOGLE_API_KEY !== "missing" ? `via GOOGLE_API_KEY (${rStatus.GOOGLE_API_KEY})` : "missing");
          diagHtml =
            `<br><span class="muted"><strong>Config check:</strong> ` +
            `.env=${diag.dotenv_exists ? "found" : (diag.dotenv_txt_detected ? "MISSING (found .env.txt!)" : "missing")} · ` +
            `LLM_PROVIDER=${esc(res.preferred_provider || "(unset)")} · ` +
            `GEMINI_API_KEY=${esc(gemStat)} · ` +
            `model=${esc(res.model || diag.gemini_model || "gemini-3.5-flash-lite")}</span>`;
          if (Array.isArray(diag.warnings) && diag.warnings.length) {
            diagHtml += `<br><span class="muted"><strong>Detected issue(s):</strong> ${esc(diag.warnings.join(" | "))}</span>`;
          }
        }
        const tipHtml = res.troubleshooting
          ? `<br><span class="muted"><strong>Next step:</strong> ${esc(res.troubleshooting)}</span>`
          : "";
        box.innerHTML = `<strong>${header}</strong><br>${esc(mainText)}${diagHtml}${tipHtml}`;
        box.className = "notice warn";
      }
      box.classList.remove("hidden");
    } catch (err) {
      box.innerHTML = `<strong>⚠ Verify AI Request Failed</strong><br>${esc(err.message)}`;
      box.className = "notice warn";
      box.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = "Verify AI";
    }
  });

  /* ---------- Marketplace Browse & Filters ---------- */

  async function loadMarketplace() {
    await ensureCategories();
    const params = new URLSearchParams();
    const q = ($("mpSearchInput")?.value || "").trim();
    const cat = $("mpCatFilter")?.value || "";
    const skill = ($("mpSkillFilter")?.value || "").trim();
    const status = $("mpStatusFilter")?.value || "";
    if (q) params.set("q", q);
    if (cat) params.set("category", cat);
    if (skill) params.set("skill", skill);
    if (status) params.set("status", status);

    const grid = $("mpProjectGrid");
    if (!grid) return;
    grid.innerHTML = '<div class="panel"><p class="muted">Loading projects…</p></div>';
    try {
      const list = await apiFetch(`/api/marketplace/projects?${params.toString()}`);
      if (!list.length) {
        grid.innerHTML = '<div class="panel"><p class="muted">No projects match your filters yet.</p></div>';
        return;
      }
      grid.innerHTML = list.map((p) => `
        <article class="panel mp-card">
          <div class="item-top">
            <span class="tag">${esc(p.category)}</span>
            <span class="status ${p.status === "open" ? "confirmed" : p.status === "completed" ? "accept" : "medium"}">${esc(p.status.replace("_", " ").toUpperCase())}</span>
          </div>
          <h3 style="margin:10px 0 6px;font-size:15px">${esc(p.title)}</h3>
          <p class="muted small" style="margin:0 0 10px">${esc(p.description.slice(0, 170))}${p.description.length > 170 ? "…" : ""}</p>
          <div class="mp-skills">${(p.skills || []).map((s) => `<span>${esc(s)}</span>`).join("")}</div>
          <div class="mp-card-foot">
            <div>
              <strong>${fmtMoney(p.budget_min, p.currency)} – ${fmtMoney(p.budget_max, p.currency)}</strong>
              <div class="small muted">${p.timeline_days} days · ${p.proposal_count} proposal(s) · by ${esc(p.client_name)}</div>
            </div>
            <button class="primary-btn btn-sm-pad mp-open-btn" data-id="${esc(p.id)}" type="button">View &amp; Act →</button>
          </div>
        </article>
      `).join("");
      grid.querySelectorAll(".mp-open-btn").forEach((b) => {
        b.addEventListener("click", () => openProjectModal(b.dataset.id));
      });
    } catch (err) {
      grid.innerHTML = `<div class="panel"><p class="error">${esc(err.message)}</p></div>`;
    }
  }

  /* ---------- Project Detail Modal (AI Clarity, Proposals, Matching, Milestones, Reviews, Report) ---------- */

  async function openProjectModal(projectId) {
    const modal = $("mpDetailModal");
    const body = $("mpModalBody");
    const titleEl = $("mpModalTitle");
    if (!modal || !body) return;
    modal.classList.remove("hidden");
    titleEl.textContent = "Loading project…";
    body.innerHTML = '<p class="muted">Fetching details…</p>';

    try {
      const p = await apiFetch(`/api/marketplace/projects/${encodeURIComponent(projectId)}`);
      titleEl.textContent = p.title;
      const isOwner = currentUser && (currentUser.id === p.client_id || isAdmin());
      const isHired = currentUser && currentUser.id === p.hired_freelancer_id;
      const isFree = isFreelancerLike();

      const analysisBlock = p.analysis
        ? `<div class="notice"><strong>AI Requirement Clarity:</strong> ${p.analysis.score}% ready · ${(p.analysis.confirmed || []).length} confirmed · ${(p.analysis.unclear || []).length} unclear · ${(p.analysis.conflict || []).length} conflicts · ${(p.analysis.missing || []).length} missing</div>`
        : "";

      const attachBlock = `
        <div style="margin:10px 0">
          <div class="eyebrow" style="margin-bottom:5px">ATTACHMENTS (${(p.attachments || []).length})</div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
            ${(p.attachments || []).map((a) => `<button class="btn-sm auth-file-dl" type="button" data-url="${esc(safeUrl(a.download_url))}" data-name="${esc(a.original_name || "file")}">📎 ${esc(a.original_name)}</button>`).join("") || '<span class="small muted">No documents uploaded yet.</span>'}
            ${isOwner ? `<label class="btn-sm" for="mpAttachUpload">＋ Upload Doc</label><input type="file" id="mpAttachUpload" class="hidden">` : ""}
          </div>
        </div>
      `;

      // Proposal submission (Freelancers on open project)
      const proposalForm = (isFree && p.status === "open") ? `
        <div class="panel" style="margin-top:12px">
          <h4>Submit Your Proposal</h4>
          <div class="wf-grid-2">
            <div><label class="wf-mini-lbl">YOUR QUOTE (${esc(p.currency)})</label><input id="prQuote" type="number" min="1" value="${p.budget_min || 10000}"></div>
            <div><label class="wf-mini-lbl">DELIVERY (DAYS)</label><input id="prDays" type="number" min="1" value="${p.timeline_days || 14}"></div>
          </div>
          <label class="wf-mini-lbl">COVER LETTER</label>
          <textarea id="prCover" rows="3" placeholder="Explain your approach, relevant portfolio work, and milestone plan…"></textarea>
          <div id="prErr" class="error"></div>
          <button class="primary-btn" id="prSubmitBtn" type="button" style="margin-top:8px">Submit Proposal →</button>
        </div>
      ` : "";

      // Owner actions: Proposals + AI Matching
      let ownerHtml = "";
      if (isOwner) {
        const [proposals, matches] = await Promise.all([
          apiFetch(`/api/marketplace/projects/${encodeURIComponent(projectId)}/proposals`),
          apiFetch(`/api/marketplace/projects/${encodeURIComponent(projectId)}/matches`),
        ]);
        ownerHtml += `
          <div class="panel" style="margin-top:12px">
            <div class="panel-head"><h4>Proposals (${proposals.length})</h4>
              ${p.status === "in_progress" ? `<button class="btn-sm confirm-yes-sm" id="mpMarkCompleteBtn" type="button">Mark Project Completed ✓</button>` : ""}
            </div>
            ${proposals.length ? proposals.map((pr) => `
              <div class="panel-item">
                <div class="item-top">
                  <strong>${esc(pr.freelancer_name)} <span class="muted small">· ★ ${pr.freelancer_rating}</span></strong>
                  <span class="status ${pr.status === "hired" ? "confirmed" : pr.status === "shortlisted" ? "accept" : "pending"}">${esc(pr.status.toUpperCase())}</span>
                </div>
                <div class="small muted">${fmtMoney(pr.quote_amount, pr.currency)} · ${pr.delivery_days} days</div>
                <div class="item-reason">${esc(pr.cover_letter)}</div>
                ${p.status === "open" ? `
                  <div style="display:flex;gap:6px;margin-top:6px;flex-wrap:wrap">
                    <button class="btn-sm pr-act-btn" data-pid="${esc(pr.id)}" data-act="shortlisted" type="button">Shortlist</button>
                    <button class="btn-sm confirm-yes-sm pr-act-btn" data-pid="${esc(pr.id)}" data-act="hired" type="button">Hire Freelancer ✓</button>
                    <button class="btn-sm btn-danger pr-act-btn" data-pid="${esc(pr.id)}" data-act="rejected" type="button">Reject</button>
                    <button class="btn-sm mp-msg-user-btn" data-uid="${esc(pr.freelancer_id)}" type="button">Message</button>
                  </div>
                ` : ""}
              </div>
            `).join("") : '<p class="muted small">No proposals received yet.</p>'}
          </div>
          <div class="panel" style="margin-top:12px">
            <h4>✦ AI-Recommended Freelancer Matches</h4>
            ${matches.slice(0, 4).map((m) => `
              <div class="panel-item">
                <div class="item-top">
                  <strong>${esc(m.freelancer.full_name)} — <span class="muted small">${esc(m.freelancer.headline)}</span></strong>
                  <span class="tag suggest">${m.match_score}% MATCH</span>
                </div>
                <ul class="small muted" style="margin:5px 0 0;padding-left:18px">${m.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
                <button class="btn-sm mp-msg-user-btn" style="margin-top:6px" data-uid="${esc(m.freelancer.user_id)}" type="button">Message ${esc(m.freelancer.full_name.split(" ")[0])}</button>
              </div>
            `).join("")}
          </div>
        `;
      }

      // Milestones (visible to owner, hired freelancer, or admin)
      const msList = p.milestones || [];
      const msSection = (isOwner || isHired) ? `
        <div class="panel" style="margin-top:12px">
          <h4>Milestones &amp; Deliverables (${msList.length})</h4>
          <p class="small muted">Sandbox payment integration only (no fake real charges or unverified escrow claims).</p>
          ${msList.map((m) => `
            <div class="panel-item">
              <div class="item-top">
                <strong>${esc(m.title)} — ${fmtMoney(m.amount, m.currency)}</strong>
                <span class="status ${m.status === "approved" || m.status === "paid_sandbox" ? "confirmed" : m.status === "submitted" ? "accept" : "unclear"}">${esc(m.status.replace("_", " ").toUpperCase())}</span>
              </div>
              <div class="small muted">${esc(m.description)} ${m.due_date ? `· Due ${esc(m.due_date)}` : ""}</div>
              ${m.deliverable_note ? `<div class="item-evidence">Deliverable: ${esc(m.deliverable_note)}</div>` : ""}
              ${m.client_feedback ? `<div class="small" style="color:#fde68a;margin-top:4px">Feedback: ${esc(m.client_feedback)}</div>` : ""}
              <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:6px">
                ${isHired && m.status !== "approved" ? `<button class="btn-sm ms-deliver-btn" data-mid="${esc(m.id)}" type="button">Submit Deliverable</button>` : ""}
                ${isOwner && m.status === "submitted" ? `
                  <button class="btn-sm confirm-yes-sm ms-review-btn" data-mid="${esc(m.id)}" data-dec="approved" type="button">Approve ✓</button>
                  <button class="btn-sm btn-danger ms-review-btn" data-mid="${esc(m.id)}" data-dec="revision_requested" type="button">Request Revision</button>
                ` : ""}
                ${isOwner && p.hired_freelancer_id ? `<button class="btn-sm ms-pay-btn" data-mid="${esc(m.id)}" type="button">Pay via Sandbox</button>` : ""}
              </div>
            </div>
          `).join("") || '<p class="muted small">No milestones created yet.</p>'}
          ${isOwner ? `
            <div class="wf-grid-3" style="margin-top:10px">
              <input id="newMsTitle" placeholder="Milestone title">
              <input id="newMsAmt" type="number" min="1" placeholder="Amount">
              <input id="newMsDue" type="date">
            </div>
            <button class="btn-sm" id="addMsBtn" type="button" style="margin-top:6px">＋ Add Milestone</button>
          ` : ""}
          <div id="msNotice" class="small" style="margin-top:6px;color:#fde68a"></div>
        </div>
      ` : "";

      // Review & Report forms
      const reviewSection = ((isOwner && p.hired_freelancer_id) || isHired) && p.status === "completed" ? `
        <div class="panel" style="margin-top:12px">
          <h4>Leave a Review</h4>
          <div class="wf-grid-2">
            <select id="revRating"><option value="5">5 — Excellent</option><option value="4">4 — Good</option><option value="3">3 — Satisfactory</option><option value="2">2 — Needs Work</option><option value="1">1 — Poor</option></select>
            <input id="revComment" placeholder="Share written feedback…">
          </div>
          <button class="primary-btn" id="revSubmitBtn" type="button" style="margin-top:8px">Submit Review</button>
          <div id="revMsg" class="small success-msg"></div>
        </div>
      ` : "";

      const reportBlock = currentUser ? `
        <div style="margin-top:12px;display:flex;justify-content:flex-end;gap:8px">
          <button class="btn-sm btn-danger" id="mpReportBtn" type="button">⚑ Report / Open Dispute</button>
        </div>
      ` : "";

      body.innerHTML = `
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px">
          <span class="tag">${esc(p.category)}</span>
          <span class="status confirmed">${fmtMoney(p.budget_min, p.currency)} – ${fmtMoney(p.budget_max, p.currency)}</span>
          <span class="tag suggest">${p.timeline_days} days</span>
          <span class="tag">${esc(p.status.toUpperCase())}</span>
        </div>
        <p style="font-size:13px;color:#e9e4f5;white-space:pre-wrap">${esc(p.description)}</p>
        <div class="mp-skills">${(p.skills || []).map((s) => `<span>${esc(s)}</span>`).join("")}</div>
        ${analysisBlock}
        ${attachBlock}
        ${proposalForm}
        ${ownerHtml}
        ${msSection}
        ${reviewSection}
        ${reportBlock}
      `;

      // Bind modal handlers
      $("mpAttachUpload")?.addEventListener("change", async (e) => {
        const f = e.target.files[0];
        if (!f) return;
        const fd = new FormData();
        fd.append("file", f);
        try {
          await apiFetch(`/api/marketplace/projects/${encodeURIComponent(projectId)}/attachments`, { method: "POST", body: fd });
          openProjectModal(projectId);
        } catch (err) { alert(err.message); }
      });

      $("prSubmitBtn")?.addEventListener("click", async () => {
        $("prErr").textContent = "";
        try {
          await apiFetch(`/api/marketplace/projects/${encodeURIComponent(projectId)}/proposals`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              quote_amount: Number($("prQuote").value || 0),
              delivery_days: Number($("prDays").value || 14),
              currency: p.currency,
              cover_letter: $("prCover").value.trim(),
            }),
          });
          openProjectModal(projectId);
          loadMarketplace();
        } catch (err) { $("prErr").textContent = err.message; }
      });

      body.querySelectorAll(".pr-act-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await apiFetch(`/api/proposals/${encodeURIComponent(btn.dataset.pid)}`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ status: btn.dataset.act }),
            });
            openProjectModal(projectId);
            loadClientDashboard();
          } catch (err) { alert(err.message); }
        });
      });

      body.querySelectorAll(".mp-msg-user-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            const conv = await apiFetch("/api/conversations", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ other_user_id: btn.dataset.uid, project_id: projectId }),
            });
            modal.classList.add("hidden");
            showView("messages");
            setTimeout(() => selectConversation(conv.id), 150);
          } catch (err) { alert(err.message); }
        });
      });

      $("mpMarkCompleteBtn")?.addEventListener("click", async () => {
        try {
          await apiFetch(`/api/marketplace/projects/${encodeURIComponent(projectId)}/status`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ status: "completed" }),
          });
          openProjectModal(projectId);
        } catch (err) { alert(err.message); }
      });

      $("addMsBtn")?.addEventListener("click", async () => {
        try {
          await apiFetch(`/api/marketplace/projects/${encodeURIComponent(projectId)}/milestones`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              title: $("newMsTitle").value.trim(),
              amount: Number($("newMsAmt").value || 0),
              due_date: $("newMsDue").value,
              currency: p.currency,
            }),
          });
          openProjectModal(projectId);
        } catch (err) { $("msNotice").textContent = err.message; }
      });

      body.querySelectorAll(".ms-deliver-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const note = prompt("Describe your deliverable (link or summary):");
          if (!note) return;
          try {
            await apiFetch(`/api/milestones/${encodeURIComponent(btn.dataset.mid)}/deliver`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ deliverable_note: note }),
            });
            openProjectModal(projectId);
          } catch (err) { alert(err.message); }
        });
      });

      body.querySelectorAll(".ms-review-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const fb = btn.dataset.dec === "revision_requested" ? (prompt("What revisions are needed?") || "") : "";
          try {
            await apiFetch(`/api/milestones/${encodeURIComponent(btn.dataset.mid)}/review`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ decision: btn.dataset.dec, feedback: fb }),
            });
            openProjectModal(projectId);
          } catch (err) { alert(err.message); }
        });
      });

      body.querySelectorAll(".auth-file-dl").forEach((btn) => {
        btn.addEventListener("click", () => {
          if (typeof downloadAuthenticatedFile === "function") {
            downloadAuthenticatedFile(btn.dataset.url, btn.dataset.name);
          }
        });
      });

      body.querySelectorAll(".ms-pay-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            const tx = await apiFetch(`/api/milestones/${encodeURIComponent(btn.dataset.mid)}/pay-sandbox`, { method: "POST" });
            if (tx.checkout && tx.checkout.provider === "razorpay_test") {
              await openRazorpayTestCheckout(tx, projectId);
            } else {
              $("msNotice").textContent = `[${tx.status}] ${tx.note}`;
            }
          } catch (err) { $("msNotice").textContent = err.message; }
        });
      });

      $("revSubmitBtn")?.addEventListener("click", async () => {
        try {
          await apiFetch(`/api/marketplace/projects/${encodeURIComponent(projectId)}/reviews`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ rating: Number($("revRating").value), comment: $("revComment").value.trim() }),
          });
          $("revMsg").textContent = "✓ Review saved!";
        } catch (err) { $("revMsg").textContent = err.message; }
      });

      $("mpReportBtn")?.addEventListener("click", async () => {
        const reason = prompt("Reason for report / dispute:");
        if (!reason) return;
        try {
          await apiFetch("/api/reports", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ target_type: "project", target_id: projectId, reason }),
          });
          alert("Report submitted to Admin Moderation.");
        } catch (err) { alert(err.message); }
      });
    } catch (err) {
      body.innerHTML = `<p class="error">${esc(err.message)}</p>`;
    }
  }

  /* ---------- Client Dashboard ---------- */

  async function loadClientDashboard() {
    await ensureCategories();
    if (!currentUser) return;
    try {
      const [mine, txs, gw] = await Promise.all([
        apiFetch("/api/marketplace/projects?mine=true"),
        apiFetch("/api/payments/transactions"),
        apiFetch("/api/payments/status"),
      ]);
      const openCnt = mine.filter((p) => p.status === "open").length;
      const activeCnt = mine.filter((p) => p.status === "in_progress").length;
      const doneCnt = mine.filter((p) => p.status === "completed").length;
      const propsCnt = mine.reduce((s, p) => s + (p.proposal_count || 0), 0);
      $("cdStats").innerHTML = `
        <div class="stat"><span class="stat-icon purple-icon">◈</span><strong>${mine.length}</strong><small>MY PROJECTS</small></div>
        <div class="stat"><span class="stat-icon green">●</span><strong>${openCnt}</strong><small>OPEN</small></div>
        <div class="stat"><span class="stat-icon cyan-icon">⇄</span><strong>${activeCnt}</strong><small>IN PROGRESS</small></div>
        <div class="stat"><span class="stat-icon yellow">✉</span><strong>${propsCnt}</strong><small>PROPOSALS</small></div>
        <div class="stat"><span class="stat-icon green">✓</span><strong>${doneCnt}</strong><small>COMPLETED</small></div>
      `;
      $("cdGwStatus").textContent = gw.active_gateway ? `SANDBOX: ${gw.active_gateway.toUpperCase()}` : "GATEWAY KEY NOT SET";
      $("cdProjectsList").innerHTML = mine.length ? mine.map((p) => `
        <div class="history-row">
          <div>
            <strong>${esc(p.title)}</strong>
            <div class="history-meta">${esc(p.category)} · ${fmtMoney(p.budget_min, p.currency)}–${fmtMoney(p.budget_max, p.currency)} · <strong>${esc(p.status.toUpperCase())}</strong> · ${p.proposal_count} proposal(s)</div>
          </div>
          <button class="btn-sm cd-open-btn" data-id="${esc(p.id)}" type="button">Manage / Proposals</button>
        </div>
      `).join("") : '<p class="muted small">You have not published any projects yet.</p>';
      $("cdProjectsList").querySelectorAll(".cd-open-btn").forEach((b) => b.addEventListener("click", () => openProjectModal(b.dataset.id)));
      $("cdTransactionsList").innerHTML = txs.length ? txs.map((t) => `
        <div class="history-row"><div><strong>${esc(t.milestone_title)}</strong> <span class="muted small">(${esc(t.project_title)})</span><div class="history-meta">${fmtMoney(t.amount, t.currency)} · ${esc(t.gateway)} · <strong>${esc(t.status)}</strong></div></div><div class="small muted" style="max-width:340px">${esc(t.note)}</div></div>
      `).join("") : `<p class="muted small">${esc(gw.note)}</p>`;
    } catch (err) {
      $("cdError").textContent = err.message;
    }
  }

  async function submitClientProject(publish) {
    $("cdError").textContent = "";
    $("cdSuccess").textContent = "";
    try {
      const skills = ($("cdSkills").value || "").split(",").map((s) => s.trim()).filter(Boolean);
      const proj = await apiFetch("/api/marketplace/projects", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: $("cdTitle").value.trim(),
          category: $("cdCategory").value,
          budget_min: Number($("cdBudgetMin").value || 0),
          budget_max: Number($("cdBudgetMax").value || 0),
          currency: $("cdCurrency").value,
          timeline_days: Number($("cdTimeline").value || 14),
          skills,
          description: $("cdDesc").value.trim(),
          publish,
          run_ai_analysis: $("cdRunAi").checked,
        }),
      });
      $("cdTitle").value = "";
      $("cdDesc").value = "";
      $("cdSkills").value = "";
      $("cdSuccess").textContent = `✓ ${publish ? "Published" : "Saved draft"}: ${proj.title}`;
      loadClientDashboard();
    } catch (err) { $("cdError").textContent = err.message; }
  }

  /* ---------- Freelancer Hub & Profile ---------- */

  async function loadFreelancerDashboard() {
    await ensureCategories();
    if (!currentUser) return;
    try {
      const [prof, props, hired, txs] = await Promise.all([
        apiFetch(`/api/freelancers/${encodeURIComponent(currentUser.id)}`),
        apiFetch("/api/freelancers/me/proposals"),
        apiFetch("/api/marketplace/projects?hired_me=true"),
        apiFetch("/api/payments/transactions"),
      ]);
      $("fpHeadline").value = prof.headline || "";
      $("fpCategory").value = prof.category || "Web Development";
      $("fpExp").value = prof.experience_years || 0;
      $("fpRate").value = prof.hourly_rate || 0;
      $("fpAvail").value = prof.availability || "available";
      $("fpSkills").value = (prof.skills || []).join(", ");
      $("fpBio").value = prof.bio || "";
      $("fpPortfolio").value = (prof.portfolio || []).map((x) => `${x.title} | ${x.summary || ""} | ${x.url || ""}`).join("\n");
      $("fpCerts").value = (prof.certificates || []).map((x) => `${x.title} | ${x.issuer || ""} | ${x.year || ""}`).join("\n");
      $("fdRatingTag").textContent = `★ ${prof.rating_avg || 0} (${prof.completed_count || 0} done)`;

      $("fdStats").innerHTML = `
        <div class="stat"><span class="stat-icon purple-icon">✉</span><strong>${props.length}</strong><small>PROPOSALS</small></div>
        <div class="stat"><span class="stat-icon green">⇄</span><strong>${hired.length}</strong><small>HIRED PROJECTS</small></div>
        <div class="stat"><span class="stat-icon cyan-icon">★</span><strong>${prof.rating_avg || 0}</strong><small>RATING</small></div>
        <div class="stat"><span class="stat-icon yellow">✓</span><strong>${prof.completed_count || 0}</strong><small>COMPLETED</small></div>
        <div class="stat"><span class="stat-icon green">₹</span><strong>${txs.length}</strong><small>TX RECORDS</small></div>
      `;
      $("fdActiveProjects").innerHTML = hired.length ? hired.map((p) => `
        <div class="history-row"><div><strong>${esc(p.title)}</strong><div class="history-meta">${esc(p.status.toUpperCase())} · Client: ${esc(p.client_name)}</div></div><button class="btn-sm fd-open-btn" data-id="${esc(p.id)}" type="button">Deliver / Open</button></div>
      `).join("") : '<p class="muted small">No hired projects yet. Browse the Marketplace and submit proposals!</p>';
      $("fdActiveProjects").querySelectorAll(".fd-open-btn").forEach((b) => b.addEventListener("click", () => openProjectModal(b.dataset.id)));

      $("fdProposalsList").innerHTML = props.length ? props.map((pr) => `
        <div class="history-row"><div><strong>${esc(pr.project_title)}</strong><div class="history-meta">${fmtMoney(pr.quote_amount, pr.currency)} · ${pr.delivery_days}d · <strong>${esc(pr.status.toUpperCase())}</strong></div></div><button class="btn-sm fd-open-btn" data-id="${esc(pr.project_id)}" type="button">View</button></div>
      `).join("") : '<p class="muted small">No proposals submitted yet.</p>';
      $("fdProposalsList").querySelectorAll(".fd-open-btn").forEach((b) => b.addEventListener("click", () => openProjectModal(b.dataset.id)));

      $("fdTransactionsList").innerHTML = txs.length ? txs.map((t) => `
        <div class="history-row"><div><strong>${esc(t.milestone_title)}</strong><div class="history-meta">${fmtMoney(t.amount, t.currency)} · ${esc(t.status)}</div></div><span class="small muted">${esc(t.note)}</span></div>
      `).join("") : '<p class="muted small">No payment transactions recorded yet.</p>';
    } catch (err) {
      $("fpMsg").textContent = err.message;
    }
  }

  async function saveFreelancerProfile() {
    $("fpMsg").textContent = "Saving…";
    const parseLines = (txt, keys) => txt.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
      const parts = l.split("|").map((x) => x.trim());
      const obj = {};
      keys.forEach((k, i) => { obj[k] = parts[i] || ""; });
      return obj;
    });
    try {
      await apiFetch("/api/freelancers/me/profile", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          headline: $("fpHeadline").value.trim(),
          category: $("fpCategory").value,
          experience_years: Number($("fpExp").value || 0),
          hourly_rate: Number($("fpRate").value || 0),
          availability: $("fpAvail").value,
          skills: ($("fpSkills").value || "").split(",").map((s) => s.trim()).filter(Boolean),
          bio: $("fpBio").value.trim(),
          portfolio: parseLines($("fpPortfolio").value, ["title", "summary", "url"]),
          certificates: parseLines($("fpCerts").value, ["title", "issuer", "year"]),
        }),
      });
      $("fpMsg").textContent = `✓ Profile saved to ${window.__briefreadyDbLabel || "database"}!`;
    } catch (err) { $("fpMsg").textContent = err.message; }
  }

  /* ---------- Real-Time Messaging (WebSocket + Serverless REST Polling) ---------- */

  function stopMsgTimers() {
    if (msgPollTimer) {
      clearInterval(msgPollTimer);
      msgPollTimer = null;
    }
    if (wsReconnectTimer) {
      clearTimeout(wsReconnectTimer);
      wsReconnectTimer = null;
    }
  }

  function closeActiveWs() {
    stopMsgTimers();
    wsReconnectAttempts = 0;
    if (activeWs) {
      const ws = activeWs;
      activeWs = null;
      ws.onopen = null;
      ws.onclose = null;
      ws.onerror = null;
      ws.onmessage = null;
      try { ws.close(); } catch (_) {}
    }
  }

  function loadRazorpayCheckoutScript() {
    if (window.Razorpay) return Promise.resolve(true);
    return new Promise((resolve) => {
      const s = document.createElement("script");
      s.src = "https://checkout.razorpay.com/v1/checkout.js";
      s.onload = () => resolve(true);
      s.onerror = () => resolve(false);
      document.head.appendChild(s);
    });
  }

  async function openRazorpayTestCheckout(tx, projectId) {
    const notice = $("msNotice");
    const ck = tx.checkout;
    if (!ck || !ck.key_id || !ck.order_id) {
      if (notice) notice.textContent = `[${tx.status}] ${tx.note}`;
      return;
    }
    const loaded = await loadRazorpayCheckoutScript();
    if (!loaded || !window.Razorpay) {
      if (notice) notice.textContent = `Order created (${ck.order_id}), but Razorpay Checkout script could not load. Complete payment only via verified Test Mode checkout.`;
      return;
    }
    const rzp = new window.Razorpay({
      key: ck.key_id,
      amount: ck.amount,
      currency: ck.currency,
      name: ck.name || "BriefReady (Test Mode)",
      description: ck.description || "Milestone Test Payment",
      order_id: ck.order_id,
      handler: async (resp) => {
        try {
          const verified = await apiFetch("/api/payments/razorpay/verify", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              tx_id: tx.id,
              razorpay_order_id: resp.razorpay_order_id,
              razorpay_payment_id: resp.razorpay_payment_id,
              razorpay_signature: resp.razorpay_signature,
            }),
          });
          if (verified && verified.verified) {
            if (notice) notice.textContent = "✓ Razorpay Test Mode payment verified server-side.";
            openProjectModal(projectId);
          }
        } catch (err) {
          if (notice) notice.textContent = `Verification failed: ${err.message}`;
        }
      },
    });
    rzp.open();
  }

  function appendChatBubble(m) {
    const thread = $("msgThread");
    if (!thread) return;
    if (m && m.id !== undefined && m.id !== null) {
      const key = String(m.id);
      if (seenMsgIds.has(key)) return;
      seenMsgIds.add(key);
    }
    const emptyHint = thread.querySelector(".msg-empty-hint");
    if (emptyHint) emptyHint.remove();
    const isMe = currentUser && m.sender_id === currentUser.id;
    const cleanAtt = m.attachment_url ? safeUrl(m.attachment_url) : "";
    const att = cleanAtt
      ? `<div style="margin-top:4px"><button class="btn-sm auth-file-dl" type="button" data-url="${esc(cleanAtt)}" data-name="${esc(m.attachment_name || "file")}">📎 ${esc(m.attachment_name || "file")}</button></div>`
      : "";
    const div = document.createElement("div");
    div.className = `msg-bubble ${isMe ? "me" : "them"}`;
    div.innerHTML = `<div class="small muted">${esc(m.sender_name || "")} · ${esc((m.created_at || "").replace("T", " ").slice(0, 16))}</div><div>${esc(m.body)}</div>${att}`;
    div.querySelectorAll(".auth-file-dl").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (typeof downloadAuthenticatedFile === "function") {
          downloadAuthenticatedFile(btn.dataset.url, btn.dataset.name);
        }
      });
    });
    thread.appendChild(div);
    thread.scrollTop = thread.scrollHeight;
  }

  function startRestPolling(convId, statusText) {
    if (msgPollTimer) return;
    if ($("msgWsStatus") && statusText) $("msgWsStatus").textContent = statusText;
    msgPollTimer = setInterval(async () => {
      const viewEl = $("viewMessages");
      if (!currentUser || activeConvId !== convId || !viewEl || viewEl.classList.contains("hidden")) {
        stopMsgTimers();
        return;
      }
      try {
        const msgs = await apiFetch(`/api/conversations/${encodeURIComponent(convId)}/messages`);
        if (activeConvId === convId) msgs.forEach(appendChatBubble);
      } catch (_) {}
    }, MSG_POLL_INTERVAL_MS);
  }

  function connectChatWebSocket(convId) {
    if (activeConvId !== convId) return;
    if (window.__briefreadyWsSupported === false) {
      startRestPolling(convId, "● Live sync via REST polling (WebSocket unavailable on serverless)");
      return;
    }
    const statusEl = $("msgWsStatus");
    if (statusEl) statusEl.textContent = wsReconnectAttempts > 0 ? "Reconnecting…" : "Connecting…";
    try {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${proto}://${location.host}/ws/chat/${encodeURIComponent(convId)}?token=${encodeURIComponent(getSessionToken())}`);
      activeWs = ws;
      ws.onopen = () => {
        if (activeWs !== ws || activeConvId !== convId) return;
        wsReconnectAttempts = 0;
        if (msgPollTimer) { clearInterval(msgPollTimer); msgPollTimer = null; }
        if ($("msgWsStatus")) $("msgWsStatus").textContent = "● Live WebSocket Connected";
      };
      ws.onerror = () => {
        if (activeWs !== ws) return;
        if ($("msgWsStatus")) $("msgWsStatus").textContent = "Disconnected — switching to REST polling";
      };
      ws.onclose = () => {
        if (activeWs !== ws || activeConvId !== convId) return;
        activeWs = null;
        startRestPolling(convId, "Disconnected (REST polling active)");
        if (wsReconnectAttempts < MAX_WS_RECONNECTS) {
          wsReconnectAttempts += 1;
          const delay = 1500 * wsReconnectAttempts;
          wsReconnectTimer = setTimeout(() => {
            wsReconnectTimer = null;
            connectChatWebSocket(convId);
          }, delay);
        }
      };
      ws.onmessage = (ev) => {
        try {
          const data = JSON.parse(ev.data);
          if (data.type === "message" && data.message) appendChatBubble(data.message);
        } catch (_) {}
      };
    } catch (_) {
      startRestPolling(convId, "Disconnected (REST polling active)");
    }
  }

  async function selectConversation(convId) {
    activeConvId = convId;
    seenMsgIds = new Set();
    closeActiveWs();
    $("msgBodyInput").disabled = false;
    $("msgSendBtn").disabled = false;
    $("msgAiDraftBtn").disabled = false;
    $("msgThread").innerHTML = "";
    try {
      const msgs = await apiFetch(`/api/conversations/${encodeURIComponent(convId)}/messages`);
      msgs.forEach(appendChatBubble);
      if (!msgs.length) $("msgThread").innerHTML = '<p class="muted small msg-empty-hint">No messages yet. Say hello!</p>';
      $("msgActiveTitle").textContent = "Active Project Chat";
      connectChatWebSocket(convId);
      loadConversations();
    } catch (err) {
      if ($("msgWsStatus")) $("msgWsStatus").textContent = "Disconnected";
      $("msgThread").innerHTML = `<p class="error">${esc(err.message)}</p>`;
    }
  }

  async function loadConversations() {
    if (!currentUser) {
      $("msgConvList").innerHTML = '<p class="muted small">Sign in to view conversations.</p>';
      return;
    }
    try {
      const convs = await apiFetch("/api/conversations");
      const totalUnread = convs.reduce((s, c) => s + (c.unread_count || 0), 0);
      const badge = $("msgBadge");
      if (badge) {
        badge.textContent = String(totalUnread);
        badge.classList.toggle("hidden", totalUnread <= 0);
      }
      $("msgConvList").innerHTML = convs.length ? convs.map((c) => {
        const peer = currentUser.id === c.client_id ? c.freelancer_name : c.client_name;
        return `<button type="button" class="msg-conv-item ${c.id === activeConvId ? "active" : ""}" data-id="${esc(c.id)}">
          <strong>${esc(peer)}</strong> ${c.unread_count ? `<span class="nav-badge">${c.unread_count}</span>` : ""}
          <div class="small muted">${esc(c.project_title || "Direct chat")}</div>
          <div class="small muted" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(c.last_message || "No messages yet")}</div>
        </button>`;
      }).join("") : '<p class="muted small">No conversations yet. Hire a freelancer or message from a project.</p>';
      $("msgConvList").querySelectorAll(".msg-conv-item").forEach((b) => b.addEventListener("click", () => selectConversation(b.dataset.id)));
    } catch (_) {}
  }

  /* ---------- Admin Dashboard ---------- */

  async function loadAdminDashboard() {
    if (!isAdmin()) return;
    try {
      const data = await apiFetch("/api/admin/dashboard");
      const a = data.analytics;
      $("adStats").innerHTML = `
        <div class="stat"><span class="stat-icon purple-icon">U</span><strong>${a.total_users}</strong><small>USERS</small></div>
        <div class="stat"><span class="stat-icon cyan-icon">C</span><strong>${a.clients}</strong><small>CLIENTS</small></div>
        <div class="stat"><span class="stat-icon green">F</span><strong>${a.freelancers}</strong><small>FREELANCERS</small></div>
        <div class="stat"><span class="stat-icon yellow">◈</span><strong>${a.projects_total}</strong><small>PROJECTS</small></div>
        <div class="stat"><span class="stat-icon red">⚑</span><strong>${a.open_disputes}</strong><small>OPEN DISPUTES</small></div>
      `;
      $("adUsersList").innerHTML = data.users.map((u) => `
        <div class="history-row">
          <div><strong>${esc(u.full_name)}</strong> <span class="role-pill ${u.role === "client" ? "role-client" : "role-user"}">${esc(u.role.toUpperCase())}</span>
            <div class="history-meta">${esc(u.email)} ${u.is_suspended ? "· <strong>SUSPENDED</strong>" : ""}</div></div>
          ${u.id !== currentUser.id ? `<button class="btn-sm ad-susp-btn ${u.is_suspended ? "confirm-yes-sm" : "btn-danger"}" data-uid="${esc(u.id)}" data-sus="${u.is_suspended ? "0" : "1"}" type="button">${u.is_suspended ? "Restore" : "Suspend"}</button>` : ""}
        </div>
      `).join("");
      $("adUsersList").querySelectorAll(".ad-susp-btn").forEach((b) => b.addEventListener("click", async () => {
        await apiFetch(`/api/admin/users/${encodeURIComponent(b.dataset.uid)}/suspend`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ suspend: b.dataset.sus === "1" }),
        });
        loadAdminDashboard();
      }));

      $("adDisputesList").innerHTML = data.disputes.length ? data.disputes.map((d) => `
        <div class="panel-item">
          <div class="item-top"><strong>${esc(d.reason)}</strong><span class="status ${d.status === "resolved" ? "confirmed" : "high"}">${esc(d.status.toUpperCase())}</span></div>
          <div class="small muted">${esc(d.target_type)}: ${esc(d.target_id)} · by ${esc(d.reporter_name)}</div>
          <div style="display:flex;gap:6px;margin-top:6px">
            <button class="btn-sm confirm-yes-sm ad-dsp-btn" data-id="${esc(d.id)}" data-st="resolved" type="button">Resolve</button>
            <button class="btn-sm ad-dsp-btn" data-id="${esc(d.id)}" data-st="dismissed" type="button">Dismiss</button>
          </div>
        </div>
      `).join("") : '<p class="muted small">No reports or disputes open.</p>';
      $("adDisputesList").querySelectorAll(".ad-dsp-btn").forEach((b) => b.addEventListener("click", async () => {
        await apiFetch(`/api/admin/disputes/${encodeURIComponent(b.dataset.id)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: b.dataset.st, admin_note: `Updated via Admin Panel` }),
        });
        loadAdminDashboard();
      }));

      $("adProjectsList").innerHTML = data.projects.map((p) => `
        <div class="history-row">
          <div><strong>${esc(p.title)}</strong><div class="history-meta">${esc(p.category)} · ${esc(p.status.toUpperCase())} · Client: ${esc(p.client_name)}</div></div>
          <button class="btn-sm btn-danger ad-delp-btn" data-id="${esc(p.id)}" type="button">Delete</button>
        </div>
      `).join("");
      $("adProjectsList").querySelectorAll(".ad-delp-btn").forEach((b) => b.addEventListener("click", async () => {
        if (!confirm("Permanently remove this listing?")) return;
        await apiFetch(`/api/admin/projects/${encodeURIComponent(b.dataset.id)}`, { method: "DELETE" });
        loadAdminDashboard();
      }));

      $("adActivityList").innerHTML = data.recent_activity.map((ev) => `
        <div class="small muted" style="padding:4px 0"><strong>[${esc(ev.kind.toUpperCase())}]</strong> ${esc(ev.title)} — ${esc(ev.status)} (${esc((ev.at || "").replace("T", " ").slice(0, 16))})</div>
      `).join("");
    } catch (err) {
      $("adStats").innerHTML = `<p class="error">${esc(err.message)}</p>`;
    }
  }

  /* ---------- Team / User Dashboard ---------- */

  async function loadTeamDashboard() {
    if (!currentUser || currentUser.role !== "user") return;
    if ($("tdError")) $("tdError").textContent = "";
    try {
      const [projects, wfDash] = await Promise.all([
        apiFetch("/api/projects"),
        apiFetch("/api/workflow"),
      ]);
      const wfs = wfDash.workflows || [];
      const pendingWf = wfs.filter((w) => w.status === "awaiting_freelancer" || w.status === "awaiting_approval").length;
      const approvedWf = wfs.filter((w) => w.status === "approved").length;
      const avgScore = projects.length
        ? Math.round(projects.reduce((s, p) => s + Number(p.readiness_score || 0), 0) / projects.length)
        : 0;
      $("tdStats").innerHTML = `
        <div class="stat"><span class="stat-icon purple-icon">▣</span><strong>${projects.length}</strong><small>SAVED ANALYSES</small></div>
        <div class="stat"><span class="stat-icon cyan-icon">⇄</span><strong>${wfs.length}</strong><small>WORKFLOWS</small></div>
        <div class="stat"><span class="stat-icon yellow">!</span><strong>${pendingWf}</strong><small>NEEDS REVIEW</small></div>
        <div class="stat"><span class="stat-icon green">✓</span><strong>${approvedWf}</strong><small>APPROVED</small></div>
        <div class="stat"><span class="stat-icon green">%</span><strong>${avgScore}</strong><small>AVG READINESS</small></div>
      `;
      $("tdProjectsList").innerHTML = projects.length ? projects.slice(0, 6).map((p) => `
        <div class="history-row">
          <div>
            <strong>${esc(p.project_name)}</strong>
            <div class="history-meta">${esc(p.language_name)} · Readiness ${p.readiness_score}/100 · ${esc(p.analysis_mode)}</div>
          </div>
          <button class="btn-sm td-open-hist" type="button">Open History</button>
        </div>
      `).join("") : '<p class="muted small">No saved analyses yet. Start a New Analysis to evaluate client requirements.</p>';
      $("tdProjectsList").querySelectorAll(".td-open-hist").forEach((b) => b.addEventListener("click", () => showView("history")));

      $("tdWorkflowList").innerHTML = wfs.length ? wfs.slice(0, 6).map((w) => `
        <div class="history-row">
          <div>
            <strong>${esc(w.project_name)}</strong>
            <div class="history-meta">${esc(w.status.toUpperCase())} · Client: ${esc(w.client_name)}</div>
          </div>
          <button class="btn-sm td-open-wf" type="button">Review</button>
        </div>
      `).join("") : '<p class="muted small">No clarification workflows assigned to your team account yet.</p>';
      $("tdWorkflowList").querySelectorAll(".td-open-wf").forEach((b) => b.addEventListener("click", () => showView("workflow")));
    } catch (err) {
      if ($("tdError")) $("tdError").textContent = err.message;
    }
  }

  /* ---------- Project Owner Dashboard ---------- */

  async function loadOwnerDashboard() {
    await ensureCategories();
    if (!currentUser || currentUser.role !== "project_owner") return;
    if ($("odError")) $("odError").textContent = "";
    try {
      const [mine, txs, gw, wfDash] = await Promise.all([
        apiFetch("/api/marketplace/projects?mine=true"),
        apiFetch("/api/payments/transactions"),
        apiFetch("/api/payments/status"),
        apiFetch("/api/workflow"),
      ]);
      const wfs = wfDash.workflows || [];
      const openCnt = mine.filter((p) => p.status === "open").length;
      const activeCnt = mine.filter((p) => p.status === "in_progress").length;
      const propsCnt = mine.reduce((s, p) => s + (p.proposal_count || 0), 0);
      $("odStats").innerHTML = `
        <div class="stat"><span class="stat-icon purple-icon">◆</span><strong>${mine.length}</strong><small>OWNED PROJECTS</small></div>
        <div class="stat"><span class="stat-icon green">●</span><strong>${openCnt}</strong><small>OPEN</small></div>
        <div class="stat"><span class="stat-icon cyan-icon">⇄</span><strong>${activeCnt}</strong><small>IN PROGRESS</small></div>
        <div class="stat"><span class="stat-icon yellow">✉</span><strong>${propsCnt}</strong><small>PROPOSALS</small></div>
        <div class="stat"><span class="stat-icon green">₹</span><strong>${txs.length}</strong><small>PAYMENTS</small></div>
      `;
      if ($("odGwStatus")) $("odGwStatus").textContent = gw.active_gateway ? `SANDBOX: ${gw.active_gateway.toUpperCase()}` : "GATEWAY KEY NOT SET";
      $("odProjectsList").innerHTML = mine.length ? mine.map((p) => `
        <div class="history-row">
          <div>
            <strong>${esc(p.title)}</strong>
            <div class="history-meta">${esc(p.category)} · ${fmtMoney(p.budget_min, p.currency)}–${fmtMoney(p.budget_max, p.currency)} · <strong>${esc(p.status.toUpperCase())}</strong> · ${p.proposal_count} proposal(s)</div>
          </div>
          <button class="btn-sm od-open-btn" data-id="${esc(p.id)}" type="button">Manage</button>
        </div>
      `).join("") : '<p class="muted small">No project listings published yet.</p>';
      $("odProjectsList").querySelectorAll(".od-open-btn").forEach((b) => b.addEventListener("click", () => openProjectModal(b.dataset.id)));

      $("odWorkflowList").innerHTML = wfs.length ? wfs.slice(0, 6).map((w) => `
        <div class="history-row">
          <div>
            <strong>${esc(w.project_name)}</strong>
            <div class="history-meta">${esc(w.status.toUpperCase())} · Round ${w.round_number || 0}</div>
          </div>
          <button class="btn-sm od-wf-open" type="button">Open</button>
        </div>
      `).join("") : '<p class="muted small">No clarification workflows created yet.</p>';
      $("odWorkflowList").querySelectorAll(".od-wf-open").forEach((b) => b.addEventListener("click", () => showView("workflow")));

      $("odTransactionsList").innerHTML = txs.length ? txs.map((t) => `
        <div class="history-row"><div><strong>${esc(t.milestone_title)}</strong> <span class="muted small">(${esc(t.project_title)})</span><div class="history-meta">${fmtMoney(t.amount, t.currency)} · ${esc(t.gateway)} · <strong>${esc(t.status)}</strong></div></div><div class="small muted" style="max-width:340px">${esc(t.note)}</div></div>
      `).join("") : `<p class="muted small">${esc(gw.note)}</p>`;
    } catch (err) {
      if ($("odError")) $("odError").textContent = err.message;
    }
  }

  async function submitOwnerProject(publish) {
    $("odError").textContent = "";
    $("odSuccess").textContent = "";
    const title = ($("odTitle")?.value || "").trim();
    const desc = ($("odDesc")?.value || "").trim();
    if (title.length < 4) { $("odError").textContent = "Project title must be at least 4 characters."; return; }
    if (desc.length < 20) { $("odError").textContent = "Project description must be at least 20 characters."; return; }
    try {
      const skills = ($("odSkills").value || "").split(",").map((s) => s.trim()).filter(Boolean);
      const proj = await apiFetch("/api/marketplace/projects", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title,
          category: $("odCategory").value,
          budget_min: Number($("odBudgetMin").value || 0),
          budget_max: Number($("odBudgetMax").value || 0),
          currency: $("odCurrency").value,
          timeline_days: Number($("odTimeline").value || 14),
          skills,
          description: desc,
          publish,
          run_ai_analysis: $("odRunAi").checked,
        }),
      });
      $("odTitle").value = "";
      $("odDesc").value = "";
      $("odSkills").value = "";
      $("odSuccess").textContent = `✓ ${publish ? "Published" : "Saved draft"}: ${proj.title}`;
      loadOwnerDashboard();
    } catch (err) { $("odError").textContent = err.message; }
  }

  function onLogout() {
    closeActiveWs();
    activeConvId = null;
    seenMsgIds = new Set();
    pendingAttachment = null;
    [
      "tdStats", "tdProjectsList", "tdWorkflowList", "tdError",
      "cdStats", "cdProjectsList", "cdTransactionsList", "cdError", "cdSuccess",
      "odStats", "odProjectsList", "odWorkflowList", "odTransactionsList", "odError", "odSuccess",
      "fdStats", "fdActiveProjects", "fdProposalsList", "fdTransactionsList", "fpMsg",
      "adStats", "adUsersList", "adDisputesList", "adProjectsList", "adActivityList",
      "msgConvList", "msgThread",
    ].forEach((id) => { const el = $(id); if (el) el.innerHTML = ""; });
    if ($("msgBadge")) { $("msgBadge").textContent = "0"; $("msgBadge").classList.add("hidden"); }
    if ($("wfBadge")) { $("wfBadge").textContent = "0"; $("wfBadge").classList.add("hidden"); }
    if ($("msgActiveTitle")) $("msgActiveTitle").textContent = "Select a conversation";
    if ($("msgWsStatus")) $("msgWsStatus").textContent = "Disconnected";
    if ($("msgBodyInput")) $("msgBodyInput").disabled = true;
    if ($("msgSendBtn")) $("msgSendBtn").disabled = true;
    if ($("msgAiDraftBtn")) $("msgAiDraftBtn").disabled = true;
  }

  /* ---------- Event Wiring ---------- */

  $("mpApplyFilterBtn")?.addEventListener("click", loadMarketplace);
  $("mpPostShortcutBtn")?.addEventListener("click", () => {
    if (currentUser && currentUser.role === "project_owner") showView("owner_dash");
    else if (currentUser && currentUser.role === "client") showView("client_dash");
    else openLoginModal("project_owner");
  });
  $("mpModalCloseBtn")?.addEventListener("click", () => $("mpDetailModal")?.classList.add("hidden"));
  $("tdNewAnalysisBtn")?.addEventListener("click", () => showView("analyze"));
  $("tdRefreshBtn")?.addEventListener("click", loadTeamDashboard);
  $("tdViewHistoryBtn")?.addEventListener("click", () => showView("history"));
  $("tdViewWorkflowBtn")?.addEventListener("click", () => showView("workflow"));
  $("cdRefreshBtn")?.addEventListener("click", loadClientDashboard);
  $("cdPublishBtn")?.addEventListener("click", () => submitClientProject(true));
  $("cdSaveDraftBtn")?.addEventListener("click", () => submitClientProject(false));
  $("odWorkflowBtn")?.addEventListener("click", () => showView("workflow"));
  $("odRefreshBtn")?.addEventListener("click", loadOwnerDashboard);
  $("odPublishBtn")?.addEventListener("click", () => submitOwnerProject(true));
  $("odSaveDraftBtn")?.addEventListener("click", () => submitOwnerProject(false));
  $("fdRefreshBtn")?.addEventListener("click", loadFreelancerDashboard);
  $("fpSaveBtn")?.addEventListener("click", saveFreelancerProfile);
  $("msgRefreshBtn")?.addEventListener("click", loadConversations);
  $("adRefreshBtn")?.addEventListener("click", loadAdminDashboard);

  $("msgFileInput")?.addEventListener("change", async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    const fd = new FormData();
    fd.append("file", f);
    try {
      const meta = await apiFetch("/api/files/upload?context_type=chat", { method: "POST", body: fd });
      pendingAttachment = meta;
      $("msgFileLabel").textContent = `Ready to send: 📎 ${meta.original_name}`;
    } catch (err) { alert(err.message); }
  });

  $("msgForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!activeConvId) return;
    const body = ($("msgBodyInput")?.value || "").trim();
    if (!body && !pendingAttachment) return;
    const payload = {
      body,
      attachment_file_id: pendingAttachment?.id || null,
      attachment_name: pendingAttachment?.original_name || null,
    };
    $("msgBodyInput").value = "";
    pendingAttachment = null;
    $("msgFileLabel").textContent = "";
    try {
      if (activeWs && activeWs.readyState === WebSocket.OPEN) {
        activeWs.send(JSON.stringify(payload));
      } else {
        const msg = await apiFetch(`/api/conversations/${encodeURIComponent(activeConvId)}/messages`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        appendChatBubble(msg);
      }
    } catch (err) { alert(err.message); }
  });

  $("msgAiDraftBtn")?.addEventListener("click", async () => {
    const goal = prompt("What should this message say? (e.g. confirm milestone timeline or request clarification)");
    if (!goal) return;
    try {
      const res = await apiFetch("/api/ai/draft-message", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ context: $("msgThread").innerText.slice(-1000), goal, language: $("voiceLangSelect")?.value || "en-IN" }),
      });
      $("msgBodyInput").value = res.draft || "";
      const note = $("msgFileLabel");
      if (note) {
        if (res.llm_warning) {
          note.textContent = `⚠ Rule-based fallback draft (LLM error: ${res.llm_warning})`;
        } else if (res.is_llm_response) {
          note.textContent = `✦ Draft generated by ${res.engine} — review before sending.`;
        } else {
          note.textContent = "ℹ Rule-based draft template (no LLM key configured) — review before sending.";
        }
      }
    } catch (err) { alert(err.message); }
  });

  window.BriefReadyMarketplace = {
    loadMarketplace,
    loadTeamDashboard,
    loadOwnerDashboard,
    loadClientDashboard,
    loadFreelancerDashboard,
    loadConversations,
    loadAdminDashboard,
    ensureCategories,
    openProjectModal,
    onLogout,
  };
})();
