/* Automated tests for BriefReady v2 upgraded Voice Assistant (core + controller) */
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const Core = require("../static/voice_core.js");
const controllerSource = fs.readFileSync(
  path.join(__dirname, "..", "static", "voice_assistant.js"),
  "utf8"
);

/* ---------- Core Intent Matching: EN, Tanglish & Tamil ---------- */

test("English natural voice commands match accurately", () => {
  const cases = [
    ["Please analyse my request now", "analyze_request"],
    ["Hey BriefReady, run analysis", "analyze_request"],
    ["load demo brief please", "load_demo"],
    ["read summary aloud", "read_summary"],
    ["what is the score", "read_summary"],
    ["read clarification questions", "read_questions"],
    ["open questions", "open_questions"],
    ["show risks and conflicts", "open_risks"],
    ["open budget and hidden effort", "open_budget"],
    ["show optional features", "open_recommendations"],
    ["compare message diff", "open_brief"],
    ["show source highlighting", "open_evidence"],
    ["open project history", "open_history"],
    ["pause speaking please", "pause_audio"],
    ["resume reading", "resume_audio"],
    ["stop listening", "stop_all"],
    ["clear brief", "clear_brief"],
    ["delete this project", "delete_project"],
    ["help me what can you do", "help"],
    ["dictate brief", "dictate_brief"],
  ];
  for (const [phrase, expected] of cases) {
    const m = Core.matchVoiceIntent(phrase);
    assert.equal(m.intent, expected, `Expected "${phrase}" -> ${expected}, got ${m.intent} (${m.confidence})`);
    assert.ok(m.confidence >= 0.56, `Confidence too low for "${phrase}": ${m.confidence}`);
  }
});

test("Tanglish natural voice commands match accurately", () => {
  const cases = [
    ["bro analyse pannu", "analyze_request"],
    ["demo load pannu anna", "load_demo"],
    ["tanglish demo podu", "load_tanglish_demo"],
    ["summary sollu bro", "read_summary"],
    ["kelvi padikku", "read_questions"],
    ["kelvi kaatu", "open_questions"],
    ["risk kaatu machan", "open_risks"],
    ["budget kaatu", "open_budget"],
    ["suggestions kaatu", "open_recommendations"],
    ["brief kaatu", "open_brief"],
    ["history kaatu", "open_history"],
    ["pesuradha niruthu", "stop_all"],
    ["audio pause pannu", "pause_audio"],
    ["resume pannu", "resume_audio"],
    ["message clear pannu", "clear_brief"],
    ["project delete pannu", "delete_project"],
  ];
  for (const [phrase, expected] of cases) {
    const m = Core.matchVoiceIntent(phrase);
    assert.equal(m.intent, expected, `Expected Tanglish "${phrase}" -> ${expected}, got ${m.intent}`);
  }
});

test("Tamil native script voice commands match accurately", () => {
  const cases = [
    ["பகுப்பாய்வு செய்", "analyze_request"],
    ["டெமோ லோடு பண்ணு", "load_demo"],
    ["தமிழ் டெமோ", "load_tamil_demo"],
    ["சுருக்கம் சொல்லு", "read_summary"],
    ["கேள்விகளைப் படி", "read_questions"],
    ["ஆபத்து காட்டு", "open_risks"],
    ["பட்ஜெட் காட்டு", "open_budget"],
    ["பரிந்துரைகள் காட்டு", "open_recommendations"],
    ["வரலாறு காட்டு", "open_history"],
    ["ஆடியோ நிறுத்து", "stop_all"],
    ["பாஸ் பண்ணு", "pause_audio"],
    ["தொடரு", "resume_audio"],
    ["செய்தியை அழி", "clear_brief"],
    ["ப்ராஜெக்டை அழி", "delete_project"],
  ];
  for (const [phrase, expected] of cases) {
    const m = Core.matchVoiceIntent(phrase);
    assert.equal(m.intent, expected, `Expected Tamil "${phrase}" -> ${expected}, got ${m.intent}`);
  }
});

test("Fuzzy matching handles minor speech typos and rejects unknown gibberish", () => {
  const typo = Core.matchVoiceIntent("anlyse");
  assert.equal(typo.intent, "analyze_request");

  const unknown = Core.matchVoiceIntent("the weather outside is very sunny today");
  assert.equal(unknown.intent, "unknown");
  assert.equal(unknown.destructive, false);
});

