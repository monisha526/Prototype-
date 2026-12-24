/* BriefReady v2.1 — Dedicated BriefReady AI Assistant Drawer Controller
 * Connects directly to /api/assistant/chat & /api/assistant/history and
 * integrates seamlessly with the wait-for-speaker Voice Assistant (BriefReadyVoice).
 */
(function () {
  "use strict";

  const state = {
    open: false,
    busy: false,
    messages: [],
    lastProjectScope: null,
  };

  function currentProjectScope() {
    return (typeof currentAnalysis !== "undefined" && currentAnalysis && currentAnalysis.project_id)
      ? currentAnalysis.project_id
      : null;
  }

  function currentRole() {
    return (typeof currentUser !== "undefined" && currentUser && currentUser.role)
      ? currentUser.role
      : "user";
  }

  function formatRichText(raw) {
    // Escape HTML safely first, then apply minimal **bold** and *italic* + line breaks
    const safe = esc(raw || "");
    return safe
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*]+)\*/g, "<em>$1</em>")
      .replace(/\n/g, "<br>");
  }

  function getQuickPrompts() {
    if (currentRole() === "client") {
      return [
        "What is confirmed?",
        "Which questions need my reply?",
        "What is the budget & deadline?",
        "Any optional suggestions?",
      ];
    }
    return [
      "Summarize this project",
      "What are the conflicts?",
      "How do I raise the score?",
      "What details are missing?",
      "Draft a WhatsApp reply",
    ];
  }

  function renderQuickChips() {
    const el = $("aiQuickChips");
    if (!el) return;
    el.innerHTML = getQuickPrompts()
      .map((p) => `<button class="ai-chip" type="button" data-q="${esc(p)}">${esc(p)}</button>`)
      .join("");
    el.querySelectorAll(".ai-chip").forEach((btn) => {
      btn.addEventListener("click", () => askAssistant(btn.dataset.q));
    });
  }

  function runAssistantAction(act) {
    if (!act) return;
    if (act.action === "open_tab" && act.tab_id) {
      if (!currentAnalysis) {
        askAssistant("How do I start an analysis?");
        return;
      }
      showView("analyze");
      activateTab(act.tab_id);
      $("results")?.scrollIntoView({ behavior: "smooth", block: "start" });
      return;
    }
    if (act.action === "open_history") {
      showView("history");
      return;
    }
    if (act.action === "load_demo") {
      if (typeof presets !== "undefined" && presets.length) {
        const p = presets[0];
        $("projectName").value = p.project_name;
        $("requestText").value = p.text;
        $("fileName").textContent = `Preset: ${p.title}`;
        showView("analyze");
        $("requestText")?.scrollIntoView({ behavior: "smooth", block: "center" });
      }
      return;
    }
    if (act.action === "analyze_request") {
      if (typeof runAnalysis === "function") runAnalysis();
      return;
    }
    if (act.action === "copy_whatsapp") {
      const wa = $("waDraft")?.value || "";
      if (wa && typeof copyText === "function") {
        copyText(wa, $("aiSendBtn") || document.createElement("button"), "Send");
      }
      return;
    }
    if (act.action && act.action.startsWith("open_view:")) {
      showView(act.action.slice(10));
      return;
    }
    if (act.action && act.action.startsWith("ask:")) {
      askAssistant(act.action.slice(4));
    }
  }

  function renderMessages(messages) {
    const box = $("aiMessages");
    if (!box) return;
    if (!messages || !messages.length) {
      const roleLabel = currentRole() === "client" ? "Client Guide" : "Scoping Copilot";
      box.innerHTML = `
        <div class="ai-msg assistant">
          <strong>Hi! I'm BriefReady AI</strong> (${esc(roleLabel)}).<br>
          Ask me anything about your brief — typed or spoken. I'll wait until you finish speaking before answering!
        </div>
      `;
      return;
    }

    box.innerHTML = messages.map((m) => {
      const acts = Array.isArray(m.actions) && m.actions.length
        ? `<div class="ai-msg-actions">${m.actions.map((a, idx) =>
            `<button type="button" class="ai-action-btn" data-mid="${esc(m.id)}" data-aidx="${idx}">${esc(a.label)}</button>`
          ).join("")}</div>`
        : "";
      return `<div class="ai-msg ${esc(m.role)}">${formatRichText(m.content)}${acts}</div>`;
    }).join("");

    box.querySelectorAll(".ai-action-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const msg = messages.find((x) => String(x.id) === btn.dataset.mid);
        const act = msg && msg.actions ? msg.actions[Number(btn.dataset.aidx)] : null;
        runAssistantAction(act);
      });
    });
    box.scrollTop = box.scrollHeight;
  }

  function updateRoleHint() {
    const hint = $("aiRoleHint");
    if (!hint) return;
    if (currentRole() === "client") {
      hint.textContent = "Client guide mode";
    } else if (typeof currentUser !== "undefined" && currentUser) {
      hint.textContent = "Team / User mode";
    } else {
      hint.textContent = "Guest preview mode";
    }
  }

  async function loadHistory() {
    const scope = currentProjectScope();
    state.lastProjectScope = scope;
    updateRoleHint();
    renderQuickChips();
    try {
      const qs = scope ? `?project_id=${encodeURIComponent(scope)}` : "";
      const data = await apiFetch(`/api/assistant/history${qs}`);
      state.messages = data.messages || [];
      if ($("aiEngineBadge") && data.engine_label) {
        $("aiEngineBadge").textContent = data.engine_label;
      }
      renderMessages(state.messages);
    } catch (_) {
      renderMessages([]);
    }
  }

  function openPanel() {
    const panel = $("aiPanel");
    if (!panel) return;
    panel.classList.remove("hidden");
    state.open = true;
    loadHistory();
  }

  function togglePanel() {
    const panel = $("aiPanel");
    if (!panel) return;
    if (panel.classList.contains("hidden")) openPanel();
    else {
      panel.classList.add("hidden");
      state.open = false;
    }
  }

  async function askAssistant(rawMessage, opts = {}) {
    const text = String(rawMessage || "").trim();
    if (!text || state.busy) return { ok: false, error: "Empty message or busy." };

    if (!state.open && opts.fromVoice) {
      $("aiPanel")?.classList.remove("hidden");
      state.open = true;
    }

    state.busy = true;
    const sendBtn = $("aiSendBtn");
    if (sendBtn) {
      sendBtn.disabled = true;
      sendBtn.textContent = "…";
    }

    // Optimistic user bubble
    state.messages = [...state.messages, { id: `tmp-${Date.now()}`, role: "user", content: text, actions: [] }];
    renderMessages(state.messages);

    try {
      const pid = currentProjectScope();
      const lang = $("voiceLangSelect")?.value || "en-IN";
      const data = await apiFetch("/api/assistant/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: text,
          project_id: pid,
          language: lang,
          analysis_snapshot: currentAnalysis || null,
        }),
      });
      state.messages = data.history || [];
      if (data.llm_warning) {
        state.messages = [
          ...state.messages,
          {
            id: `warn-${Date.now()}`,
            role: "assistant",
            content: `⚠ **Live LLM unavailable — showing Rule-Based Fallback:** ${data.llm_warning}`,
            actions: [],
          },
        ];
      }
      if ($("aiEngineBadge") && data.engine_label) {
        $("aiEngineBadge").textContent = data.engine_label;
        $("aiEngineBadge").title = data.is_llm_response
          ? "Response came from live LLM API"
          : "Response came from local rule-based fallback (not a live LLM)";
      }
      renderMessages(state.messages);

      const shouldSpeak = Boolean($("aiAutoSpeak")?.checked) || Boolean(opts.fromVoice);
      if (shouldSpeak && window.BriefReadyVoice?.speakText && data.spoken_reply) {
        const ttsLang = data.language === "ta" ? "ta-IN" : data.language === "hi" ? "hi-IN" : "en-IN";
        window.BriefReadyVoice.speakText(data.spoken_reply, ttsLang, null, { preservePhase: true });
      }
      return { ok: true, reply: data.reply };
    } catch (err) {
      state.messages = [
        ...state.messages,
        { id: `err-${Date.now()}`, role: "assistant", content: `Error: ${err.message}`, actions: [] },
      ];
      renderMessages(state.messages);
      return { ok: false, error: err.message };
    } finally {
      state.busy = false;
      if (sendBtn) {
        sendBtn.disabled = false;
        sendBtn.textContent = "Send";
      }
    }
  }

  async function clearHistory() {
    const scope = currentProjectScope();
    const qs = scope ? `?project_id=${encodeURIComponent(scope)}` : "";
    try {
      await apiFetch(`/api/assistant/history${qs}`, { method: "DELETE" });
      state.messages = [];
      renderMessages([]);
    } catch (_) {}
  }

  /* ---------- Event Wiring ---------- */

  $("aiFab")?.addEventListener("click", togglePanel);
  $("topbarAiBtn")?.addEventListener("click", openPanel);
  $("navAssistant")?.addEventListener("click", openPanel);
  $("aiCloseBtn")?.addEventListener("click", () => {
    $("aiPanel")?.classList.add("hidden");
    state.open = false;
  });
  $("aiClearBtn")?.addEventListener("click", clearHistory);

  $("aiForm")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const inp = $("aiInput");
    const msg = (inp?.value || "").trim();
    if (!msg) return;
    inp.value = "";
    askAssistant(msg);
  });

  $("aiVoiceBtn")?.addEventListener("click", () => {
    if (window.BriefReadyVoice?.startRecognition) {
      window.BriefReadyVoice.startRecognition("assistant");
    } else {
      askAssistant("Voice is unavailable in this browser. How do I use BriefReady?");
    }
  });

  // Public API used by voice_assistant.js and app.js
  window.BriefReadyAI = {
    ask: askAssistant,
    open: openPanel,
    refreshContext: () => {
      updateRoleHint();
      renderQuickChips();
      if (state.open) loadHistory();
    },
  };

  renderQuickChips();
  updateRoleHint();
})();
