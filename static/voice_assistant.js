/* BriefReady v2 — Upgraded Voice Assistant Controller
 * Integrates with BriefReadyVoiceCore (voice_core.js) and existing app.js globals.
 * Features:
 * - Natural English, Tanglish & Tamil command matching
 * - Multilingual summary & question TTS reading (EN / TA / Tanglish / HI / ES / FR)
 * - Real-time voice activity meter (AudioContext AnalyserNode + CSS fallback)
 * - Pause / Resume / Stop controls for BOTH speech output and dictation
 * - Explicit confirmation gate before destructive actions (clear_brief, delete_project)
 * - Microphone permission monitoring & actionable error recovery with bounded retry
 * - Honest command execution (never claims success unless the action actually succeeded)
 */
(function () {
  "use strict";

  const Core = window.BriefReadyVoiceCore;
  if (!Core) {
    console.error("BriefReadyVoiceCore failed to load before voice_assistant.js");
    return;
  }

  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition || null;
  const MAX_AUTO_RETRIES = 4;
  const CONFIRM_TIMEOUT_MS = 25_000;
  const TTS_ECHO_GUARD_MS = 350;

  const state = {
    phase: "idle", // idle | listening | processing | speaking | paused | confirm | error
    mode: null, // dictate | command | confirm | assistant | null
    recognition: null,
    activeTurn: null, // Core.createTurnBuffer instance
    stopRequested: false,
    echoGuardTimer: null,
    waitTickInterval: null,
    waitDeadline: 0,
    waitTotalMs: 0,
    dictationBase: "",
    dictationPaused: false,
    ttsPaused: false,
    ttsActive: false,
    lastMode: "command",
    lastError: null,
    retryCount: 0,
    retryTimer: null,
    pendingAction: null, // { intent, label, run: async () => ({ ok, message, spoken }) }
    confirmTimer: null,
    confirmInterval: null,
    confirmSecondsLeft: 0,
    micPermission: "unknown", // granted | prompt | denied | missing | busy | insecure | unsupported | unknown
    audioVerified: false,
    sessionSeq: 0,
    audioCtx: null,
    audioStream: null,
    analyser: null,
    meterRaf: null,
  };

  function getSelectedWaitMs() {
    const val = $("vaWaitSelect")?.value || "standard";
    if (val in Core.WAIT_PROFILES) return Core.WAIT_PROFILES[val];
    const parsed = Number(val);
    return Number.isFinite(parsed) && parsed >= 0 ? parsed : Core.WAIT_PROFILES.standard;
  }

  function clearWaitCountdown() {
    if (state.waitTickInterval) {
      clearInterval(state.waitTickInterval);
      state.waitTickInterval = null;
    }
    state.waitDeadline = 0;
    state.waitTotalMs = 0;
    const bar = $("vaSilenceBar");
    if (bar) bar.style.width = "0%";
    const hint = $("vaWaitHint");
    if (hint) hint.textContent = "";
  }

  function startWaitCountdown(ms) {
    clearWaitCountdown();
    if (!ms || ms <= 0) {
      const hint = $("vaWaitHint");
      if (hint) hint.textContent = "Manual mode — tap “Done Speaking” when finished.";
      return;
    }
    state.waitTotalMs = ms;
    state.waitDeadline = Date.now() + ms;
    const updateTick = () => {
      const left = Math.max(0, state.waitDeadline - Date.now());
      const pct = Math.max(0, Math.min(100, (left / ms) * 100));
      const bar = $("vaSilenceBar");
      if (bar) bar.style.width = `${pct}%`;
      const hint = $("vaWaitHint");
      if (hint) {
        hint.textContent = left > 0
          ? `Waiting for you to finish… sending after ${(left / 1000).toFixed(1)}s pause (or tap Done).`
          : "Finalizing…";
      }
      if (left <= 0) clearWaitCountdown();
    };
    updateTick();
    state.waitTickInterval = setInterval(updateTick, 120);
  }

  /* ---------- UI State & Voice Activity Indicators ---------- */

  const PHASE_LABELS = {
    idle: "IDLE",
    listening: "LISTENING",
    processing: "PROCESSING",
    speaking: "SPEAKING",
    paused: "PAUSED",
    confirm: "CONFIRM NEEDED",
    error: "ERROR",
  };

  function setPhase(phase, message) {
    state.phase = phase;
    const label = PHASE_LABELS[phase] || phase.toUpperCase();

    const badge = $("vaStatusBadge");
    if (badge) {
      badge.textContent = label;
      badge.className = `va-status-badge phase-${phase}`;
    }
    const inlineBadge = $("voiceInlineBadge");
    if (inlineBadge) {
      inlineBadge.textContent = label;
      inlineBadge.className = `va-status-badge phase-${phase}`;
    }
    if (typeof message === "string") {
      if ($("vaTranscript")) $("vaTranscript").textContent = message;
      if ($("voiceInlineStatus")) $("voiceInlineStatus").textContent = message;
    }

    const isListening = phase === "listening";
    const isSpeaking = phase === "speaking";
    const isPaused = phase === "paused";
    const isError = phase === "error";

    $("vaFab")?.classList.toggle("listening", isListening);
    $("vaFab")?.classList.toggle("speaking", isSpeaking);
    $("vaFab")?.classList.toggle("paused", isPaused);

    $("micDictateBtn")?.classList.toggle("listening", isListening && state.mode === "dictate");
    $("vaDictateBtn")?.classList.toggle("listening", isListening && state.mode === "dictate");
    $("vaCommandBtn")?.classList.toggle("listening", isListening && (state.mode === "command" || state.mode === "confirm"));
    $("aiVoiceBtn")?.classList.toggle("listening", isListening && state.mode === "assistant");

    if ($("micDictateBtn")) {
      $("micDictateBtn").textContent = isListening && state.mode === "dictate"
        ? "■ Stop dictation"
        : state.dictationPaused ? "▶ Resume dictation" : "🎙 Speak brief";
    }
    if ($("vaDictateBtn")) {
      $("vaDictateBtn").textContent = isListening && state.mode === "dictate"
        ? "Stop Dictation"
        : state.dictationPaused ? "Resume Dictation" : "Dictate Brief";
    }
    if ($("vaCommandBtn")) {
      $("vaCommandBtn").textContent = isListening && state.mode === "command"
        ? "Listening… (tap Done to send)"
        : state.mode === "confirm" && isListening
          ? "Listening for Yes / No…"
          : "Listen & Speak";
    }

    // Done Speaking button enabled when actively listening with a turn buffer
    const canFinishTurn = isListening && Boolean(state.activeTurn);
    if ($("vaDoneBtn")) $("vaDoneBtn").disabled = !canFinishTurn;
    if ($("inlineDoneBtn")) $("inlineDoneBtn").disabled = !canFinishTurn;

    // Pause / Resume / Stop button states
    const canPause = (isSpeaking && !state.ttsPaused) || (isListening && state.mode === "dictate");
    const canResume = state.ttsPaused || state.dictationPaused;
    if ($("vaPauseBtn")) $("vaPauseBtn").disabled = !canPause;
    if ($("vaResumeBtn")) $("vaResumeBtn").disabled = !canResume;
    if ($("vaStopAllBtn")) $("vaStopAllBtn").disabled = !(isListening || isSpeaking || isPaused || state.pendingAction);
    if ($("vaRetryBtn")) $("vaRetryBtn").classList.toggle("hidden", !isError);

    // Inline mini playback buttons
    if ($("inlinePauseBtn")) $("inlinePauseBtn").disabled = !canPause;
    if ($("inlineResumeBtn")) $("inlineResumeBtn").disabled = !canResume;
    if ($("inlineStopBtn")) $("inlineStopBtn").disabled = !(isListening || isSpeaking || isPaused);

    // Waveform animation states
    document.querySelectorAll(".va-wave").forEach((el) => {
      el.classList.toggle("active", isListening || isSpeaking);
      el.classList.toggle("mode-speak", isSpeaking);
      el.classList.toggle("mode-listen", isListening);
    });
  }

  function getSupportReport() {
    const isSecure = typeof window.isSecureContext === "boolean" ? window.isSecureContext : true;
    return Core.diagnoseVoiceSupport({
      hasSpeechRecognition: Boolean(SpeechRec),
      hasMediaDevices: Boolean(navigator.mediaDevices && typeof navigator.mediaDevices.getUserMedia === "function"),
      hasPermissionsApi: Boolean(navigator.permissions && typeof navigator.permissions.query === "function"),
      isSecureContext: isSecure,
    });
  }

  function updateMicPermBadge(status) {
    state.micPermission = status;
    const el = $("vaMicBadge");
    if (!el) return;
    const textMap = {
      granted: "MIC READY",
      prompt: "MIC PROMPT",
      denied: "MIC BLOCKED",
      missing: "NO MIC",
      busy: "MIC BUSY",
      insecure: "INSECURE ORIGIN",
      unsupported: "NO SPEECH API",
      unknown: "MIC CHECK",
    };
    el.textContent = textMap[status] || "MIC CHECK";
    el.className = `va-mic-badge mic-${status}`;
  }

  async function refreshMicPermission() {
    const support = getSupportReport();
    if (!support.ok) {
      updateMicPermBadge(support.badge || "unsupported");
      return support.badge || "unsupported";
    }
    if (!support.hasPermissionsApi) {
      updateMicPermBadge(state.audioVerified ? "granted" : "unknown");
      return state.audioVerified ? "granted" : "unknown";
    }
    try {
      const perm = await navigator.permissions.query({ name: "microphone" });
      updateMicPermBadge(perm.state);
      perm.onchange = () => {
        updateMicPermBadge(perm.state);
        if (perm.state === "granted") {
          if (state.phase === "error" && state.lastError && state.lastError.permissionDenied) {
            state.lastError = null;
            setPhase("idle", "Microphone permission granted! Click Listen & Speak or Dictate Brief to start.");
          }
        } else if (perm.state === "denied") {
          state.audioVerified = false;
          if (state.phase === "listening") {
            state.stopRequested = true;
            stopRecognitionOnly(false);
            const info = Core.classifySpeechError("not-allowed");
            state.lastError = info;
            setPhase("error", `${info.title}. ${info.recovery}`);
          }
        } else if (perm.state === "prompt") {
          state.audioVerified = false;
        }
      };
      return perm.state;
    } catch (_) {
      updateMicPermBadge(state.audioVerified ? "granted" : "unknown");
      return state.audioVerified ? "granted" : "unknown";
    }
  }

  /* ---------- Verified Microphone Access Probe (zero double-mic lock) ---------- */

  function stopStreamTracks(stream) {
    if (!stream) return;
    try {
      const tracks = typeof stream.getTracks === "function"
        ? stream.getTracks()
        : (typeof stream.getAudioTracks === "function" ? stream.getAudioTracks() : []);
      tracks.forEach((t) => {
        try { t.stop(); } catch (_) {}
      });
    } catch (_) {}
  }

  async function confirmMicrophoneAccess(mySessionId) {
    const support = getSupportReport();
    if (!support.ok) {
      updateMicPermBadge(support.badge || "unsupported");
      return {
        ok: false,
        cancelled: false,
        info: {
          title: support.title,
          recovery: support.recovery,
          badge: support.badge || "unsupported",
          permissionDenied: support.badge === "insecure",
          retryable: false,
        },
      };
    }

    let probeStream = null;
    try {
      probeStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (mySessionId !== state.sessionSeq) {
        stopStreamTracks(probeStream);
        return { ok: false, cancelled: true, info: null };
      }
      const audioTracks = typeof probeStream.getAudioTracks === "function"
        ? probeStream.getAudioTracks()
        : [];
      const hasLiveAudio = audioTracks.length > 0 && audioTracks.some((t) => !t.readyState || t.readyState === "live");
      stopStreamTracks(probeStream);
      probeStream = null;

      if (!hasLiveAudio) {
        const missingErr = { name: "NotFoundError", message: "No live audio track available" };
        const info = Core.classifyMediaError(missingErr);
        state.audioVerified = false;
        updateMicPermBadge(info.badge);
        return { ok: false, cancelled: false, info };
      }

      state.audioVerified = true;
      updateMicPermBadge("granted");
      return { ok: true, cancelled: false, info: null };
    } catch (err) {
      stopStreamTracks(probeStream);
      if (mySessionId !== state.sessionSeq) {
        return { ok: false, cancelled: true, info: null };
      }
      const info = Core.classifyMediaError(err);
      state.audioVerified = false;
      updateMicPermBadge(info.badge || "unknown");
      return { ok: false, cancelled: false, info };
    }
  }

  async function classifyAudioCaptureDevice() {
    if (!navigator.mediaDevices || typeof navigator.mediaDevices.enumerateDevices !== "function") {
      return null;
    }
    try {
      const devices = await navigator.mediaDevices.enumerateDevices();
      const hasMic = Array.isArray(devices) && devices.some((d) => d.kind === "audioinput");
      if (!hasMic) {
        return Core.classifyMediaError({ name: "NotFoundError" });
      }
      return Core.classifyMediaError({ name: "NotReadableError" });
    } catch (_) {
      return null;
    }
  }

  function stopAudioMeter() {
    if (state.meterRaf) {
      cancelAnimationFrame(state.meterRaf);
      state.meterRaf = null;
    }
    if (state.audioCtx) {
      try { state.audioCtx.close(); } catch (_) {}
      state.audioCtx = null;
    }
    if (state.audioStream) {
      stopStreamTracks(state.audioStream);
      state.audioStream = null;
    }
    state.analyser = null;
    document.querySelectorAll(".va-wave i").forEach((bar) => {
      bar.style.height = "";
    });
  }

  /* ---------- SpeechSynthesis Output (Pause / Resume / Stop) ---------- */

  function stopSpeaking() {
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    state.ttsActive = false;
    state.ttsPaused = false;
  }

  function speakText(text, langCode = "en-IN", onEndCallback = null, opts = {}) {
    if (!text || !("speechSynthesis" in window)) {
      if (onEndCallback) onEndCallback();
      return false;
    }
    stopSpeaking();
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = langCode;
    utter.rate = 0.98;

    // Pick best matching installed voice if available
    const voices = window.speechSynthesis.getVoices() || [];
    const exact = voices.find((v) => v.lang && v.lang.toLowerCase() === langCode.toLowerCase());
    const prefix = voices.find((v) => v.lang && v.lang.toLowerCase().startsWith(langCode.slice(0, 2).toLowerCase()));
    if (exact || prefix) utter.voice = exact || prefix;

    state.ttsActive = true;
    state.ttsPaused = false;

    const preservePhase = Boolean(opts.preservePhase);
    const preserveMessage = Boolean(opts.preserveMessage);

    utter.onstart = () => {
      if (preservePhase) {
        // Keep true badge (ERROR / CONFIRM NEEDED / IDLE) & message, still animate waveform & pause controls
        if ($("vaPauseBtn")) $("vaPauseBtn").disabled = false;
        if ($("vaStopAllBtn")) $("vaStopAllBtn").disabled = false;
        if ($("inlinePauseBtn")) $("inlinePauseBtn").disabled = false;
        if ($("inlineStopBtn")) $("inlineStopBtn").disabled = false;
        document.querySelectorAll(".va-wave").forEach((el) => {
          el.classList.add("active", "mode-speak");
        });
        return;
      }
      setPhase(
        "speaking",
        preserveMessage ? undefined : `Speaking (${langCode}): ${text.slice(0, 120)}${text.length > 120 ? "…" : ""}`
      );
    };
    utter.onpause = () => {
      state.ttsPaused = true;
      setPhase("paused", "Audio paused. Tap Resume to continue.");
    };
    utter.onresume = () => {
      state.ttsPaused = false;
      setPhase("speaking", `Resumed speaking (${langCode})…`);
    };
    utter.onend = () => {
      state.ttsActive = false;
      state.ttsPaused = false;
      if (preservePhase) {
        document.querySelectorAll(".va-wave").forEach((el) => {
          el.classList.remove("mode-speak");
          if (state.phase !== "listening") el.classList.remove("active");
        });
      } else if (state.phase === "speaking" || state.phase === "paused") {
        setPhase(
          state.pendingAction ? "confirm" : "idle",
          state.pendingAction ? $("vaTranscript").textContent : "Finished speaking."
        );
      }
      if (onEndCallback) onEndCallback();
    };
    utter.onerror = (ev) => {
      state.ttsActive = false;
      state.ttsPaused = false;
      if (ev && (ev.error === "interrupted" || ev.error === "canceled")) return;
      setPhase("error", `Audio playback error (${ev?.error || "unavailable"}). Check browser audio output.`);
    };

    try {
      window.speechSynthesis.speak(utter);
      return true;
    } catch (_) {
      state.ttsActive = false;
      return false;
    }
  }

  function pauseCurrent() {
    if (state.ttsActive && !state.ttsPaused && "speechSynthesis" in window) {
      window.speechSynthesis.pause();
      state.ttsPaused = true;
      setPhase("paused", "Audio paused. Tap Resume to continue speaking.");
      return { ok: true, message: "Audio paused." };
    }
    if (state.recognition && state.mode === "dictate") {
      state.dictationPaused = true;
      state.dictationBase = $("requestText").value.trim();
      stopRecognitionOnly();
      setPhase("paused", "Dictation paused. Your text is saved — tap Resume to keep dictating.");
      return { ok: true, message: "Dictation paused." };
    }
    return { ok: false, message: "Nothing active to pause right now." };
  }

  function resumeCurrent() {
    if (state.ttsPaused && "speechSynthesis" in window) {
      window.speechSynthesis.resume();
      state.ttsPaused = false;
      setPhase("speaking", "Resumed speaking…");
      return { ok: true, message: "Audio resumed." };
    }
    if (state.dictationPaused) {
      state.dictationPaused = false;
      startRecognition("dictate", { preserveBase: true });
      return { ok: true, message: "Dictation resumed." };
    }
    return { ok: false, message: "Nothing paused to resume." };
  }

  function stopAllVoice() {
    clearTimeout(state.retryTimer);
    state.retryTimer = null;
    state.dictationPaused = false;
    clearPendingConfirmation(false);
    stopRecognitionOnly();
    stopSpeaking();
    setPhase("idle", "Stopped. Ready when you are.");
  }

  /* ---------- Destructive Action Confirmation Gate ---------- */

  function clearPendingConfirmation(announce = false) {
    clearTimeout(state.confirmTimer);
    clearInterval(state.confirmInterval);
    state.confirmTimer = null;
    state.confirmInterval = null;
    state.pendingAction = null;
    state.confirmSecondsLeft = 0;
    const bar = $("vaConfirmBar");
    if (bar) bar.classList.add("hidden");
    if (announce) {
      setPhase("idle", "Action cancelled. Nothing was modified.");
    }
  }

  function requestDestructiveConfirmation(intent, label, actionFn) {
    clearPendingConfirmation(false);
    state.pendingAction = { intent, label, run: actionFn };
    state.confirmSecondsLeft = Math.round(CONFIRM_TIMEOUT_MS / 1000);

    const bar = $("vaConfirmBar");
    const msgEl = $("vaConfirmText");
    if (bar) bar.classList.remove("hidden");
    if (msgEl) {
      msgEl.textContent = `Confirm: ${label}? (${state.confirmSecondsLeft}s) — Say “yes / aam / சரி” or “no / vendaam / வேண்டாம்”.`;
    }

    setPhase("confirm", `Confirmation needed before: ${label}. Say yes/aam/சரி to confirm, or no/cancel to abort.`);

    state.confirmInterval = setInterval(() => {
      state.confirmSecondsLeft = Math.max(0, state.confirmSecondsLeft - 1);
      if (msgEl && state.pendingAction) {
        msgEl.textContent = `Confirm: ${label}? (${state.confirmSecondsLeft}s) — Say “yes / aam / சரி” or “no / vendaam / வேண்டாம்”.`;
      }
    }, 1000);

    state.confirmTimer = setTimeout(() => {
      if (state.pendingAction) {
        stopRecognitionOnly();
        clearPendingConfirmation(false);
        setPhase("idle", `Confirmation timed out. Cancelled “${label}” safely.`);
      }
    }, CONFIRM_TIMEOUT_MS);

    const lang = getActiveVoiceLang();
    const promptText = lang === "ta"
      ? `${label} செய்யவா? உறுதி செய்ய ஆமா அல்லது சரி எனச் சொல்லவும், ரத்து செய்ய வேண்டாம் எனச் சொல்லவும்.`
      : lang === "ta-Latn"
        ? `${label} pannava? Confirm panna aam illa seri sollunga, cancel panna vendaam sollunga.`
        : `Are you sure you want to ${label}? Say yes to confirm or no to cancel.`;
    const ttsLang = Core.TTS_LANG_MAP[lang] || "en-IN";
    speakText(promptText, ttsLang, () => {
      if (state.pendingAction) {
        clearTimeout(state.echoGuardTimer);
        state.echoGuardTimer = setTimeout(() => {
          if (state.pendingAction) startRecognition("confirm");
        }, TTS_ECHO_GUARD_MS);
      }
    }, { preservePhase: true });
  }

  async function executePendingConfirmation() {
    if (!state.pendingAction) return;
    const action = state.pendingAction;
    stopRecognitionOnly();
    clearPendingConfirmation(false);
    setPhase("processing", `Executing: ${action.label}…`);

    const outcome = await action.run();
    if (outcome.ok) {
      setPhase("idle", `✓ ${outcome.message}`);
      if (outcome.spoken) speakText(outcome.spoken, outcome.langCode || "en-IN", null, { preservePhase: true });
    } else {
      setPhase("error", `Could not complete: ${outcome.message}`);
      if (outcome.spoken) speakText(outcome.spoken, outcome.langCode || "en-IN", null, { preservePhase: true });
    }
  }

  /* ---------- Helpers ---------- */

  function getActiveVoiceLang() {
    const sel = $("voiceLangSelect")?.value || "en-IN";
    const ac = (typeof currentAnalysis !== "undefined" && currentAnalysis && currentAnalysis.language)
      ? currentAnalysis.language.code
      : "en";
    return Core.resolveOutputLang(sel, ac);
  }

  function readSummaryAloud() {
    if (!currentAnalysis) {
      const msg = "No analysis available yet. Load a demo or analyse a brief first.";
      setPhase("idle", msg);
      speakText(msg, "en-IN");
      return { ok: false, message: msg };
    }
    const lang = getActiveVoiceLang();
    const built = Core.buildMultilingualSummary(currentAnalysis, lang);
    speakText(built.text, built.langCode);
    return { ok: true, message: `Reading summary in ${lang}.` };
  }

  function readQuestionsAloud() {
    if (!currentAnalysis || !currentAnalysis.questions || !currentAnalysis.questions.length) {
      const msg = "No clarification questions yet. Run an analysis first.";
      setPhase("idle", msg);
      speakText(msg, "en-IN");
      return { ok: false, message: msg };
    }
    const lang = getActiveVoiceLang();
    const built = Core.buildQuestionsSpeech(currentAnalysis, lang);
    speakText(built.text, built.langCode);
    return { ok: true, message: `Reading questions in ${lang}.` };
  }

  /* ---------- Verified Command Execution (never claims fake success) ---------- */

  async function executeIntent(match, rawTranscript) {
    const { intent } = match;
    const outLang = getActiveVoiceLang();
    const outTts = Core.TTS_LANG_MAP[outLang] || "en-IN";

    // Route natural spoken questions (even if they mention "score", "budget", "conflicts") to BriefReady AI!
    if (
      typeof window.BriefReadyAI?.ask === "function" &&
      Core.isConversationalQuery(rawTranscript, match)
    ) {
      setPhase("processing", `Asking BriefReady AI: “${rawTranscript}”…`);
      const aiRes = await window.BriefReadyAI.ask(rawTranscript, { fromVoice: true });
      if (aiRes && aiRes.ok) {
        setPhase("idle", `BriefReady AI answered “${rawTranscript}”.`);
        return { ok: true, message: aiRes.reply || "Answered by BriefReady AI." };
      }
      if (intent === "unknown") {
        const msg = `Could not reach BriefReady AI for “${rawTranscript}”.`;
        setPhase("error", msg);
        return { ok: false, message: msg };
      }
    }

    if (intent === "unknown") {
      const msg = `Didn't understand “${rawTranscript}”. Try: analyse request, load demo, summary sollu, open risks, open budget, or ask a question about your brief.`;
      setPhase("idle", msg);
      return { ok: false, message: msg };
    }

    // Destructive actions ALWAYS go through confirmation first
    if (intent === "clear_brief") {
      if (!$("requestText").value.trim() && !$("fileName").textContent.trim()) {
        const msg = "Client message is already empty — nothing to clear.";
        setPhase("idle", msg);
        return { ok: true, message: msg };
      }
      requestDestructiveConfirmation("clear_brief", "clear the client message", async () => {
        $("clearBtn").click();
        const emptyNow = $("requestText").value.trim() === "";
        return emptyNow
          ? { ok: true, message: "Client message cleared.", spoken: "Client message cleared.", langCode: "en-IN" }
          : { ok: false, message: "Failed to clear the client message box." };
      });
      return { ok: true, message: "Awaiting confirmation to clear brief." };
    }

    if (intent === "delete_project") {
      if (!currentAnalysis || !currentAnalysis.project_id) {
        const msg = "No saved project is currently open to delete. Open a project from Project History first.";
        setPhase("idle", msg);
        speakText(msg, "en-IN");
        return { ok: false, message: msg };
      }
      const pid = currentAnalysis.project_id;
      const pname = currentAnalysis.project_name;
      requestDestructiveConfirmation("delete_project", `permanently delete project "${pname}"`, async () => {
        try {
          const res = await apiFetch(`/api/projects/${encodeURIComponent(pid)}`, { method: "DELETE" });
          if (!res || !res.deleted) {
            return { ok: false, message: `Server did not confirm deletion of ${pname}.` };
          }
          currentAnalysis = null;
          $("results").classList.add("hidden");
          if (!$("viewHistory").classList.contains("hidden")) {
            await loadProjectHistory();
          }
          return {
            ok: true,
            message: `Deleted project “${pname}” from SQLite history.`,
            spoken: `Project ${pname} has been deleted.`,
            langCode: "en-IN",
          };
        } catch (err) {
          return {
            ok: false,
            message: `Delete failed: ${err.message}`,
            spoken: "Could not delete the project.",
            langCode: "en-IN",
          };
        }
      });
      return { ok: true, message: `Awaiting confirmation to delete ${pname}.` };
    }

    setPhase("processing", `Running: ${intent.replace(/_/g, " ")}…`);

    switch (intent) {
      case "stop_all":
        stopAllVoice();
        return { ok: true, message: "Stopped." };

      case "pause_audio": {
        const r = pauseCurrent();
        if (!r.ok) setPhase("idle", r.message);
        return r;
      }

      case "resume_audio": {
        const r = resumeCurrent();
        if (!r.ok) setPhase("idle", r.message);
        return r;
      }

      case "dictate_brief":
        showView("analyze");
        $("requestText").scrollIntoView({ behavior: "smooth", block: "center" });
        startRecognition("dictate", { preserveBase: true });
        return { ok: true, message: "Dictation started." };

      case "load_demo":
      case "load_tamil_demo":
      case "load_tanglish_demo": {
        if (!presets || !presets.length) {
          const msg = "Demo presets are not loaded yet. Please wait a moment and retry.";
          setPhase("error", msg);
          return { ok: false, message: msg };
        }
        let target = presets[0];
        if (intent === "load_tamil_demo") {
          target = presets.find((p) => (p.language || "").toLowerCase() === "tamil") || presets[0];
        } else if (intent === "load_tanglish_demo") {
          target = presets.find((p) => (p.language || "").toLowerCase() === "tanglish") || presets[0];
        }
        $("projectName").value = target.project_name;
        $("requestText").value = target.text;
        $("fileName").textContent = `Preset: ${target.title}`;
        $("error").textContent = "";
        showView("analyze");
        const loaded = $("requestText").value.trim() === target.text.trim();
        if (!loaded) {
          setPhase("error", "Could not populate the demo preset text.");
          return { ok: false, message: "Failed to load preset." };
        }
        const msg = `✓ Loaded preset: ${target.title}. Say “analyse request” (or “analyse pannu”) to run it.`;
        setPhase("idle", msg);
        speakText(`Loaded ${target.title}.`, "en-IN", null, { preservePhase: true });
        return { ok: true, message: msg };
      }

      case "analyze_request": {
        showView("analyze");
        if (typeof runAnalysis !== "function") {
          setPhase("error", "Analysis function unavailable.");
          return { ok: false, message: "Analysis function unavailable." };
        }
        const res = await runAnalysis();
        if (!res.ok) {
          const msg = `Analysis failed: ${res.error}`;
          setPhase("error", msg);
          speakText(res.error, "en-IN", null, { preservePhase: true });
          return { ok: false, message: msg };
        }
        const msg = `✓ Analysis complete for ${res.data.project_name}. Readiness score: ${res.data.score}%.`;
        setPhase("idle", msg);
        const brief = Core.buildMultilingualSummary(res.data, outLang);
        speakText(brief.text, brief.langCode, null, { preservePhase: true });
        return { ok: true, message: msg };
      }

      case "read_summary":
        return readSummaryAloud();

      case "read_questions":
        return readQuestionsAloud();

      case "open_risks":
      case "open_budget":
      case "open_questions":
      case "open_recommendations":
      case "open_brief":
      case "open_evidence": {
        if (!currentAnalysis) {
          const msg = "Run an analysis first to view that section.";
          setPhase("idle", msg);
          speakText(msg, "en-IN");
          return { ok: false, message: msg };
        }
        const tabMap = {
          open_risks: ["tab-risks", "Conflicts, Tone & Risks"],
          open_budget: ["tab-budget", "Budget & Integrations"],
          open_questions: ["tab-comms", "Questions & Reply Pack"],
          open_recommendations: ["tab-scope", "Recommendations & Simulator"],
          open_brief: ["tab-brief", "Brief & Change Diff"],
          open_evidence: ["tab-evidence", "Evidence & Highlights"],
        };
        const [tabId, label] = tabMap[intent];
        showView("analyze");
        activateTab(tabId);
        $("results")?.scrollIntoView({ behavior: "smooth", block: "start" });
        const msg = `✓ Opened ${label}.`;
        setPhase("idle", msg);
        return { ok: true, message: msg };
      }

      case "open_history":
        showView("history");
        setPhase("idle", "✓ Opened Project History.");
        return { ok: true, message: "Opened Project History." };

      case "new_analysis":
        showView("analyze");
        $("workspace")?.scrollIntoView({ behavior: "smooth", block: "start" });
        setPhase("idle", "✓ Returned to New Analysis.");
        return { ok: true, message: "Returned to New Analysis." };

      case "help": {
        const msg =
          "Try English, Tanglish, or Tamil: “load demo”, “tamil demo”, “analyse pannu”, “summary sollu”, “kelvi padikku”, “risk kaatu”, “budget kaatu”, “pause”, “resume”, “clear” (asks confirmation), or “history kaatu”.";
        setPhase("idle", msg);
        speakText("You can speak in English, Tanglish, or Tamil. Try load demo, analyse request, read summary, open risks, or clear.", outTts);
        return { ok: true, message: msg };
      }

      default:
        setPhase("idle", `Unhandled command: ${intent}`);
        return { ok: false, message: `Unhandled command: ${intent}` };
    }
  }

  /* ---------- SpeechRecognition Engine (Waits Until Speaker Finishes) ---------- */

  function stopRecognitionOnly(keepTurn = false) {
    clearWaitCountdown();
    clearTimeout(state.echoGuardTimer);
    state.echoGuardTimer = null;
    if (state.recognition) {
      const rec = state.recognition;
      state.recognition = null;
      try { rec.stop(); } catch (_) {}
    }
    if (!keepTurn && state.activeTurn) {
      state.activeTurn.dispose();
      state.activeTurn = null;
    }
    if (!keepTurn) {
      state.sessionSeq += 1;
      state.mode = null;
      stopAudioMeter();
    }
  }

  function flushCurrentTurn() {
    if (state.mode === "dictate" && state.recognition) {
      state.stopRequested = true;
      state.dictationPaused = false;
      stopRecognitionOnly(false);
      setPhase("idle", "✓ Dictation saved. Review your brief and tap Analyse request.");
      return true;
    }
    if (!state.activeTurn) return false;
    if (!state.activeTurn.hasSpeech()) {
      setPhase("listening", "Still listening — I haven't heard any words yet. Take your time and speak!");
      return false;
    }
    state.stopRequested = true;
    state.activeTurn.flush();
    return true;
  }

  async function finalizeUtterance(mode, rawTranscript) {
    const heard = String(rawTranscript || "").replace(/\s+/g, " ").trim();
    state.stopRequested = true;
    stopRecognitionOnly(false);
    if (!heard) {
      setPhase("idle", "No speech captured. Tap Listen whenever you're ready.");
      return;
    }

    if (mode === "confirm") {
      const decision = Core.matchConfirmation(heard);
      if (decision === "confirm") {
        await executePendingConfirmation();
      } else if (decision === "cancel") {
        clearPendingConfirmation(true);
        speakText("Cancelled.", "en-IN");
      } else {
        clearPendingConfirmation(false);
        setPhase("idle", `Unclear confirmation (“${heard}”). Cancelled safely — nothing changed.`);
      }
      return;
    }

    if (mode === "assistant") {
      if (typeof window.BriefReadyAI?.ask === "function") {
        setPhase("processing", `Asking BriefReady AI: “${heard}”…`);
        const aiRes = await window.BriefReadyAI.ask(heard, { fromVoice: true });
        if (aiRes && aiRes.ok) {
          setPhase("idle", `BriefReady AI answered your question.`);
          return;
        }
      }
      setPhase("error", "BriefReady AI is unavailable right now. Please type your message in the AI chat.");
      return;
    }

    const bestMatch = Core.matchVoiceIntent(heard);
    await executeIntent(bestMatch, heard);
  }

  async function startRecognition(mode, options = {}) {
    clearTimeout(state.retryTimer);
    state.retryTimer = null;
    clearTimeout(state.echoGuardTimer);
    state.echoGuardTimer = null;

    const support = getSupportReport();
    if (!support.ok) {
      updateMicPermBadge(support.badge || "unsupported");
      state.lastMode = mode;
      state.lastError = {
        title: support.title,
        recovery: support.recovery,
        permissionDenied: support.badge === "insecure",
        retryable: false,
      };
      setPhase("error", `${support.title}. ${support.recovery}`);
      return;
    }

    // Clicking active button toggles stop / finish
    if (state.recognition && state.mode === mode && !options.isRetry && !options.isContinue) {
      if (mode === "dictate") {
        state.stopRequested = true;
        state.dictationPaused = false;
        stopRecognitionOnly(false);
        setPhase("idle", "Dictation stopped. Your text is preserved.");
      } else if (state.activeTurn && state.activeTurn.hasSpeech()) {
        flushCurrentTurn();
      } else {
        state.stopRequested = true;
        stopRecognitionOnly(false);
        setPhase("idle", "Listening stopped.");
      }
      return;
    }

    const isContinuation = Boolean(options.isContinue && state.activeTurn && !state.activeTurn.isClosed());
    if (!isContinuation) {
      stopRecognitionOnly(false);
      if (mode !== "confirm") clearPendingConfirmation(false);
      stopSpeaking();
    } else {
      stopRecognitionOnly(true);
    }

    const mySessionId = state.sessionSeq;
    const explicitRetry = Boolean(options.explicitRetry);

    // Step 1: Read-only permission check (never triggers browser prompt automatically)
    const permState = await refreshMicPermission();
    if (mySessionId !== state.sessionSeq) return;
    if (permState === "denied" && !explicitRetry && !isContinuation) {
      state.audioVerified = false;
      const info = Core.classifySpeechError("not-allowed");
      state.lastError = info;
      state.lastMode = mode;
      setPhase("error", `${info.title}. ${info.recovery}`);
      return;
    }

    // Step 2: Confirm actual microphone audio access via getUserMedia on user gesture / Retry
    // Probe stream is stopped immediately after confirming so SpeechRecognition never collides on Windows/Chrome.
    if (!isContinuation || !state.audioVerified) {
      state.lastMode = mode;
      setPhase(
        "processing",
        explicitRetry ? "Retrying microphone access…" : "Requesting microphone access…"
      );
      const access = await confirmMicrophoneAccess(mySessionId);
      if (access.cancelled || mySessionId !== state.sessionSeq) return;
      if (!access.ok) {
        state.lastError = access.info;
        state.lastMode = mode;
        setPhase("error", `${access.info.title}. ${access.info.recovery}`);
        return;
      }
    }

    if (!options.isRetry && !isContinuation) state.retryCount = 0;
    state.stopRequested = false;
    state.lastMode = mode;
    state.lastError = null;
    state.mode = mode;

    const rec = new SpeechRec();
    const selectedLang = $("voiceLangSelect")?.value || "en-IN";
    rec.lang = selectedLang;
    rec.interimResults = true;
    rec.maxAlternatives = 3;
    // CRITICAL FIX: always keep continuous=true so the browser does NOT cut off mid-sentence!
    rec.continuous = true;

    const preserve = Boolean((options.preserveBase || isContinuation) && state.dictationBase);
    let baseText = mode === "dictate"
      ? (preserve ? state.dictationBase : $("requestText").value.trim())
      : "";
    if (baseText) baseText += " ";
    let finalChunks = "";
    let processedFinalCount = 0;

    // Create silence-debounce turn buffer for non-dictate modes
    if (mode !== "dictate" && !isContinuation) {
      const silenceMs = mode === "confirm"
        ? Math.min(2500, getSelectedWaitMs() || 2500)
        : getSelectedWaitMs();
      state.activeTurn = Core.createTurnBuffer({
        silenceMs,
        setTimeout,
        clearTimeout,
        onCountdown: (ms) => startWaitCountdown(ms),
        onFinalize: (fullText) => finalizeUtterance(mode, fullText),
      });
    }

    const waitMs = getSelectedWaitMs();
    const waitLabel = waitMs > 0 ? `waits ${(waitMs / 1000).toFixed(1)}s after you pause` : "manual stop mode";
    const listeningMsg = mode === "dictate"
      ? `Listening (${rec.lang})… take your time speaking your full brief. Tap Stop or Done when finished.`
      : mode === "confirm"
        ? `Listening for Yes / No (${rec.lang})… take your time.`
        : mode === "assistant"
          ? `Ask BriefReady AI (${rec.lang})… I'll wait until you finish speaking (${waitLabel}).`
          : `Listening (${rec.lang})… speak naturally — I'll wait until you finish (${waitLabel}).`;

    state.recognition = rec;
    state.dictationPaused = false;
    if (!isContinuation) {
      setPhase("processing", "Starting speech recognition…");
    }

    rec.onstart = () => {
      if (state.recognition !== rec) return;
      updateMicPermBadge("granted");
      if (!isContinuation || state.phase !== "listening") {
        setPhase("listening", listeningMsg);
      }
    };

    rec.onresult = (event) => {
      let newFinal = "";
      let interim = "";
      for (let i = 0; i < event.results.length; i++) {
        const res = event.results[i];
        const t = (res && res[0] && res[0].transcript) || "";
        if (res.isFinal) {
          if (i >= processedFinalCount) {
            newFinal += t + " ";
            processedFinalCount = i + 1;
          }
          if (mode === "dictate" && i >= (event.resultIndex || 0)) {
            finalChunks += t + " ";
          }
        } else {
          interim += t;
        }
      }

      if (mode === "dictate") {
        const combined = (baseText + finalChunks + interim).trimStart();
        $("requestText").value = combined;
        state.dictationBase = combined.trim();
        setPhase("listening", `Dictating (${rec.lang}): ${interim || finalChunks.slice(-90) || "listening…"}`);
        return;
      }

      if (state.activeTurn) {
        const fullHeard = state.activeTurn.push(newFinal, interim);
        if (fullHeard) {
          state.retryCount = 0;
          setPhase("listening", `Heard: “${fullHeard}”`);
        }
      }
    };

    rec.onerror = async (event) => {
      if (state.recognition !== rec) return;
      const code = event?.error || "unknown";
      // In continuous wait mode, no-speech just means the speaker hasn't started yet — keep waiting!
      if (code === "no-speech" && mode === "dictate" && !state.stopRequested) {
        setPhase("listening", "Still listening… take your time speaking your brief.");
        return;
      }
      if (code === "aborted" && state.stopRequested) {
        return;
      }

      const hadTurnSpeech = Boolean(state.activeTurn && state.activeTurn.hasSpeech());
      if (code === "no-speech" && hadTurnSpeech && state.activeTurn) {
        // Speaker already finished talking before browser emitted no-speech — flush what they said!
        state.activeTurn.flush();
        return;
      }

      stopRecognitionOnly(false);
      let info = Core.classifySpeechError(code);
      if (code === "audio-capture") {
        state.audioVerified = false;
        const devInfo = await classifyAudioCaptureDevice();
        if (devInfo) info = devInfo;
      }
      state.lastError = info;
      if (info.permissionDenied) {
        state.audioVerified = false;
        updateMicPermBadge("denied");
      } else if (info.badge) {
        updateMicPermBadge(info.badge);
      }

      if (info.retryable && state.retryCount < MAX_AUTO_RETRIES && mode !== "dictate") {
        state.retryCount += 1;
        setPhase(
          "error",
          `${info.title}. ${info.recovery} (Auto-retry ${state.retryCount}/${MAX_AUTO_RETRIES})`
        );
        state.retryTimer = setTimeout(() => {
          startRecognition(mode, { isRetry: true, preserveBase: true });
        }, 1000);
        return;
      }

      if (mode === "confirm" && code === "no-speech") {
        clearPendingConfirmation(false);
        setPhase("idle", "No confirmation heard. Cancelled safely — nothing changed.");
        return;
      }

      setPhase("error", `${info.title}. ${info.recovery}`);
    };

    rec.onend = () => {
      if (state.recognition !== rec) return;

      // Seamless auto-continuation when browser stops mid-utterance before silence timer completes
      if (!state.stopRequested && !state.dictationPaused && state.phase === "listening") {
        if (mode === "dictate") {
          state.dictationBase = $("requestText").value.trim();
          state.recognition = null;
          setTimeout(() => {
            if (!state.stopRequested && !state.dictationPaused && state.phase === "listening") {
              startRecognition("dictate", { isContinue: true, preserveBase: true });
            }
          }, 150);
          return;
        }
        if (state.activeTurn && !state.activeTurn.isClosed()) {
          state.activeTurn.commitInterimOnRestart();
          state.recognition = null;
          setTimeout(() => {
            if (!state.stopRequested && state.activeTurn && !state.activeTurn.isClosed() && state.phase === "listening") {
              startRecognition(mode, { isContinue: true, preserveBase: true });
            }
          }, 150);
          return;
        }
      }

      stopRecognitionOnly(false);
      if (state.phase === "listening" || state.phase === "processing") {
        setPhase(
          state.pendingAction ? "confirm" : "idle",
          state.pendingAction ? "Still waiting for Yes / No confirmation." : "Voice session ended."
        );
      }
    };

    try {
      rec.start();
    } catch (err) {
      stopRecognitionOnly(false);
      state.audioVerified = false;
      const errInfo = err && err.name ? Core.classifyMediaError(err) : null;
      if (errInfo && errInfo.badge && errInfo.badge !== "unknown") {
        updateMicPermBadge(errInfo.badge);
        state.lastError = errInfo;
        setPhase("error", `${errInfo.title}. ${errInfo.recovery}`);
      } else {
        setPhase("error", `Could not start microphone: ${err.message}. Click Retry Microphone.`);
      }
    }
  }

  /* ---------- Event Wiring ---------- */

  $("micDictateBtn")?.addEventListener("click", () => {
    if (state.dictationPaused) resumeCurrent();
    else startRecognition("dictate", { preserveBase: false });
  });
  $("vaDictateBtn")?.addEventListener("click", () => {
    showView("analyze");
    $("requestText")?.scrollIntoView({ behavior: "smooth", block: "center" });
    if (state.dictationPaused) resumeCurrent();
    else startRecognition("dictate", { preserveBase: false });
  });
  $("vaCommandBtn")?.addEventListener("click", () => startRecognition("command"));
  $("vaDoneBtn")?.addEventListener("click", flushCurrentTurn);
  $("inlineDoneBtn")?.addEventListener("click", flushCurrentTurn);
  $("vaReadBtn")?.addEventListener("click", readSummaryAloud);
  $("speakSummaryBtn")?.addEventListener("click", readSummaryAloud);
  $("vaQuestionsBtn")?.addEventListener("click", readQuestionsAloud);
  $("vaHelpBtn")?.addEventListener("click", () => $("vaHintsBox")?.classList.toggle("hidden"));
  $("vaPauseBtn")?.addEventListener("click", pauseCurrent);
  $("vaResumeBtn")?.addEventListener("click", resumeCurrent);
  $("vaStopAllBtn")?.addEventListener("click", () => {
    state.stopRequested = true;
    stopAllVoice();
  });
  $("vaRetryBtn")?.addEventListener("click", () => {
    const retryMode = state.lastMode || "command";
    state.audioVerified = false;
    startRecognition(retryMode, {
      explicitRetry: true,
      preserveBase: retryMode === "dictate",
    });
  });
  $("vaMicBadge")?.addEventListener("click", () => { refreshMicPermission(); });

  $("inlinePauseBtn")?.addEventListener("click", pauseCurrent);
  $("inlineResumeBtn")?.addEventListener("click", resumeCurrent);
  $("inlineStopBtn")?.addEventListener("click", () => {
    state.stopRequested = true;
    stopAllVoice();
  });

  $("vaConfirmYesBtn")?.addEventListener("click", executePendingConfirmation);
  $("vaConfirmNoBtn")?.addEventListener("click", () => {
    state.stopRequested = true;
    stopRecognitionOnly(false);
    clearPendingConfirmation(true);
    speakText("Cancelled.", "en-IN");
  });

  $("vaFab")?.addEventListener("click", () => $("vaPanel")?.classList.toggle("hidden"));
  $("vaCloseBtn")?.addEventListener("click", () => $("vaPanel")?.classList.add("hidden"));

  // Expose bridge for the dedicated BriefReady AI Assistant drawer
  window.BriefReadyVoice = {
    speakText,
    stopSpeaking,
    startRecognition,
    refreshMicPermission,
    getSupportReport,
    flushCurrentTurn,
    getActiveVoiceLang,
    getPhase: () => state.phase,
    getMicPermission: () => state.micPermission,
  };

  // Initialize status & mic permission on load (read-only Permissions API check — NEVER prompts!)
  const initialSupport = getSupportReport();
  refreshMicPermission();
  setPhase(
    initialSupport.ok ? "idle" : "error",
    initialSupport.ok
      ? "Voice assistant ready — waits until you finish speaking (EN, Tanglish & Tamil)."
      : `${initialSupport.title}. ${initialSupport.recovery}`
  );
})();