test("Destructive flag only marks clear_brief and delete_project", () => {
  assert.equal(Core.matchVoiceIntent("clear brief").destructive, true);
  assert.equal(Core.matchVoiceIntent("delete project").destructive, true);
  assert.equal(Core.matchVoiceIntent("load demo").destructive, false);
  assert.equal(Core.matchVoiceIntent("read summary").destructive, false);
  assert.equal(Core.matchVoiceIntent("open risks").destructive, false);
});

test("Confirmation matcher supports English, Tanglish, and Tamil", () => {
  assert.equal(Core.matchConfirmation("yes confirm"), "confirm");
  assert.equal(Core.matchConfirmation("aam bro pannu"), "confirm");
  assert.equal(Core.matchConfirmation("ஆமா சரி"), "confirm");
  assert.equal(Core.matchConfirmation("no cancel it"), "cancel");
  assert.equal(Core.matchConfirmation("vendaam bro"), "cancel");
  assert.equal(Core.matchConfirmation("வேண்டாம் ரத்து"), "cancel");
  assert.equal(Core.matchConfirmation("banana laptop"), "unknown");
});

test("Multilingual summary and question speech builders work for EN, TA, Tanglish, HI", () => {
  const sample = {
    project_name: "Shop MVP",
    score: 54,
    language: { code: "ta" },
    confirmed: [{}, {}],
    unclear: [{}],
    conflict: [{}],
    missing: [{}, {}],
    contradictions: [{ title: "Budget vs scope mismatch" }],
    budget_effort: { amount: "₹15,000 (INR)", deadline: "10 days" },
    questions: [
      { question: "எந்த payment gateway வேண்டும்?" },
      { question: "Hosting யார்?" },
    ],
  };

  const en = Core.buildMultilingualSummary(sample, "en");
  assert.equal(en.langCode, "en-IN");
  assert.match(en.text, /54 percent/);
  assert.match(en.text, /Budget vs scope mismatch/);

  const ta = Core.buildMultilingualSummary(sample, "ta");
  assert.equal(ta.langCode, "ta-IN");
  assert.match(ta.text, /தயார்நிலை மதிப்பெண் 54 சதவீதம்/);

  const tl = Core.buildMultilingualSummary(sample, "ta-Latn");
  assert.equal(tl.langCode, "en-IN");
  assert.match(tl.text, /Mukkiyamana conflict/);
  assert.match(tl.text, /verify pannunga/);

  const hi = Core.buildMultilingualSummary(sample, "hi");
  assert.equal(hi.langCode, "hi-IN");
  assert.match(hi.text, /रेडीनेस स्कोर 54 प्रतिशत/);

  const qTa = Core.buildQuestionsSpeech(sample, "ta");
  assert.equal(qTa.langCode, "ta-IN");
  assert.match(qTa.text, /முக்கிய கேள்விகள்/);

  assert.equal(Core.buildMultilingualSummary(null, "en").text, "");
  assert.equal(Core.buildQuestionsSpeech(null, "en").text, "");
});

test("SpeechRecognition error classifier marks retryable & permission errors properly", () => {
  assert.equal(Core.classifySpeechError("not-allowed").permissionDenied, true);
  assert.equal(Core.classifySpeechError("not-allowed").retryable, false);
  assert.equal(Core.classifySpeechError("no-speech").retryable, true);
  assert.equal(Core.classifySpeechError("network").retryable, true);
  assert.equal(Core.classifySpeechError("audio-capture").retryable, false);
  assert.match(Core.classifySpeechError("language-not-supported").title, /language/i);
});

/* ---------- Controller Integration Tests (Mocked DOM + Web Speech API) ---------- */

