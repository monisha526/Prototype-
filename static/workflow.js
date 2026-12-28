/* BriefReady v2.1 — Client <-> Freelancer Approval Workflow UI
 * Implements the full loop:
 * 1. Client logs in -> Save project details as Draft (`draft`).
 * 2. Client submits Draft -> Auto-split into Confirmed & Unconfirmed (`awaiting_freelancer`).
 * 3. Freelancer reviews split -> adds suggestion/opinion & sends Unconfirmed questions (`questions_sent`).
 * 4. Client answers questions -> Re-split Confirmed vs Unconfirmed (`awaiting_approval`).
 * 5. User/Freelancer reviews & approves final split -> Final response delivered to BOTH (`approved`).
 */
(function () {
  "use strict";

  let cachedWorkflows = [];

  const STATUS_META = {
    draft: { label: "DRAFT", step: 1, cls: "pending" },
    awaiting_freelancer: { label: "SPLIT · FREELANCER REVIEW", step: 2, cls: "medium" },
    questions_sent: { label: "QUESTIONS SENT TO CLIENT", step: 3, cls: "ai_suggested" },
    awaiting_approval: { label: "RE-SPLIT · APPROVAL NEEDED", step: 4, cls: "high" },
    approved: { label: "APPROVED · FINAL RESPONSE SENT", step: 5, cls: "confirmed" },
  };

  function renderStepper(status) {
    const step = (STATUS_META[status] || STATUS_META.draft).step;
    const labels = ["Draft", "Split", "Review & Qs", "Re-Split & Approve", "Final Response"];
    return `<div class="wf-stepper">${labels.map((lbl, idx) => {
      const n = idx + 1;
      const cls = n < step ? "done" : n === step ? "current" : "";
      return `<span class="wf-step ${cls}"><i>${n < step ? "✓" : n}</i>${esc(lbl)}</span>`;
    }).join("")}</div>`;
  }

  function updateSidebarBadge(count) {
    const badge = $("wfBadge");
    if (!badge) return;
    if (count > 0) {
      badge.textContent = count > 99 ? "99+" : String(count);
      badge.classList.remove("hidden");
    } else {
      badge.classList.add("hidden");
    }
  }

  function resetDraftForm() {
    $("wfEditId").value = "";
    $("wfProjectName").value = "";
    $("wfBudgetHint").value = "";
    $("wfTimelineHint").value = "";
    $("wfDetailsText").value = "";
    $("wfFreelancerEmail").value = "";
    $("wfDraftFormTitle").textContent = "1. Save Your Project Details as Draft";
    $("wfDraftCancelEditBtn")?.classList.add("hidden");
    $("wfDraftError").textContent = "";
    $("wfDraftSuccess").textContent = "";
  }

  function loadDraftIntoForm(wf) {
    $("wfEditId").value = wf.id;
    $("wfProjectName").value = wf.project_name || "";
    $("wfBudgetHint").value = wf.budget_hint || "";
    $("wfTimelineHint").value = wf.timeline_hint || "";
    $("wfDetailsText").value = wf.details_text || "";
    $("wfFreelancerEmail").value = wf.freelancer_email || "";
    $("wfDraftFormTitle").textContent = `Editing Draft: ${wf.project_name}`;
    $("wfDraftCancelEditBtn")?.classList.remove("hidden");
    $("wfDraftError").textContent = "";
    $("wfDraftSuccess").textContent = "";
    $("wfDraftCard")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function renderNotifications(notifs) {
    const panel = $("wfNotifPanel");
    const list = $("wfNotifList");
    if (!panel || !list) return;
    if (!notifs || !notifs.length) {
      panel.classList.add("hidden");
      return;
    }
    panel.classList.remove("hidden");
    list.innerHTML = notifs.slice(0, 8).map((n) => `
      <div class="wf-notif ${n.is_read ? "" : "unread"}">
        <div>
          <strong>${n.is_read ? "" : "● "}${esc(n.title)}</strong>
          <div class="small muted">${esc(n.message)}</div>
        </div>
        <span class="small muted">${esc((n.created_at || "").replace("T", " ").slice(0, 16))}</span>
      </div>
    `).join("");
  }

  function isReviewerRole(user) {
    return Boolean(user && (user.role === "user" || user.role === "freelancer" || user.role === "admin"));
  }

  function renderAnswerBadge(it) {
    if (it.is_excluded) return '<span class="status excluded">OUT OF SCOPE</span>';
    if (it.freelancer_verified || (it.bucket === "confirmed" && it.answer_status === "verified")) {
      return '<span class="status verified">VERIFIED</span>';
    }
    if (it.answer_status === "answered") return '<span class="status ai_suggested">ANSWERED · VERIFY</span>';
    if (it.answer_status === "needs_clarification") return '<span class="status needs_clarification">NEEDS CLARIFICATION</span>';
    return '<span class="status pending">PENDING</span>';
  }

  function renderExcludedSection(wf, canVerify) {
    const excluded = wf.excluded_items || [];
    if (!excluded.length) return "";
    return `
      <div class="wf-excluded-box">
        <h4>⊘ EXPLICITLY EXCLUDED / OUT OF SCOPE (${excluded.length})</h4>
        ${excluded.map((ex) => `
          <div class="wf-item" style="margin-top:6px">
            <div class="wf-item-head">
              <strong>${esc(ex.item)}</strong>
              ${canVerify && wf.status !== "approved"
                ? `<button class="btn-sm wf-verify-btn" data-wf="${esc(wf.id)}" data-item="${esc(ex.id)}" data-action="restore" type="button">Restore</button>`
                : '<span class="status excluded">EXCLUDED</span>'}
            </div>
            ${ex.evidence_quote ? `<div class="item-evidence" style="border-left-color:#38bdf8">“${esc(ex.evidence_quote)}”</div>` : ""}
            <div class="small muted">${esc(ex.reason)}</div>
          </div>
        `).join("")}
      </div>
    `;
  }

  function renderClarificationHistory(wf) {
    const entries = wf.clarification_history || [];
    if (!entries.length) return "";
    return `
      <details class="wf-log">
        <summary>Clarification History (${entries.length})</summary>
        <table class="wf-ch-table">
          <thead>
            <tr><th>Round</th><th>Item</th><th>Question</th><th>Client Reply</th><th>Status</th><th>Actor</th></tr>
          </thead>
          <tbody>
            ${entries.map((e) => `
              <tr>
                <td>R${e.round_number || 1}</td>
                <td><strong>${esc(e.item)}</strong></td>
                <td>${esc(e.question || "—")}</td>
                <td>${esc(e.client_answer || "—")}</td>
                <td>${e.freelancer_verified ? '<span class="status verified">VERIFIED</span>' : esc(String(e.answer_status || "pending").replace("_", " ").toUpperCase())}</td>
                <td class="muted">${esc(e.actor || "")}</td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </details>
    `;
  }

  function renderWorkflowCard(wf) {
    const meta = STATUS_META[wf.status] || STATUS_META.draft;
    const isClient = Boolean(currentUser && (currentUser.role === "client" || currentUser.role === "project_owner"));
    const isReviewer = isReviewerRole(currentUser);
    const qs = wf.question_summary || {};
    const excludedCount = (wf.excluded_items || []).length;

    const splitSummary = wf.status !== "draft" ? `
      <div class="wf-split-counts">
        <span class="status confirmed">CONFIRMED: ${wf.confirmed_items.length}</span>
        <span class="status unclear">UNCONFIRMED: ${wf.unconfirmed_items.length}</span>
        ${excludedCount ? `<span class="status excluded">EXCLUDED: ${excludedCount}</span>` : ""}
        <span class="tag">ROUND ${wf.round_number || 1}</span>
        <span class="tag suggest">${wf.readiness_score}% CLARITY</span>
      </div>
      <div class="wf-q-pills">
        <span class="status pending">PENDING: ${qs.pending ?? 0}</span>
        <span class="status ai_suggested">AWAITING VERIFY: ${qs.unverified_replies ?? 0}</span>
        <span class="status needs_clarification">NEEDS CLARIFICATION: ${qs.needs_clarification ?? 0}</span>
        <span class="status verified">VERIFIED: ${qs.verified ?? 0}</span>
      </div>
    ` : "";

    let bodyHtml = "";

    // 1. DRAFT (Client editing/submitting)
    if (wf.status === "draft") {
      bodyHtml = `
        <div class="wf-source-box">${esc(wf.details_text || "(No details saved yet — click Edit to add requirements.)")}</div>
        <div class="wf-meta-row">
          ${wf.budget_hint ? `<span>Budget: <strong>${esc(wf.budget_hint)}</strong></span>` : ""}
          ${wf.timeline_hint ? `<span>Timeline: <strong>${esc(wf.timeline_hint)}</strong></span>` : ""}
          <span>Target Freelancer: <strong>${esc(wf.freelancer_email || "Unassigned (Admin / Assign email)")}</strong></span>
        </div>
        ${isClient ? `
          <div class="wf-actions">
            <button class="btn-sm wf-edit-btn" data-id="${esc(wf.id)}" type="button">✎ Edit Draft</button>
            <button class="primary-btn wf-submit-btn" data-id="${esc(wf.id)}" type="button">Submit to Freelancer &amp; Split →</button>
            <button class="btn-sm btn-danger wf-del-btn" data-id="${esc(wf.id)}" type="button">Delete</button>
          </div>
        ` : ""}
      `;
    }

    // 2. AWAITING FREELANCER REVIEW (split done -> ask Freelancer for opinion & send Unconfirmed Qs)
    else if (wf.status === "awaiting_freelancer") {
      if (isReviewer) {
        const allItems = [...wf.confirmed_items, ...wf.unconfirmed_items];
        bodyHtml = `
          <div class="wf-source-box"><strong>Client Brief (Verbatim):</strong> ${esc(wf.details_text)}</div>
          <div class="wf-split-cols">
            <div class="wf-col wf-col-confirmed">
              <h4>✓ CONFIRMED (${wf.confirmed_items.length})</h4>
              ${wf.confirmed_items.map((it) => `
                <div class="wf-item" data-item-id="${esc(it.id)}">
                  <div class="wf-item-head">
                    <strong>${esc(it.item)}</strong>
                    <select class="wf-bucket-sel" data-wf="${esc(wf.id)}" data-item="${esc(it.id)}">
                      <option value="confirmed" selected>Confirmed</option>
                      <option value="unconfirmed">Unconfirmed</option>
                    </select>
                  </div>
                  ${it.evidence_quote ? `<div class="item-evidence">“${esc(it.evidence_quote)}”</div>` : ""}
                  <input class="wf-sug-input" data-wf="${esc(wf.id)}" data-item="${esc(it.id)}" value="${esc(it.freelancer_suggestion)}" placeholder="Optional suggestion / opinion on this item…">
                  <input class="wf-q-input hidden" data-wf="${esc(wf.id)}" data-item="${esc(it.id)}" value="${esc(it.question)}" placeholder="Question for client if moved to Unconfirmed…">
                  <div class="wf-verify-row">
                    ${renderAnswerBadge(it)}
                    <button class="btn-sm wf-verify-btn" data-wf="${esc(wf.id)}" data-item="${esc(it.id)}" data-action="exclude" type="button">⊘ Out of Scope</button>
                  </div>
                </div>
              `).join("") || '<p class="muted small">None confirmed yet.</p>'}
            </div>
            <div class="wf-col wf-col-unconfirmed">
              <h4>? UNCONFIRMED (${wf.unconfirmed_items.length}) — Will ask Client</h4>
              ${wf.unconfirmed_items.map((it) => `
                <div class="wf-item" data-item-id="${esc(it.id)}">
                  <div class="wf-item-head">
                    <strong>${esc(it.item)}</strong>
                    <select class="wf-bucket-sel" data-wf="${esc(wf.id)}" data-item="${esc(it.id)}">
                      <option value="confirmed">Confirmed</option>
                      <option value="unconfirmed" selected>Unconfirmed</option>
                    </select>
                  </div>
                  <div class="small muted">${esc(it.reason)}</div>
                  <label class="wf-mini-lbl">QUESTION TO ASK CLIENT</label>
                  <input class="wf-q-input" data-wf="${esc(wf.id)}" data-item="${esc(it.id)}" value="${esc(it.question)}" placeholder="Question for client…">
                  <label class="wf-mini-lbl">FREELANCER SUGGESTION / OPINION</label>
                  <input class="wf-sug-input" data-wf="${esc(wf.id)}" data-item="${esc(it.id)}" value="${esc(it.freelancer_suggestion)}" placeholder="Your technical opinion or recommendation…">
                  <div class="wf-verify-row">
                    ${renderAnswerBadge(it)}
                    <button class="btn-sm wf-verify-btn" data-wf="${esc(wf.id)}" data-item="${esc(it.id)}" data-action="exclude" type="button">⊘ Out of Scope</button>
                  </div>
                </div>
              `).join("") || '<p class="muted small">All items are confirmed!</p>'}
            </div>
          </div>
          ${renderExcludedSection(wf, true)}
          <div style="margin-top:12px">
            <label class="wf-mini-lbl">OVERALL FREELANCER SUGGESTION / OPINION</label>
            <textarea class="wf-opinion-input" data-wf="${esc(wf.id)}" rows="3" placeholder="Share your overall opinion on scope, budget, timeline, or suggested approach…">${esc(wf.freelancer_opinion || "")}</textarea>
          </div>
          <div class="wf-actions">
            <button class="primary-btn wf-send-qs-btn" data-id="${esc(wf.id)}" type="button">Send Opinion &amp; Questions to Client →</button>
            ${allItems.length ? `<button class="ghost-btn wf-approve-btn" data-id="${esc(wf.id)}" type="button">Approve Directly ✓</button>` : ""}
            <button class="btn-sm wf-pdf-btn" data-id="${esc(wf.id)}" type="button">Export Draft PDF</button>
          </div>
        `;
      } else {
        bodyHtml = `
          <div class="notice">Your draft was submitted and automatically split into <strong>${wf.confirmed_items.length} Confirmed</strong>, <strong>${wf.unconfirmed_items.length} Unconfirmed</strong>, and <strong>${excludedCount} Excluded</strong> items. Waiting for the freelancer to share their suggestion/opinion and questions.</div>
          ${renderReadOnlySplit(wf)}
          ${renderExcludedSection(wf, false)}
        `;
      }
    }

    // 3. QUESTIONS SENT (Client answers Unconfirmed questions)
    else if (wf.status === "questions_sent") {
      if (isClient) {
        bodyHtml = `
          ${wf.freelancer_opinion ? `<div class="wf-opinion-box"><div class="eyebrow">FREELANCER SUGGESTION / OPINION</div><p style="margin:5px 0 0">${esc(wf.freelancer_opinion)}</p></div>` : ""}
          <div class="notice warn">Please answer the <strong>${wf.unconfirmed_items.length}</strong> unconfirmed question(s) below. Vague replies (like "ok", "maybe", "later", "TBD") will <strong>not</strong> be auto-confirmed — be specific so the freelancer can verify.</div>
          <div class="wf-qa-list">
            ${wf.unconfirmed_items.map((it) => `
              <div class="wf-qa-card">
                <div class="item-top">
                  <span class="item-name">${esc(it.item)}</span>
                  ${renderAnswerBadge(it)}
                </div>
                <div class="wf-q-text"><strong>Question:</strong> ${esc(it.question || `Please clarify ${it.item}.`)}</div>
                ${it.freelancer_suggestion ? `<div class="wf-sug-note"><strong>Freelancer suggestion:</strong> ${esc(it.freelancer_suggestion)}</div>` : ""}
                <input class="wf-answer-input" data-wf="${esc(wf.id)}" data-item="${esc(it.id)}" value="${esc(it.client_answer || "")}" placeholder="Type your specific answer here (e.g. Razorpay, 2 revision rounds, 4 weeks)…">
              </div>
            `).join("")}
          </div>
          ${renderExcludedSection(wf, false)}
          <div style="margin-top:10px">
            <label class="wf-mini-lbl">ANY EXTRA DETAILS OR CHANGES? (OPTIONAL)</label>
            <textarea class="wf-extra-notes" data-wf="${esc(wf.id)}" rows="2" placeholder="Add any additional requirement or clarification…">${esc(wf.client_extra_notes || "")}</textarea>
          </div>
          <div class="wf-actions">
            <button class="primary-btn wf-client-reply-btn" data-id="${esc(wf.id)}" type="button">Submit Responses to Freelancer →</button>
          </div>
        `;
      } else {
        bodyHtml = `
          <div class="notice">Questions &amp; your suggestion have been sent to <strong>${esc(wf.client_name)}</strong> (${esc(wf.client_email)}). Waiting for their replies.</div>
          ${wf.freelancer_opinion ? `<div class="wf-opinion-box"><div class="eyebrow">YOUR OPINION SENT</div><p style="margin:5px 0 0">${esc(wf.freelancer_opinion)}</p></div>` : ""}
          ${renderReadOnlySplit(wf)}
          ${renderExcludedSection(wf, false)}
        `;
      }
    }

    // 4. AWAITING APPROVAL (Re-split complete -> Freelancer verifies each answer & approves!)
    else if (wf.status === "awaiting_approval") {
      if (isReviewer) {
        bodyHtml = `
          <div class="notice suggest"><strong>Client replied!</strong> Concrete answers are flagged for your verification — vague answers stayed Unconfirmed. Use <strong>✓ Verify</strong>, <strong>↩ Ask Again</strong>, or <strong>⊘ Out of Scope</strong> on each item before approving the 12-section final brief.</div>
          <div class="wf-split-cols">
            <div class="wf-col wf-col-confirmed">
              <h4>✓ CONFIRMED / PENDING VERIFY (${wf.confirmed_items.length})</h4>
              ${wf.confirmed_items.map((it) => `
                <div class="wf-item">
                  <div class="wf-item-head">
                    <strong>${esc(it.item)}</strong>
                    <select class="wf-ovr-sel" data-wf="${esc(wf.id)}" data-item="${esc(it.id)}">
                      <option value="confirmed" selected>Confirmed</option>
                      <option value="unconfirmed">Unconfirmed</option>
                    </select>
                  </div>
                  ${it.client_answer ? `<div class="item-evidence"><strong>Client reply:</strong> ${esc(it.client_answer)}</div>` : (it.evidence_quote ? `<div class="item-evidence">“${esc(it.evidence_quote)}”</div>` : "")}
                  <div class="wf-verify-row">
                    ${renderAnswerBadge(it)}
                    ${!it.freelancer_verified ? `<button class="btn-sm wf-verify-btn active-accept" data-wf="${esc(wf.id)}" data-item="${esc(it.id)}" data-action="verify" type="button">✓ Verify</button>` : ""}
                    <button class="btn-sm wf-verify-btn" data-wf="${esc(wf.id)}" data-item="${esc(it.id)}" data-action="reject" type="button">↩ Ask Again</button>
                    <button class="btn-sm wf-verify-btn" data-wf="${esc(wf.id)}" data-item="${esc(it.id)}" data-action="exclude" type="button">⊘ Out of Scope</button>
                  </div>
                </div>
              `).join("") || '<p class="muted small">None confirmed yet.</p>'}
            </div>
            <div class="wf-col wf-col-unconfirmed">
              <h4>? STILL UNCONFIRMED (${wf.unconfirmed_items.length})</h4>
              ${wf.unconfirmed_items.map((it) => `
                <div class="wf-item">
                  <div class="wf-item-head">
                    <strong>${esc(it.item)}</strong>
                    <select class="wf-ovr-sel" data-wf="${esc(wf.id)}" data-item="${esc(it.id)}">
                      <option value="confirmed">Confirmed</option>
                      <option value="unconfirmed" selected>Unconfirmed</option>
                    </select>
                  </div>
                  <div class="small muted">${esc(it.reason)}</div>
                  ${it.client_answer ? `<div class="small" style="color:#fde68a;margin-top:4px"><strong>Tentative / vague reply:</strong> ${esc(it.client_answer)}</div>` : ""}
                  <div class="wf-verify-row">
                    ${renderAnswerBadge(it)}
                    <button class="btn-sm wf-verify-btn" data-wf="${esc(wf.id)}" data-item="${esc(it.id)}" data-action="verify" type="button">✓ Force Verify</button>
                    <button class="btn-sm wf-verify-btn" data-wf="${esc(wf.id)}" data-item="${esc(it.id)}" data-action="exclude" type="button">⊘ Out of Scope</button>
                  </div>
                </div>
              `).join("") || '<p class="muted small">Every item is confirmed!</p>'}
            </div>
          </div>
          ${renderExcludedSection(wf, true)}
          ${wf.client_extra_notes ? `<div class="wf-opinion-box" style="margin-top:10px"><div class="eyebrow">CLIENT EXTRA NOTES</div><p style="margin:4px 0 0">${esc(wf.client_extra_notes)}</p></div>` : ""}
          <div style="margin-top:12px">
            <label class="wf-mini-lbl">FINAL CLOSING / APPROVAL NOTE (INCLUDED IN FINAL BRIEF)</label>
            <textarea class="wf-closing-note" data-wf="${esc(wf.id)}" rows="2" placeholder="e.g. Approved for Phase 1 kickoff! Sharing timeline & invoice next."></textarea>
          </div>
          <div class="wf-actions">
            <button class="primary-btn wf-approve-btn" data-id="${esc(wf.id)}" type="button">✓ Approve &amp; Generate Final Brief</button>
            ${wf.unconfirmed_items.length ? `<button class="ghost-btn wf-reopen-qs-btn" data-id="${esc(wf.id)}" type="button">Ask Another Round of Questions</button>` : ""}
            <button class="btn-sm wf-pdf-btn" data-id="${esc(wf.id)}" type="button">Export Draft PDF</button>
          </div>
        `;
      } else {
        bodyHtml = `
          <div class="notice suggest">Thank you! Your responses have been processed into <strong>${wf.confirmed_items.length} Confirmed / Pending Verify</strong> and <strong>${wf.unconfirmed_items.length} Unconfirmed</strong> items. Waiting for the freelancer to verify &amp; approve the final brief.</div>
          ${renderReadOnlySplit(wf)}
          ${renderExcludedSection(wf, false)}
        `;
      }
    }

    // 5. APPROVED (Final 12-section brief delivered to both Freelancer & Client)
    else if (wf.status === "approved") {
      bodyHtml = `
        <div class="wf-final-box">
          <div class="panel-head" style="margin-bottom:8px">
            <strong style="color:#86efac">✓ Final Approved 12-Section Brief Delivered</strong>
            <div style="display:flex;gap:6px;flex-wrap:wrap">
              <button class="btn-sm wf-copy-final-btn" data-id="${esc(wf.id)}" type="button">Copy Brief</button>
              <button class="btn-sm wf-txt-final-btn" data-id="${esc(wf.id)}" type="button">Download TXT</button>
              <button class="primary-btn btn-compact wf-pdf-btn" data-id="${esc(wf.id)}" type="button">Export PDF</button>
            </div>
          </div>
          <pre class="wf-final-pre">${esc(wf.final_response_text)}</pre>
        </div>
      `;
    }

    const chHtml = renderClarificationHistory(wf);
    const logHtml = wf.history_log && wf.history_log.length
      ? `<details class="wf-log"><summary>Activity Timeline (${wf.history_log.length})</summary><ul>${wf.history_log.map((l) => `<li><strong>${esc(l.actor)}:</strong> ${esc(l.action)} <span class="muted">(${esc((l.at || "").replace("T", " ").slice(0, 16))})</span></li>`).join("")}</ul></details>`
      : "";

    return `
      <article class="panel wf-card" id="wfcard-${esc(wf.id)}">
        <div class="panel-head">
          <div>
            <h3 style="font-size:16px">${esc(wf.project_name)}</h3>
            <div class="small muted">Client: <strong>${esc(wf.client_name)}</strong> (${esc(wf.client_email)}) · Updated ${esc((wf.updated_at || "").replace("T", " ").slice(0, 16))}</div>
          </div>
          <span class="status ${esc(meta.cls)}">${esc(meta.label)}</span>
        </div>
        ${renderStepper(wf.status)}
        ${splitSummary}
        <div style="margin-top:12px">${bodyHtml}</div>
        ${chHtml}
        ${logHtml}
      </article>
    `;
  }

  function renderReadOnlySplit(wf) {
    return `
      <div class="wf-split-cols">
        <div class="wf-col wf-col-confirmed">
          <h4>✓ CONFIRMED (${wf.confirmed_items.length})</h4>
          ${wf.confirmed_items.map((it) => `
            <div class="wf-item">
              <div class="wf-item-head"><strong>${esc(it.item)}</strong>${renderAnswerBadge(it)}</div>
              ${it.client_answer ? `<div class="item-evidence">Reply: ${esc(it.client_answer)}</div>` : (it.evidence_quote ? `<div class="item-evidence">“${esc(it.evidence_quote)}”</div>` : "")}
            </div>
          `).join("") || '<p class="muted small">None yet.</p>'}
        </div>
        <div class="wf-col wf-col-unconfirmed">
          <h4>? UNCONFIRMED (${wf.unconfirmed_items.length})</h4>
          ${wf.unconfirmed_items.map((it) => `
            <div class="wf-item">
              <div class="wf-item-head"><strong>${esc(it.item)}</strong>${renderAnswerBadge(it)}</div>
              <div class="small muted">${esc(it.reason)}</div>
              ${it.freelancer_suggestion ? `<div class="wf-sug-note">Suggestion: ${esc(it.freelancer_suggestion)}</div>` : ""}
            </div>
          `).join("") || '<p class="muted small">None remaining.</p>'}
        </div>
      </div>
    `;
  }

  function wireCardActions() {
    document.querySelectorAll(".wf-edit-btn").forEach((b) => {
      b.addEventListener("click", () => {
        const wf = cachedWorkflows.find((x) => x.id === b.dataset.id);
        if (wf) loadDraftIntoForm(wf);
      });
    });

    document.querySelectorAll(".wf-del-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        if (!confirm("Delete this draft?")) return;
        try {
          await apiFetch(`/api/workflow/${encodeURIComponent(b.dataset.id)}`, { method: "DELETE" });
          await loadWorkflowDashboard();
        } catch (err) {
          alert(err.message);
        }
      });
    });

    document.querySelectorAll(".wf-submit-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        b.disabled = true;
        b.textContent = "Splitting & Submitting…";
        try {
          await apiFetch(`/api/workflow/drafts/${encodeURIComponent(b.dataset.id)}/submit`, { method: "POST" });
          await loadWorkflowDashboard();
        } catch (err) {
          alert(err.message);
          b.disabled = false;
          b.textContent = "Submit to Freelancer & Split →";
        }
      });
    });

    document.querySelectorAll(".wf-bucket-sel").forEach((sel) => {
      sel.addEventListener("change", () => {
        const card = sel.closest(".wf-item");
        const qInp = card?.querySelector(".wf-q-input");
        if (qInp) qInp.classList.toggle("hidden", sel.value === "confirmed");
      });
    });

    document.querySelectorAll(".wf-verify-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        const wfId = b.dataset.wf;
        const itemId = b.dataset.item;
        const action = b.dataset.action;
        let note = "";
        let question = "";
        if (action === "reject") {
          question = prompt("Optional follow-up question for the client:", "") || "";
          note = "Marked as needing clarification.";
        }
        b.disabled = true;
        try {
          await apiFetch(`/api/workflow/${encodeURIComponent(wfId)}/verify-item`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ item_id: itemId, action, note, question }),
          });
          await loadWorkflowDashboard();
        } catch (err) {
          alert(err.message);
          b.disabled = false;
        }
      });
    });

    document.querySelectorAll(".wf-send-qs-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        const wfId = b.dataset.id;
        const card = $(`wfcard-${wfId}`);
        const opinion = card?.querySelector(`.wf-opinion-input[data-wf="${wfId}"]`)?.value || "";
        const items = [];
        card?.querySelectorAll(`.wf-bucket-sel[data-wf="${wfId}"]`).forEach((sel) => {
          const itemId = sel.dataset.item;
          const sug = card.querySelector(`.wf-sug-input[data-wf="${wfId}"][data-item="${itemId}"]`)?.value || "";
          const q = card.querySelector(`.wf-q-input[data-wf="${wfId}"][data-item="${itemId}"]`)?.value || "";
          items.push({ item_id: itemId, bucket: sel.value, suggestion: sug, question: q });
        });
        b.disabled = true;
        b.textContent = "Sending…";
        try {
          await apiFetch(`/api/workflow/${encodeURIComponent(wfId)}/freelancer-review`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ overall_opinion: opinion, items }),
          });
          await loadWorkflowDashboard();
        } catch (err) {
          alert(err.message);
          b.disabled = false;
          b.textContent = "Send Opinion & Questions to Client →";
        }
      });
    });

    document.querySelectorAll(".wf-client-reply-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        const wfId = b.dataset.id;
        const card = $(`wfcard-${wfId}`);
        const answers = [];
        card?.querySelectorAll(`.wf-answer-input[data-wf="${wfId}"]`).forEach((inp) => {
          answers.push({ item_id: inp.dataset.item, answer: inp.value.trim() });
        });
        const extraNotes = card?.querySelector(`.wf-extra-notes[data-wf="${wfId}"]`)?.value || "";
        b.disabled = true;
        b.textContent = "Submitting…";
        try {
          await apiFetch(`/api/workflow/${encodeURIComponent(wfId)}/client-respond`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ answers, extra_notes: extraNotes }),
          });
          await loadWorkflowDashboard();
        } catch (err) {
          alert(err.message);
          b.disabled = false;
          b.textContent = "Submit Responses to Freelancer →";
        }
      });
    });

    document.querySelectorAll(".wf-approve-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        const wfId = b.dataset.id;
        const card = $(`wfcard-${wfId}`);
        const closingNote = card?.querySelector(`.wf-closing-note[data-wf="${wfId}"]`)?.value || "";
        const overrides = [];
        card?.querySelectorAll(`.wf-ovr-sel[data-wf="${wfId}"]`).forEach((sel) => {
          overrides.push({ item_id: sel.dataset.item, bucket: sel.value });
        });
        b.disabled = true;
        b.textContent = "Approving…";
        try {
          await apiFetch(`/api/workflow/${encodeURIComponent(wfId)}/approve`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ closing_note: closingNote, overrides }),
          });
          await loadWorkflowDashboard();
        } catch (err) {
          alert(err.message);
          b.disabled = false;
          b.textContent = "✓ Approve & Generate Final Brief";
        }
      });
    });

    document.querySelectorAll(".wf-reopen-qs-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        const wfId = b.dataset.id;
        const wf = cachedWorkflows.find((x) => x.id === wfId);
        if (!wf) return;
        const card = $(`wfcard-${wfId}`);
        const items = [...wf.confirmed_items, ...wf.unconfirmed_items].map((it) => {
          const ovr = card?.querySelector(`.wf-ovr-sel[data-wf="${wfId}"][data-item="${it.id}"]`)?.value || it.bucket;
          return { item_id: it.id, bucket: ovr, suggestion: it.freelancer_suggestion, question: it.question };
        });
        try {
          await apiFetch(`/api/workflow/${encodeURIComponent(wfId)}/freelancer-review`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ overall_opinion: wf.freelancer_opinion || "Follow-up clarification needed.", items }),
          });
          await loadWorkflowDashboard();
        } catch (err) {
          alert(err.message);
        }
      });
    });

    document.querySelectorAll(".wf-copy-final-btn").forEach((b) => {
      b.addEventListener("click", () => {
        const wf = cachedWorkflows.find((x) => x.id === b.dataset.id);
        if (wf && wf.final_response_text) {
          copyText(wf.final_response_text, b, "Copy Brief");
        }
      });
    });

    document.querySelectorAll(".wf-txt-final-btn").forEach((b) => {
      b.addEventListener("click", () => {
        const wf = cachedWorkflows.find((x) => x.id === b.dataset.id);
        if (wf && wf.final_response_text) {
          const slug = (wf.project_name || "brief").toLowerCase().replace(/[^a-z0-9]+/g, "-");
          if (typeof window.downloadTextFile === "function") {
            window.downloadTextFile(wf.final_response_text, `${slug}-final-brief.txt`);
          }
        }
      });
    });

    document.querySelectorAll(".wf-pdf-btn").forEach((b) => {
      b.addEventListener("click", () => {
        const wf = cachedWorkflows.find((x) => x.id === b.dataset.id);
        if (!wf) return;
        const slug = (wf.project_name || "brief").toLowerCase().replace(/[^a-z0-9]+/g, "-");
        downloadAuthenticatedFile(
          `/api/workflow/${encodeURIComponent(wf.id)}/export-pdf`,
          `${slug}-workflow-brief.pdf`,
        );
      });
    });
  }

  async function loadWorkflowDashboard() {
    const guestBox = $("wfGuestNotice");
    const draftCard = $("wfDraftCard");
    const list = $("wfList");
    const notifPanel = $("wfNotifPanel");

    if (!currentUser) {
      guestBox?.classList.remove("hidden");
      draftCard?.classList.add("hidden");
      notifPanel?.classList.add("hidden");
      if (list) list.innerHTML = "";
      updateSidebarBadge(0);
      return;
    }

    guestBox?.classList.add("hidden");
    const isClient = currentUser.role === "client" || currentUser.role === "project_owner";
    draftCard?.classList.toggle("hidden", !isClient);

    try {
      const data = await apiFetch("/api/workflow");
      cachedWorkflows = data.workflows || [];
      updateSidebarBadge(data.unread_count || 0);
      renderNotifications(data.notifications || []);

      if (!cachedWorkflows.length) {
        list.innerHTML = `<div class="panel"><p class="muted">${isClient
          ? "No drafts or workflows yet. Enter your project details above and click <strong>Save as Draft</strong> or <strong>Save &amp; Submit to Freelancer</strong>."
          : "No submitted client workflows yet. When a Client submits a draft assigned to you, it will appear here split into Confirmed, Unconfirmed &amp; Excluded items."}</p></div>`;
        return;
      }
      list.innerHTML = cachedWorkflows.map(renderWorkflowCard).join("");
      wireCardActions();
    } catch (err) {
      list.innerHTML = `<div class="panel"><p class="error">${esc(err.message)}</p></div>`;
    }
  }

  async function saveDraft(andSubmit) {
    $("wfDraftError").textContent = "";
    $("wfDraftSuccess").textContent = "";
    const projectName = ($("wfProjectName")?.value || "").trim();
    const detailsText = ($("wfDetailsText")?.value || "").trim();
    const budgetHint = ($("wfBudgetHint")?.value || "").trim();
    const timelineHint = ($("wfTimelineHint")?.value || "").trim();
    const freelancerEmail = ($("wfFreelancerEmail")?.value || "").trim();
    const workflowId = ($("wfEditId")?.value || "").trim() || null;

    if (projectName.length < 2) {
      $("wfDraftError").textContent = "Please enter a project title (at least 2 characters).";
      return;
    }
    if (andSubmit && detailsText.length < 20) {
      $("wfDraftError").textContent = "Please enter at least 20 characters of project details before submitting to the freelancer.";
      return;
    }

    try {
      const saved = await apiFetch("/api/workflow/drafts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          workflow_id: workflowId,
          project_name: projectName,
          details_text: detailsText,
          budget_hint: budgetHint,
          timeline_hint: timelineHint,
          freelancer_email: freelancerEmail,
        }),
      });
      if (andSubmit) {
        await apiFetch(`/api/workflow/drafts/${encodeURIComponent(saved.id)}/submit`, { method: "POST" });
        resetDraftForm();
        $("wfDraftSuccess").textContent = "✓ Submitted! Automatically split into Confirmed, Unconfirmed & Excluded and sent to the Freelancer.";
      } else {
        resetDraftForm();
        $("wfDraftSuccess").textContent = `✓ Saved "${saved.project_name}" as a private Draft.`;
      }
      await loadWorkflowDashboard();
    } catch (err) {
      $("wfDraftError").textContent = err.message;
    }
  }

  async function refreshBadgeOnly() {
    if (!currentUser) {
      updateSidebarBadge(0);
      return;
    }
    try {
      const data = await apiFetch("/api/workflow");
      updateSidebarBadge(data.unread_count || 0);
    } catch (_) {}
  }

  // Wire static buttons
  $("wfSaveDraftBtn")?.addEventListener("click", () => saveDraft(false));
  $("wfSubmitDraftBtn")?.addEventListener("click", () => saveDraft(true));
  $("wfDraftCancelEditBtn")?.addEventListener("click", resetDraftForm);
  $("wfRefreshBtn")?.addEventListener("click", loadWorkflowDashboard);
  $("wfLoginClientBtn")?.addEventListener("click", () => openLoginModal("client"));
  $("wfLoginUserBtn")?.addEventListener("click", () => openLoginModal("freelancer"));
  $("wfMarkReadBtn")?.addEventListener("click", async () => {
    try {
      await apiFetch("/api/workflow/notifications/read", { method: "POST" });
      await loadWorkflowDashboard();
    } catch (_) {}
  });

  window.BriefReadyWorkflow = {
    load: loadWorkflowDashboard,
    refreshBadge: refreshBadgeOnly,
  };
})();