function createHarness(overrides = {}) {
  const elements = new Map();
  const makeEl = (id) => {
    const classes = new Set(id === "vaConfirmBar" || id === "vaRetryBtn" || id === "vaPanel" ? ["hidden"] : []);
    const listeners = {};
    const el = {
      id,
      value: id === "voiceLangSelect" ? "en-IN" : "",
      textContent: "",
      disabled: false,
      style: {},
      className: "",
      classList: {
        add: (...cs) => cs.forEach((c) => classes.add(c)),
        remove: (...cs) => cs.forEach((c) => classes.delete(c)),
        toggle: (c, force) => {
          if (force === undefined) classes.has(c) ? classes.delete(c) : classes.add(c);
          else force ? classes.add(c) : classes.delete(c);
        },
        contains: (c) => classes.has(c),
      },
      addEventListener: (ev, fn) => {
        (listeners[ev] ||= []).push(fn);
      },
      click: async () => {
        for (const fn of listeners.click || []) await fn();
      },
      scrollIntoView: () => {},
      querySelectorAll: () => [],
      _listeners: listeners,
    };
    return el;
  };

  const getEl = (id) => {
    if (!elements.has(id)) elements.set(id, makeEl(id));
    return elements.get(id);
  };

  // Pre-register clearBtn behavior matching app.js
  getEl("clearBtn").addEventListener("click", () => {
    getEl("requestText").value = "";
    getEl("fileName").textContent = "";
  });

  const spokenLog = [];
  const synthCalls = { pause: 0, resume: 0, cancel: 0 };
  const speechSynthesis = {
    getVoices: () => [],
    speak: (utter) => {
      spokenLog.push(utter);
      if (utter.onstart) utter.onstart();
    },
    pause: () => { synthCalls.pause += 1; },
    resume: () => { synthCalls.resume += 1; },
    cancel: () => { synthCalls.cancel += 1; },
  };

  let getUserMediaCalls = 0;
  let stoppedTracks = 0;
  let permObject = { state: overrides.micState || "granted", onchange: null };
  const makeMockStream = () => {
    const track = { kind: "audio", readyState: "live", stop: () => { track.readyState = "ended"; stoppedTracks += 1; } };
    return { getAudioTracks: () => [track], getTracks: () => [track] };
  };

  const recInstances = [];
  class MockSpeechRecognition {
    constructor() {
      this.lang = "en-IN";
      this.interimResults = false;
      this.continuous = false;
      this.maxAlternatives = 1;
      this.started = false;
      this.stopped = false;
      recInstances.push(this);
    }
    start() {
      this.started = true;
      if (!overrides.skipRecOnStart && this.onstart) this.onstart();
    }
    stop() { this.stopped = true; }
    emitFinal(transcript) {
      if (!this.onresult) return;
      const result = [{ transcript }];
      result.isFinal = true;
      this.onresult({ resultIndex: 0, results: [result] });
    }
    emitChunks(chunks) {
      if (!this.onresult) return;
      const results = chunks.map(([transcript, isFinal]) => {
        const r = [{ transcript }];
        r.isFinal = isFinal;
        return r;
      });
      this.onresult({ resultIndex: 0, results });
    }
    emitError(code) {
      if (this.onerror) this.onerror({ error: code });
    }
    emitEnd() {
      if (this.onend) this.onend();
    }
  }

  const mediaDevicesMock = overrides.mediaDevices === null
    ? undefined
    : {
        getUserMedia: async () => {
          getUserMediaCalls += 1;
          if (overrides.getUserMedia) return overrides.getUserMedia(makeMockStream);
          return makeMockStream();
        },
        enumerateDevices: overrides.enumerateDevices
          ? overrides.enumerateDevices
          : async () => [{ kind: "audioinput", label: "Mock Mic" }],
      };

  const sandbox = {
    window: {
      BriefReadyVoiceCore: Core,
      SpeechRecognition: overrides.noSpeechRec ? null : MockSpeechRecognition,
      isSecureContext: overrides.isSecureContext !== undefined ? overrides.isSecureContext : true,
      speechSynthesis,
      SpeechSynthesisUtterance: function (text) { this.text = text; },
      BriefReadyAI: overrides.BriefReadyAI || undefined,
    },
    navigator: {
      permissions: overrides.noPermissionsApi
        ? undefined
        : {
            query: async () => permObject,
          },
      mediaDevices: mediaDevicesMock,
    },
    document: {
      querySelectorAll: () => [],
    },
    $: getEl,
    currentAnalysis: overrides.currentAnalysis ?? null,
    presets: overrides.presets ?? [
      { id: "p1", title: "E-commerce Conflict", language: "English", project_name: "Shop", text: "Need a shop website with login and Razorpay payment." },
      { id: "p2", title: "Tamil Grocery", language: "Tamil", project_name: "Grocery", text: "மளிகை டெலிவரி வெப்சைட் வேண்டும் login Razorpay." },
    ],
    showView: () => {},
    activateTab: (t) => { sandbox._lastTab = t; },
    runAnalysis: overrides.runAnalysis ?? (async () => ({ ok: false, error: "Input too short." })),
    apiFetch: overrides.apiFetch ?? (async () => ({ deleted: true })),
    loadProjectHistory: async () => {},
    speechSynthesis,
    SpeechSynthesisUtterance: function (text) { this.text = text; },
    setTimeout: overrides.setTimeout || setTimeout,
    clearTimeout: overrides.clearTimeout || clearTimeout,
    setInterval,
    clearInterval,
    requestAnimationFrame: () => 0,
    cancelAnimationFrame: () => {},
    console,
  };
  sandbox.window.navigator = sandbox.navigator;

  vm.runInNewContext(controllerSource, sandbox, { filename: "voice_assistant.js" });
  return {
    sandbox,
    getEl,
    recInstances,
    spokenLog,
    synthCalls,
    permObject,
    getStats: () => ({ getUserMediaCalls, stoppedTracks }),
  };
}

test("Core: createTurnBuffer waits across pauses, resets timer, and combines full utterance", () => {
  const timers = new Map();
  let nextId = 1;
  let finalized = [];
  const buf = Core.createTurnBuffer({
    silenceMs: 3500,
    setTimeout: (fn) => {
      const id = nextId++;
      timers.set(id, fn);
      return id;
    },
    clearTimeout: (id) => { timers.delete(id); },
    onFinalize: (txt) => finalized.push(txt),
  });

  // First chunk arrives -> must NOT finalize yet!
  buf.push("I need an", "");
  assert.equal(finalized.length, 0);
  assert.equal(timers.size, 1);

  // Speaker continues after brief pause -> timer resets
  buf.push("ecommerce website", "with Razorpay");
  assert.equal(finalized.length, 0);
  assert.equal(timers.size, 1);

  // Browser restarts before silence expires -> interim preserved
  buf.commitInterimOnRestart();
  assert.equal(buf.getText(), "I need an ecommerce website with Razorpay");

  // Silence timer finally fires -> full combined sentence emitted ONCE
  const pendingFn = [...timers.values()][0];
  pendingFn();
  assert.deepEqual(finalized, ["I need an ecommerce website with Razorpay"]);
});

test("Controller: waits until speaker finishes instead of cutting off on first isFinal", async () => {
  let runCalls = 0;
  const { getEl, recInstances } = createHarness({
    runAnalysis: async () => { runCalls += 1; return { ok: true, data: { project_name: "Demo", score: 80 } }; },
  });
  getEl("vaWaitSelect").value = "manual";

  await getEl("vaCommandBtn").click();
  await new Promise((r) => setImmediate(r));
  // continuous MUST be true so Chrome doesn't stop after a short breath
  assert.equal(recInstances[0].continuous, true);

  // Emit first final chunk — in manual mode, MUST keep listening & NOT execute yet!
  recInstances[0].emitChunks([["analyse", true]]);
  await new Promise((r) => setImmediate(r));
  assert.equal(runCalls, 0);
  assert.equal(getEl("vaStatusBadge").textContent, "LISTENING");

  // User adds second part after pause
  recInstances[0].emitChunks([["analyse", true], ["request", true]]);
  await new Promise((r) => setImmediate(r));
  assert.equal(runCalls, 0);
  assert.match(getEl("vaTranscript").textContent, /analyse request/i);

  // User taps Done Speaking -> now executes the full combined phrase
  await getEl("vaDoneBtn").click();
  await new Promise((r) => setImmediate(r));
  assert.equal(runCalls, 1);
});

test("Controller: conversational voice query routes seamlessly to BriefReadyAI", async () => {
  const aiCalls = [];
  const { getEl, recInstances } = createHarness({
    BriefReadyAI: {
      ask: async (msg, opts) => {
        aiCalls.push({ msg, opts });
        return { ok: true, reply: "Found 2 conflicts." };
      },
    },
  });
  getEl("vaWaitSelect").value = "manual";

  await getEl("vaCommandBtn").click();
  await new Promise((r) => setImmediate(r));
  recInstances[0].emitFinal("why is my readiness score only forty percent");
  await getEl("vaDoneBtn").click();
  await new Promise((r) => setImmediate(r));

  assert.equal(aiCalls.length, 1);
  assert.equal(aiCalls[0].msg, "why is my readiness score only forty percent");
  assert.equal(aiCalls[0].opts.fromVoice, true);
});

test("Controller: clear_brief requires explicit confirmation and respects cancel", async () => {
  const { getEl, recInstances } = createHarness();
  getEl("vaWaitSelect").value = "manual";
  getEl("requestText").value = "Important client brief text that must not vanish.";

  await getEl("vaCommandBtn").click();
  await new Promise((r) => setImmediate(r));
  recInstances[0].emitFinal("clear brief");
  await getEl("vaDoneBtn").click();
  await new Promise((r) => setImmediate(r));

  // MUST NOT be cleared yet!
  assert.equal(getEl("requestText").value, "Important client brief text that must not vanish.");
  assert.equal(getEl("vaConfirmBar").classList.contains("hidden"), false);
  assert.equal(getEl("vaStatusBadge").textContent, "CONFIRM NEEDED");

  // Click Cancel -> stays intact
  await getEl("vaConfirmNoBtn").click();
  assert.equal(getEl("requestText").value, "Important client brief text that must not vanish.");
  assert.equal(getEl("vaConfirmBar").classList.contains("hidden"), true);

  // Trigger again and Confirm -> now cleared
  await getEl("vaCommandBtn").click();
  await new Promise((r) => setImmediate(r));
  recInstances[1].emitFinal("message clear pannu");
  await getEl("vaDoneBtn").click();
  await new Promise((r) => setImmediate(r));
  assert.equal(getEl("vaConfirmBar").classList.contains("hidden"), false);

  await getEl("vaConfirmYesBtn").click();
  await new Promise((r) => setImmediate(r));
  assert.equal(getEl("requestText").value, "");
  assert.match(getEl("vaTranscript").textContent, /cleared/i);
});

test("Controller: analyze_request never claims success when backend/input fails", async () => {
  const { getEl, recInstances } = createHarness({
    runAnalysis: async () => ({ ok: false, error: "Off-topic input rejected." }),
  });
  getEl("vaWaitSelect").value = "manual";
  await getEl("vaCommandBtn").click();
  await new Promise((r) => setImmediate(r));
  recInstances[0].emitFinal("analyse pannu");
  await getEl("vaDoneBtn").click();
  await new Promise((r) => setImmediate(r));

  assert.equal(getEl("vaStatusBadge").textContent, "ERROR");
  assert.match(getEl("vaTranscript").textContent, /Off-topic input rejected/);
  assert.doesNotMatch(getEl("vaTranscript").textContent, /complete/i);
});

test("Controller: delete_project calls DELETE only after confirmation and verifies outcome", async () => {
  let deleteCalls = 0;
  const { getEl, recInstances } = createHarness({
    currentAnalysis: { project_id: "prj_123", project_name: "Test Proj", language: { code: "en" } },
    apiFetch: async (url, opts) => {
      if (opts?.method === "DELETE" && url.includes("prj_123")) {
        deleteCalls += 1;
        return { deleted: true };
      }
      return {};
    },
  });
  getEl("vaWaitSelect").value = "manual";

  await getEl("vaCommandBtn").click();
  await new Promise((r) => setImmediate(r));
  recInstances[0].emitFinal("delete project");
  await getEl("vaDoneBtn").click();
  await new Promise((r) => setImmediate(r));
  assert.equal(deleteCalls, 0);

  await getEl("vaConfirmYesBtn").click();
  await new Promise((r) => setImmediate(r));
  assert.equal(deleteCalls, 1);
  assert.match(getEl("vaTranscript").textContent, /Deleted project/);
});

test("Controller: pause, resume, and stop controls drive SpeechSynthesis state", async () => {
  const { getEl, synthCalls } = createHarness({
    currentAnalysis: {
      project_name: "Demo",
      score: 70,
      language: { code: "en" },
      confirmed: [{}],
      unclear: [],
      conflict: [],
      missing: [],
      contradictions: [],
      budget_effort: { amount: "$3,000 (USD)", deadline: "4 weeks" },
      questions: [],
    },
  });

  await getEl("vaReadBtn").click();
  assert.equal(getEl("vaStatusBadge").textContent, "SPEAKING");

  await getEl("vaPauseBtn").click();
  assert.equal(synthCalls.pause, 1);
  assert.equal(getEl("vaStatusBadge").textContent, "PAUSED");

  await getEl("vaResumeBtn").click();
  assert.equal(synthCalls.resume, 1);
  assert.equal(getEl("vaStatusBadge").textContent, "SPEAKING");

  await getEl("vaStopAllBtn").click();
  assert.ok(synthCalls.cancel >= 1);
  assert.equal(getEl("vaStatusBadge").textContent, "IDLE");
});

test("Controller: denied mic permission shows MIC BLOCKED and does not start recognition", async () => {
  const { getEl, recInstances } = createHarness({ micState: "denied" });
  await getEl("vaCommandBtn").click();
  await new Promise((r) => setImmediate(r));

  assert.equal(recInstances.length, 0);
  assert.equal(getEl("vaMicBadge").textContent, "MIC BLOCKED");
  assert.equal(getEl("vaStatusBadge").textContent, "ERROR");
  assert.match(getEl("vaTranscript").textContent, /permission denied/i);
});

test("Controller: transient no-speech error triggers bounded auto-retry", async () => {
  const scheduled = [];
  const { getEl, recInstances } = createHarness({
    setTimeout: (fn) => { scheduled.push(fn); return scheduled.length; },
  });

  await getEl("vaCommandBtn").click();
  await new Promise((r) => setImmediate(r));
  recInstances[0].emitError("no-speech");

  assert.equal(getEl("vaStatusBadge").textContent, "ERROR");
  assert.match(getEl("vaTranscript").textContent, /Auto-retry 1\/4/);
  assert.equal(scheduled.length, 1);

  // Fire retry
  scheduled[0]();
  await new Promise((r) => setImmediate(r));
  assert.equal(recInstances.length, 2);
});

test("Core: classifyMediaError and diagnoseVoiceSupport handle all mic/browser states", () => {
  assert.equal(Core.classifyMediaError({ name: "NotAllowedError" }).badge, "denied");
  assert.equal(Core.classifyMediaError({ name: "NotAllowedError" }).permissionDenied, true);
  assert.equal(Core.classifyMediaError({ name: "PermissionDeniedError" }).badge, "denied");
  assert.equal(Core.classifyMediaError({ name: "NotFoundError" }).badge, "missing");
  assert.match(Core.classifyMediaError({ name: "NotFoundError" }).title, /No microphone/i);
  assert.equal(Core.classifyMediaError({ name: "NotReadableError" }).badge, "busy");
  assert.match(Core.classifyMediaError({ name: "NotReadableError" }).title, /busy/i);
  assert.equal(Core.classifyMediaError({ name: "SecurityError" }).badge, "denied");

  assert.equal(Core.diagnoseVoiceSupport({ hasSpeechRecognition: true, hasMediaDevices: true, isSecureContext: false }).badge, "insecure");
  assert.equal(Core.diagnoseVoiceSupport({ hasSpeechRecognition: false, hasMediaDevices: true, isSecureContext: true }).badge, "unsupported");
  assert.equal(Core.diagnoseVoiceSupport({ hasSpeechRecognition: true, hasMediaDevices: false, isSecureContext: true }).badge, "unsupported");
  assert.equal(Core.diagnoseVoiceSupport({ hasSpeechRecognition: true, hasMediaDevices: true, isSecureContext: true }).ok, true);
});

test("Controller: never prompts on load and Retry Microphone re-requests access for Dictate Brief", async () => {
  let allowNow = false;
  const { getEl, recInstances, permObject, getStats } = createHarness({
    micState: "denied",
    getUserMedia: async (makeStream) => {
      if (!allowNow) {
        const e = new Error("Permission denied");
        e.name = "NotAllowedError";
        throw e;
      }
      return makeStream();
    },
  });

  // Page load MUST NOT call getUserMedia
  await new Promise((r) => setImmediate(r));
  assert.equal(getStats().getUserMediaCalls, 0);
  assert.equal(getEl("vaMicBadge").textContent, "MIC BLOCKED");

  // User clicks Dictate Brief while denied -> shows error, does NOT call getUserMedia repeatedly
  await getEl("vaDictateBtn").click();
  await new Promise((r) => setImmediate(r));
  assert.equal(getStats().getUserMediaCalls, 0);
  assert.equal(recInstances.length, 0);
  assert.equal(getEl("vaStatusBadge").textContent, "ERROR");
  assert.equal(getEl("vaRetryBtn").classList.contains("hidden"), false);

  // User clicks Retry while still blocked -> attempts getUserMedia ONCE and reports real NotAllowedError honestly
  await getEl("vaRetryBtn").click();
  await new Promise((r) => setImmediate(r));
  assert.equal(getStats().getUserMediaCalls, 1);
  assert.equal(recInstances.length, 0);
  assert.equal(getEl("vaStatusBadge").textContent, "ERROR");
  assert.match(getEl("vaTranscript").textContent, /permission denied/i);

  // Now user switches Chrome lock icon to Allow -> onchange updates status without auto-starting mic
  allowNow = true;
  permObject.state = "granted";
  if (permObject.onchange) permObject.onchange();
  assert.equal(getEl("vaMicBadge").textContent, "MIC READY");
  assert.equal(recInstances.length, 0); // Must NOT auto-start without click

  // Clicking Retry Microphone now grants access, releases probe track, and starts Dictate Brief!
  getEl("requestText").value = "Initial note";
  await getEl("vaRetryBtn").click();
  await new Promise((r) => setImmediate(r));
  assert.equal(getStats().getUserMediaCalls, 2);
  assert.equal(getStats().stoppedTracks, 1);
  assert.equal(recInstances.length, 1);
  assert.equal(getEl("vaStatusBadge").textContent, "LISTENING");
  recInstances[0].emitFinal("with Razorpay payments");
  assert.match(getEl("requestText").value, /Razorpay payments/);
});

test("Controller: handles missing mic, busy mic, unsupported browser, and insecure origin clearly", async () => {
  // Missing mic (NotFoundError)
  const missing = createHarness({
    getUserMedia: async () => { const e = new Error("none"); e.name = "NotFoundError"; throw e; },
  });
  await missing.getEl("vaCommandBtn").click();
  await new Promise((r) => setImmediate(r));
  assert.equal(missing.recInstances.length, 0);
  assert.equal(missing.getEl("vaMicBadge").textContent, "NO MIC");
  assert.match(missing.getEl("vaTranscript").textContent, /No microphone found/i);

  // Busy mic (NotReadableError)
  const busy = createHarness({
    getUserMedia: async () => { const e = new Error("busy"); e.name = "NotReadableError"; throw e; },
  });
  await busy.getEl("vaCommandBtn").click();
  await new Promise((r) => setImmediate(r));
  assert.equal(busy.recInstances.length, 0);
  assert.equal(busy.getEl("vaMicBadge").textContent, "MIC BUSY");
  assert.match(busy.getEl("vaTranscript").textContent, /busy/i);

  // Unsupported browser (no SpeechRecognition)
  const unsup = createHarness({ noSpeechRec: true });
  await new Promise((r) => setImmediate(r));
  assert.equal(unsup.getEl("vaMicBadge").textContent, "NO SPEECH API");
  assert.equal(unsup.getEl("vaStatusBadge").textContent, "ERROR");

  // Insecure origin
  const insec = createHarness({ isSecureContext: false });
  await new Promise((r) => setImmediate(r));
  assert.equal(insec.getEl("vaMicBadge").textContent, "INSECURE ORIGIN");
  assert.equal(insec.getEl("vaStatusBadge").textContent, "ERROR");

  // audio-capture with zero audioinput devices reports NO MIC
  const audioCapMissing = createHarness({
    enumerateDevices: async () => [],
  });
  await audioCapMissing.getEl("vaCommandBtn").click();
  await new Promise((r) => setImmediate(r));
  audioCapMissing.recInstances[0].emitError("audio-capture");
  await new Promise((r) => setImmediate(r));
  assert.equal(audioCapMissing.getEl("vaMicBadge").textContent, "NO MIC");
  assert.match(audioCapMissing.getEl("vaTranscript").textContent, /No microphone found/i);
});

test("Controller: never claims LISTENING before SpeechRecognition.onstart fires", async () => {
  const { getEl, recInstances } = createHarness({ skipRecOnStart: true });
  await getEl("vaCommandBtn").click();
  await new Promise((r) => setImmediate(r));
  assert.equal(recInstances.length, 1);
  assert.equal(getEl("vaStatusBadge").textContent, "PROCESSING");
  recInstances[0].onstart();
  assert.equal(getEl("vaStatusBadge").textContent, "LISTENING");
});


