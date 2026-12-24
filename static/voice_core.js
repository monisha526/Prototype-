/* BriefReady v2 — Pure Voice Assistant Core (browser UMD + Node CommonJS)
 * Supports natural English, Tanglish, and Tamil intent matching,
 * confirmation gates for destructive actions, multilingual TTS builders,
 * and SpeechRecognition error classification/recovery metadata.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.BriefReadyVoiceCore = factory();
  }
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  const DESTRUCTIVE_INTENTS = new Set(["clear_brief", "delete_project"]);

  const TTS_LANG_MAP = {
    en: "en-IN",
    "en-in": "en-IN",
    ta: "ta-IN",
    "ta-in": "ta-IN",
    "ta-latn": "en-IN", // Tanglish reads most naturally via en-IN voice
    tanglish: "en-IN",
    hi: "hi-IN",
    "hi-in": "hi-IN",
    es: "es-ES",
    "es-es": "es-ES",
    fr: "fr-FR",
    "fr-fr": "fr-FR",
  };

  // Words that carry no intent signal and should not dilute matching
  const FILLER_WORDS = new Set([
    "please", "pls", "bro", "anna", "machan", "da", "pa", "ji", "sir", "hey",
    "briefready", "brief", "ready", "ok", "okay", "um", "uh", "can", "you",
    "could", "would", "just", "konjam", "oru", "indha", "antha", "the", "a",
    "an", "to", "me", "my", "this", "that", "it", "now", "in", "la", "le",
    "prepare", "தயவுசெய்து", "கொஞ்சம்", "ஒரு", "இந்த", "அந்த", "அண்ணா",
  ]);

  // Intent rules with natural English, Tanglish, and Tamil phrases/keywords
  const INTENT_RULES = [
    {
      intent: "stop_all",
      weight: 1.0,
      phrases: [
        "stop listening", "stop speaking", "stop audio", "be quiet", "shut up",
        "stop voice", "mute audio", "cancel audio", "pesuradha niruthu",
        "pothum niruthu", "audio stop pannu", "voice stop pannu",
        "பேசுவதை நிறுத்து", "ஆடியோ நிறுத்து", "நிறுத்து", "போதும்", "அமைதி",
      ],
      keywords: ["stop", "mute", "quiet", "silence", "niruthu", "pothum", "நிறுத்து", "அமைதி"],
    },
    {
      intent: "pause_audio",
      weight: 1.0,
      phrases: [
        "pause audio", "pause speaking", "pause voice", "hold on", "wait a second",
        "pause reading", "audio pause pannu", "konjam wait pannu", "wait pannu",
        "ஆடியோ பாஸ்", "கொஞ்சம் நிறுத்து", "காத்திரு", "பாஸ் பண்ணு", "pause pannu",
      ],
      keywords: ["pause", "wait", "hold", "பாஸ்"],
    },
    {
      intent: "resume_audio",
      weight: 1.0,
      phrases: [
        "resume audio", "resume speaking", "continue speaking", "continue reading",
        "carry on", "play again", "resume pannu", "thodaru", "continue pannu",
        "திரும்ப பேசு", "தொடரு", "மீண்டும் தொடங்கு", "படிப்பதை தொடரு",
      ],
      keywords: ["resume", "continue", "unpause", "thodaru", "தொடரு", "தொடங்கு"],
    },
    {
      intent: "delete_project",
      weight: 1.05,
      phrases: [
        "delete project", "delete this project", "remove project", "delete saved project",
        "project delete pannu", "project azhi", "indha project delete", "project remove pannu",
        "ப்ராஜெக்டை அழி", "ப்ராஜெக்ட் நீக்கு", "திட்டத்தை அழி", "திட்டத்தை நீக்கு", "delete pannu",
      ],
      keywords: ["delete", "remove", "azhi", "neekku", "அழி", "நீக்கு"],
    },
    {
      intent: "clear_brief",
      weight: 1.0,
      phrases: [
        "clear brief", "clear message", "clear text", "clear input", "reset form",
        "erase text", "start over", "wipe brief", "message clear pannu",
        "text clear pannu", "ellam clear pannu", "clear pannu", "reset pannu",
        "அனைத்தையும் அழி", "செய்தியை அழி", "கிளியர் பண்ணு", "ரீசெட் பண்ணு", "அனைத்தும் நீக்கு",
      ],
      keywords: ["clear", "reset", "erase", "wipe", "கிளியர்", "ரீசெட்"],
    },
    {
      intent: "read_questions",
      weight: 1.05,
      phrases: [
        "read questions", "speak questions", "tell questions", "ask questions aloud",
        "read clarification questions", "what should i ask", "questions padikku",
        "kelvi padikku", "kelvigalai sollu", "kelvigal sollunga", "questions sollu",
        "கேள்விகளைப் படி", "கேள்விகளை சொல்லு", "கேள்விகள் படி", "கேள்வி சொல்",
      ],
      keywords: ["kelvi", "kelvigal", "கேள்வி", "கேள்விகள்", "கேள்விகளை"],
    },
    {
      intent: "read_summary",
      weight: 1.0,
      phrases: [
        "read summary", "speak summary", "tell summary", "summarize aloud",
        "read report", "read analysis", "tell readiness score", "what is the score",
        "summary sollu", "summary padikku", "score sollu", "report sollu",
        "result sollu", "analysis sollu", "சுருக்கம் சொல்லு", "சுருக்கத்தை படி",
        "மதிப்பெண் சொல்லு", "சுருக்கம் படி", "விவரம் சொல்லு", "படித்துக் காட்டு",
      ],
      keywords: ["summary", "summarize", "summarise", "score", "read", "speak", "சுருக்கம்", "மதிப்பெண்"],
    },
    {
      intent: "analyze_request",
      weight: 1.0,
      phrases: [
        "analyse request", "analyze request", "run analysis", "start analysis",
        "analyse brief", "analyze brief", "check brief", "scan request",
        "verify requirements", "analyse pannu", "analyze pannu", "check pannu",
        "test pannu", "analysis pannu", "analysis start pannu", "scan pannu",
        "பகுப்பாய்வு செய்", "சரிபார்", "ஆய்வு செய்", "ரெக்வெஸ்ட் அனலைஸ் பண்ணு", "அனலைஸ் பண்ணு",
      ],
      keywords: ["analyse", "analyze", "analysis", "scan", "verify", "பகுப்பாய்வு", "அனலைஸ்", "ஆய்வு", "சரிபார்"],
    },
    {
      intent: "load_demo",
      weight: 1.0,
      phrases: [
        "load demo", "load demo brief", "demo preset", "sample brief",
        "load sample", "load example", "demo load pannu", "example load pannu",
        "sample podu", "demo podu", "demo edu", "டெமோ லோடு பண்ணு",
        "மாதிரி எடு", "டெமோ காட்டு", "உதாரணம் காட்டு",
      ],
      keywords: ["demo", "sample", "preset", "example", "டெமோ", "மாதிரி", "உதாரணம்"],
    },
    {
      intent: "load_tamil_demo",
      weight: 1.1,
      phrases: [
        "tamil demo", "load tamil preset", "tamil brief", "tamil sample",
        "tamil demo podu", "தமிழ் டெமோ", "தமிழ் மாதிரி",
      ],
      keywords: [],
    },
    {
      intent: "load_tanglish_demo",
      weight: 1.1,
      phrases: [
        "tanglish demo", "load tanglish preset", "bakery demo", "tanglish sample",
        "tanglish demo podu", "தங்கிலீஷ் டெமோ",
      ],
      keywords: [],
    },
    {
      intent: "dictate_brief",
      weight: 1.0,
      phrases: [
        "dictate brief", "start dictation", "type by voice", "voice note",
        "speak brief", "listen to my brief", "sollren type pannu", "pesi type pannu",
        "dictate pannu", "நான் சொல்றேன் எழுது", "குரல் பதிவு", "பேசி டைப் பண்ணு",
      ],
      keywords: ["dictate", "dictation", "record", "type", "டைப்", "எழுது"],
    },
    {
      intent: "open_questions",
      weight: 0.98,
      phrases: [
        "open questions", "show questions", "reply pack", "whatsapp draft",
        "email draft", "open tracker", "decision tracker", "questions kaatu",
        "kelvi kaatu", "reply kaatu", "கேள்விகளை காட்டு", "பதில் வரைவு", "ட்ராக்கர் காட்டு",
      ],
      keywords: ["questions", "question", "reply", "whatsapp", "email", "tracker"],
    },
    {
      intent: "open_risks",
      weight: 0.98,
      phrases: [
        "open risks", "show risks", "show conflicts", "contradictions",
        "tone meter", "scope creep", "what could go wrong", "guardrails",
        "risk kaatu", "conflict kaatu", "prachanai kaatu", "thappu enna",
        "ஆபத்து காட்டு", "முரண்பாடு காட்டு", "சிக்கல் காட்டு", "ரிஸ்க் காட்டு",
      ],
      keywords: ["risk", "risks", "conflict", "conflicts", "contradiction", "tone", "creep", "guardrail", "prachanai", "ஆபத்து", "முரண்பாடு", "சிக்கல்", "ரிஸ்க்"],
    },
    {
      intent: "open_budget",
      weight: 0.98,
      phrases: [
        "open budget", "show budget", "hidden effort", "show integrations",
        "cost analysis", "budget kaatu", "selavu kaatu", "rate kaatu", "amount sollu",
        "பட்ஜெட் காட்டு", "செலவு காட்டு", "ஒருங்கிணைப்பு காட்டு",
      ],
      keywords: ["budget", "effort", "cost", "price", "integration", "integrations", "selavu", "பட்ஜெட்", "செலவு"],
    },
    {
      intent: "open_recommendations",
      weight: 0.98,
      phrases: [
        "open recommendations", "show recommendations", "optional features",
        "expectation simulator", "open simulator", "suggestions kaatu",
        "ideas kaatu", "பரிந்துரைகள் காட்டு", "ஆலோசனைகள் காட்டு",
      ],
      keywords: ["recommendation", "recommendations", "suggestion", "suggestions", "simulator", "optional", "பரிந்துரை", "ஆலோசனை"],
    },
    {
      intent: "open_brief",
      weight: 0.98,
      phrases: [
        "open brief", "show brief", "version history", "compare message",
        "scope diff", "change tracking", "brief kaatu", "compare pannu",
        "diff kaatu", "மாற்றம் காட்டு", "ஒப்பிடு", "சுருக்க ஆவணம்",
      ],
      keywords: ["compare", "diff", "version", "versions", "agreement", "ஒப்பிடு", "மாற்றம்"],
    },
    {
      intent: "open_evidence",
      weight: 0.95,
      phrases: [
        "open evidence", "show highlights", "source highlighting", "intent decoder",
        "evidence kaatu", "highlight kaatu", "ஆதாரம் காட்டு", "ஹைலைட் காட்டு",
      ],
      keywords: ["evidence", "highlight", "highlights", "intent", "proof", "ஆதாரம்", "ஹைலைட்"],
    },
    {
      intent: "open_history",
      weight: 1.0,
      phrases: [
        "open history", "project history", "saved projects", "show history",
        "past analyses", "history kaatu", "palaya project", "saved project kaatu",
        "வரலாறு காட்டு", "பழைய திட்டங்கள்", "சேமித்த திட்டங்கள்", "ஹிஸ்டரி காட்டு",
      ],
      keywords: ["history", "saved", "projects", "palaya", "வரலாறு", "ஹிஸ்டரி"],
    },
    {
      intent: "new_analysis",
      weight: 0.98,
      phrases: [
        "new analysis", "go home", "back to workspace", "open workspace",
        "puthu analysis", "home po", "புதிய பகுப்பாய்வு", "முகப்பு",
      ],
      keywords: ["home", "workspace", "puthu", "புதிய", "முகப்பு"],
    },
    {
      intent: "help",
      weight: 0.95,
      phrases: [
        "help", "what can you do", "list commands", "voice commands",
        "enna panna mudiyum", "help pannu", "உதவி", "கட்டளைகள்",
      ],
      keywords: ["help", "commands", "உதவி", "கட்டளைகள்"],
    },
  ];

  const CONFIRM_PHRASES = [
    "yes", "yeah", "yep", "sure", "confirm", "confirmed", "go ahead",
    "proceed", "do it", "approved", "okay confirm", "yes please",
    "aam", "aama", "aamaam", "seri", "sari", "ok pannu", "confirm pannu",
    "pannunga", "pannu", "delete pannu", "clear pannu", "yes bro",
    "ஆமா", "ஆம்", "ஆமாம்", "சரி", "பண்ணுங்க", "பண்ணு", "உறுதி", "சரி அழி",
  ];

  const CANCEL_PHRASES = [
    "no", "nope", "cancel", "cancelled", "stop", "abort", "never mind",
    "nevermind", "don't", "dont", "do not", "keep it", "skip",
    "illa", "illai", "vendaam", "vendam", "venam", "stop pannu", "cancel pannu",
    "azhikkadha", "venam bro", "வேண்டாம்", "வேணாம்", "இல்லை", "ரத்து", "நிறுத்து",
  ];

  function normalizeText(raw) {
    return String(raw || "")
      .toLowerCase()
      .replace(/[.,!?;:"'()[\]{}“”‘’]/g, " ")
      .replace(/\s+/g, " ")
      .trim();
  }

  function tokenize(normalized) {
    if (!normalized) return [];
    return normalized.split(" ").filter(Boolean);
  }

  function stripFillers(tokens) {
    const kept = tokens.filter((t) => !FILLER_WORDS.has(t));
    return kept.length ? kept : tokens;
  }

  // Lightweight Levenshtein distance for tolerant voice-transcript matching (Latin/ASCII)
  function editDistance(a, b) {
    if (a === b) return 0;
    const m = a.length;
    const n = b.length;
    if (m === 0) return n;
    if (n === 0) return m;
    const dp = new Array(n + 1);
    for (let j = 0; j <= n; j++) dp[j] = j;
    for (let i = 1; i <= m; i++) {
      let prev = dp[0];
      dp[0] = i;
      for (let j = 1; j <= n; j++) {
        const tmp = dp[j];
        const cost = a[i - 1] === b[j - 1] ? 0 : 1;
        dp[j] = Math.min(dp[j] + 1, dp[j - 1] + 1, prev + cost);
        prev = tmp;
      }
    }
    return dp[n];
  }

  function fuzzyTokenMatch(a, b) {
    if (a === b) return 1.0;
    if (a.length < 4 || b.length < 4) return 0.0;
    // Skip aggressive fuzzing on Indic Unicode where single codepoint changes mean different words
    if (/[^\x00-\x7F]/.test(a) || /[^\x00-\x7F]/.test(b)) return 0.0;
    const maxLen = Math.max(a.length, b.length);
    const dist = editDistance(a, b);
    const ratio = 1 - dist / maxLen;
    return ratio >= 0.78 ? ratio : 0.0;
  }

  function matchConfirmation(rawTranscript) {
    const norm = normalizeText(rawTranscript);
    if (!norm) return "unknown";
    const tokens = tokenize(norm);

    for (const phrase of CANCEL_PHRASES) {
      if (norm === phrase || (` ${norm} `).includes(` ${phrase} `)) return "cancel";
    }
    for (const phrase of CONFIRM_PHRASES) {
      if (norm === phrase || (` ${norm} `).includes(` ${phrase} `)) return "confirm";
    }
    // Single fuzzy fallback for "confrm" / "cancl"
    if (tokens.some((t) => fuzzyTokenMatch(t, "cancel") >= 0.8)) return "cancel";
    if (tokens.some((t) => fuzzyTokenMatch(t, "confirm") >= 0.8)) return "confirm";
    return "unknown";
  }

  function matchVoiceIntent(rawTranscript) {
    const norm = normalizeText(rawTranscript);
    if (!norm) {
      return { intent: "unknown", confidence: 0, matched: null, destructive: false, normalized: "" };
    }
    const tokens = stripFillers(tokenize(norm));
    const joinedClean = tokens.join(" ");

    let best = { intent: "unknown", confidence: 0, matched: null };

    for (const rule of INTENT_RULES) {
      let score = 0;
      let matched = null;

      // 1. Exact or substring phrase match (highest confidence)
      for (const phrase of rule.phrases) {
        const pNorm = normalizeText(phrase);
        if (!pNorm) continue;
        if (norm === pNorm || joinedClean === pNorm) {
          score = Math.max(score, 1.0 * rule.weight);
          matched = phrase;
        } else if ((` ${norm} `).includes(` ${pNorm} `) || (` ${joinedClean} `).includes(` ${pNorm} `)) {
          const phraseScore = (0.86 + Math.min(0.12, pNorm.split(" ").length * 0.04)) * rule.weight;
          if (phraseScore > score) {
            score = phraseScore;
            matched = phrase;
          }
        }
      }

      // 2. Keyword + fuzzy token match
      for (const kw of rule.keywords) {
        const kwNorm = normalizeText(kw);
        for (const tok of tokens) {
          if (tok === kwNorm) {
            const kwScore = 0.78 * rule.weight;
            if (kwScore > score) {
              score = kwScore;
              matched = kw;
            }
          } else {
            const fuzz = fuzzyTokenMatch(tok, kwNorm);
            if (fuzz > 0) {
              const fScore = fuzz * 0.72 * rule.weight;
              if (fScore > score) {
                score = fScore;
                matched = `${tok}~${kw}`;
              }
            }
          }
        }
      }

      if (score > best.confidence) {
        best = { intent: rule.intent, confidence: Math.min(1, Number(score.toFixed(2))), matched };
      }
    }

    // Disambiguate "read" + "question" even with fillers between them
    const hasReadWord = tokens.some((t) => ["read", "speak", "padikku", "sollu", "படி", "சொல்லு"].includes(t));
    const hasQuestionWord = tokens.some((t) =>
      ["question", "questions", "kelvi", "kelvigal", "கேள்வி", "கேள்விகள்", "கேள்விகளை"].includes(t)
    );
    if (hasReadWord && hasQuestionWord) {
      best = { intent: "read_questions", confidence: 0.99, matched: "read+questions" };
    }

    // Reject weak guesses rather than firing the wrong action
    if (best.confidence < 0.56) {
      return { intent: "unknown", confidence: best.confidence, matched: null, destructive: false, normalized: norm };
    }

    return {
      intent: best.intent,
      confidence: best.confidence,
      matched: best.matched,
      destructive: DESTRUCTIVE_INTENTS.has(best.intent),
      normalized: norm,
    };
  }

  function resolveOutputLang(selectedVoiceLang, analysisLangCode) {
    const sel = String(selectedVoiceLang || "").toLowerCase();
    if (sel.startsWith("ta")) return "ta";
    if (sel.startsWith("hi")) return "hi";
    if (sel.startsWith("es")) return "es";
    if (sel.startsWith("fr")) return "fr";
    const ac = String(analysisLangCode || "en").toLowerCase();
    if (ac === "ta") return "ta";
    if (ac === "ta-latn") return "ta-Latn";
    if (ac === "hi") return "hi";
    if (ac === "es") return "es";
    if (ac === "fr") return "fr";
    return "en";
  }

  function buildMultilingualSummary(analysis, targetLang) {
    if (!analysis) return { text: "", langCode: "en-IN" };
    const lang = targetLang || "en";
    const confirmed = (analysis.confirmed || []).length;
    const unclear = (analysis.unclear || []).length;
    const conflicts = (analysis.conflict || []).length;
    const missing = (analysis.missing || []).length;
    const cons = analysis.contradictions || [];
    const budget = (analysis.budget_effort && analysis.budget_effort.amount) || "To be confirmed";
    const deadline = (analysis.budget_effort && analysis.budget_effort.deadline) || "To be confirmed";

    if (lang === "ta") {
      const conText = cons.length
        ? `முக்கிய முரண்பாடு: ${cons[0].title}.`
        : "பெரிய முரண்பாடுகள் எதுவும் கண்டறியப்படவில்லை.";
      const budText = budget === "To be confirmed" ? "பட்ஜெட் உறுதி செய்யப்படவில்லை." : `பட்ஜெட்: ${budget}.`;
      return {
        langCode: "ta-IN",
        text:
          `${analysis.project_name}. தயார்நிலை மதிப்பெண் ${analysis.score} சதவீதம். ` +
          `${confirmed} உறுதி செய்யப்பட்டவை, ${unclear} தெளிவற்றவை, ${conflicts} முரண்பாடுகள், ${missing} விடுபட்டவை. ` +
          `${conText} ${budText} கால அளவு: ${deadline}. ` +
          `வாடிக்கையாளருக்கு அனுப்பும் முன் மனித ஆய்வு அவசியம்.`,
      };
    }

    if (lang === "ta-Latn") {
      const conText = cons.length
        ? `Mukkiyamana conflict: ${cons[0].title}.`
        : "Periya conflicts edhuvum illa.";
      const budText = budget === "To be confirmed" ? "Budget innum confirm aagala." : `Budget ${budget}.`;
      return {
        langCode: "en-IN",
        text:
          `${analysis.project_name}. Readiness score ${analysis.score} percent. ` +
          `${confirmed} confirmed, ${unclear} unclear, ${conflicts} conflicts, ${missing} missing. ` +
          `${conText} ${budText} Deadline: ${deadline}. ` +
          `Client-ku anuppura munnadi oru thadava verify pannunga.`,
      };
    }

    if (lang === "hi") {
      const conText = cons.length
        ? `मुख्य विरोधाभास: ${cons[0].title}.`
        : "कोई बड़ा विरोधाभास नहीं मिला।";
      const budText = budget === "To be confirmed" ? "बजट अभी तय नहीं है।" : `बजट: ${budget}।`;
      return {
        langCode: "hi-IN",
        text:
          `${analysis.project_name}। रेडीनेस स्कोर ${analysis.score} प्रतिशत है। ` +
          `${confirmed} पुष्ट, ${unclear} अस्पष्ट, ${conflicts} विवाद और ${missing} अनुपलब्ध बिंदु हैं। ` +
          `${conText} ${budText} समय-सीमा: ${deadline}।`,
      };
    }

    const conText = cons.length
      ? `Top contradiction: ${cons[0].title}.`
      : "No major contradictions detected.";
    const budText = budget === "To be confirmed"
      ? "Budget is to be confirmed."
      : `Stated budget is ${budget}.`;
    return {
      langCode: TTS_LANG_MAP[lang.toLowerCase()] || "en-IN",
      text:
        `${analysis.project_name}. Readiness score is ${analysis.score} percent. ` +
        `${confirmed} confirmed, ${unclear} unclear, ${conflicts} conflicts, and ${missing} missing items. ` +
        `${conText} ${budText} Deadline: ${deadline}. ` +
        `Please review all findings before sharing with the client.`,
    };
  }

  function buildQuestionsSpeech(analysis, targetLang) {
    if (!analysis || !Array.isArray(analysis.questions) || !analysis.questions.length) {
      return { text: "", langCode: "en-IN" };
    }
    const lang = targetLang || (analysis.language && analysis.language.code) || "en";
    const ttsLang = TTS_LANG_MAP[String(lang).toLowerCase()] || "en-IN";
    const top = analysis.questions.slice(0, 5);
    const intro =
      lang === "ta" ? "முக்கிய கேள்விகள்: " :
      lang === "ta-Latn" ? "Mukkiyamana kelvigal: " :
      lang === "hi" ? "मुख्य प्रश्न: " :
      "Top clarification questions: ";
    const text = intro + top.map((q, i) => `${i + 1}. ${q.question}`).join(" ");
    return { text, langCode: ttsLang };
  }

  function classifySpeechError(errorCode) {
    switch (String(errorCode || "").toLowerCase()) {
      case "not-allowed":
      case "permission-denied":
        return {
          title: "Microphone permission denied",
          recovery: "Click the lock/mic icon in your browser address bar, set Microphone to Allow, then click Retry Microphone.",
          badge: "denied",
          retryable: false,
          permissionDenied: true,
        };
      case "service-not-allowed":
        return {
          title: "Speech service blocked",
          recovery: "Use Google Chrome or Microsoft Edge on http://localhost:8000, http://127.0.0.1:8000, or HTTPS with speech services enabled.",
          badge: "denied",
          retryable: false,
          permissionDenied: true,
        };
      case "audio-capture":
        return {
          title: "No working microphone available",
          recovery: "Check that a microphone is plugged in and not muted or busy in another app (Zoom, Teams, Discord, OBS), then click Retry Microphone.",
          badge: "busy",
          retryable: false,
          permissionDenied: false,
        };
      case "no-speech":
        return {
          title: "No speech detected",
          recovery: "Speak a little closer to your microphone. Retrying automatically…",
          badge: null,
          retryable: true,
          permissionDenied: false,
        };
      case "network":
        return {
          title: "Speech network glitch",
          recovery: "Browser speech recognition briefly lost connection. Check internet and retry.",
          badge: null,
          retryable: true,
          permissionDenied: false,
        };
      case "language-not-supported":
        return {
          title: "Selected voice language unsupported",
          recovery: "Switch the voice language dropdown to English (IN), Tamil, or Hindi and retry.",
          badge: null,
          retryable: false,
          permissionDenied: false,
        };
      case "aborted":
        return {
          title: "Listening cancelled",
          recovery: "Tap Listen & Speak or Dictate Brief whenever you are ready.",
          badge: null,
          retryable: false,
          permissionDenied: false,
        };
      default:
        return {
          title: `Voice error (${errorCode || "unknown"})`,
          recovery: "Try clicking Retry Microphone or switch to Google Chrome / Microsoft Edge.",
          badge: null,
          retryable: false,
          permissionDenied: false,
        };
    }
  }

  function classifyMediaError(err) {
    const name = String((err && err.name) || "").trim();
    const rawMsg = String((err && err.message) || "").trim();
    switch (name) {
      case "NotAllowedError":
      case "PermissionDeniedError":
        return {
          code: name,
          title: "Microphone permission denied",
          recovery: "Click the lock/mic icon in your browser address bar, set Microphone to Allow, then click Retry Microphone.",
          badge: "denied",
          retryable: false,
          permissionDenied: true,
        };
      case "NotFoundError":
      case "DevicesNotFoundError":
        return {
          code: name,
          title: "No microphone found",
          recovery: "Connect or enable a microphone in your system sound settings, then click Retry Microphone.",
          badge: "missing",
          retryable: false,
          permissionDenied: false,
        };
      case "NotReadableError":
      case "TrackStartError":
        return {
          code: name,
          title: "Microphone is busy or unavailable",
          recovery: "Close other apps or browser tabs using the microphone (Zoom, Teams, Discord, OBS), then click Retry Microphone.",
          badge: "busy",
          retryable: false,
          permissionDenied: false,
        };
      case "OverconstrainedError":
      case "ConstraintNotSatisfiedError":
        return {
          code: name,
          title: "Microphone configuration unsupported",
          recovery: "Select a working default microphone in your browser/OS sound settings, then click Retry Microphone.",
          badge: "missing",
          retryable: false,
          permissionDenied: false,
        };
      case "SecurityError":
        return {
          code: name,
          title: "Microphone blocked by browser security",
          recovery: "Open BriefReady on http://localhost:8000, http://127.0.0.1:8000, or HTTPS with microphone access allowed.",
          badge: "denied",
          retryable: false,
          permissionDenied: true,
        };
      case "AbortError":
        return {
          code: name,
          title: "Microphone request interrupted",
          recovery: "Click Retry Microphone when you are ready.",
          badge: "unknown",
          retryable: false,
          permissionDenied: false,
        };
      default:
        return {
          code: name || "MediaError",
          title: "Could not access microphone",
          recovery: (rawMsg ? `${rawMsg}. ` : "") + "Check that your microphone is connected, allowed, and not used by another app, then click Retry Microphone.",
          badge: "unknown",
          retryable: false,
          permissionDenied: false,
        };
    }
  }

  function diagnoseVoiceSupport(env) {
    const e = env || {};
    const hasSpeechRecognition = Boolean(e.hasSpeechRecognition);
    const hasMediaDevices = Boolean(e.hasMediaDevices);
    const hasPermissionsApi = Boolean(e.hasPermissionsApi);
    const isSecureContext = e.isSecureContext !== false;

    if (!isSecureContext) {
      return {
        ok: false,
        badge: "insecure",
        title: "Insecure browser origin",
        recovery: "Browsers block microphone access on plain HTTP. Open BriefReady via http://localhost:8000, http://127.0.0.1:8000, or HTTPS.",
        hasSpeechRecognition,
        hasMediaDevices,
        hasPermissionsApi,
        isSecureContext,
      };
    }
    if (!hasSpeechRecognition) {
      return {
        ok: false,
        badge: "unsupported",
        title: "Voice recognition unsupported in this browser",
        recovery: "Web Speech API is unavailable. Please open BriefReady in Google Chrome or Microsoft Edge.",
        hasSpeechRecognition,
        hasMediaDevices,
        hasPermissionsApi,
        isSecureContext,
      };
    }
    if (!hasMediaDevices) {
      return {
        ok: false,
        badge: "unsupported",
        title: "Microphone API unsupported in this browser",
        recovery: "Your browser does not support getUserMedia audio access. Please use an up-to-date Google Chrome or Microsoft Edge browser.",
        hasSpeechRecognition,
        hasMediaDevices,
        hasPermissionsApi,
        isSecureContext,
      };
    }
    return {
      ok: true,
      badge: null,
      title: "",
      recovery: "",
      hasSpeechRecognition,
      hasMediaDevices,
      hasPermissionsApi,
      isSecureContext,
    };
  }

  const WAIT_PROFILES = {
    fast: 2000,
    standard: 3500,
    patient: 5000,
    manual: 0, // 0 means never auto-send; wait until user taps Done/Stop
  };

  /**
   * Accumulates interim + final SpeechRecognition chunks across natural pauses
   * and waits until the speaker stays silent for `silenceMs` before finalizing.
   * Passing silenceMs=0 keeps listening until flush() is called manually.
   */
  function createTurnBuffer(opts = {}) {
    const silenceMs = typeof opts.silenceMs === "number" ? opts.silenceMs : WAIT_PROFILES.standard;
    const setTimer = opts.setTimeout || setTimeout;
    const clearTimer = opts.clearTimeout || clearTimeout;
    const onFinalize = opts.onFinalize || (() => {});
    const onCountdown = opts.onCountdown || (() => {});

    let committed = "";
    let latestInterim = "";
    let timer = null;
    let closed = false;

    function getText() {
      return `${committed} ${latestInterim}`.replace(/\s+/g, " ").trim();
    }

    function cancelTimer() {
      if (timer !== null) {
        clearTimer(timer);
        timer = null;
      }
    }

    function flush() {
      if (closed) return "";
      cancelTimer();
      const finalTxt = getText();
      if (!finalTxt) return "";
      closed = true;
      onFinalize(finalTxt);
      return finalTxt;
    }

    function scheduleSilenceFinalize() {
      cancelTimer();
      if (closed || silenceMs <= 0 || !getText()) return;
      onCountdown(silenceMs);
      timer = setTimer(() => {
        timer = null;
        flush();
      }, silenceMs);
    }

    function push(finalChunk, interimChunk) {
      if (closed) return getText();
      if (finalChunk && String(finalChunk).trim()) {
        committed = `${committed} ${String(finalChunk).trim()}`.trim();
      }
      latestInterim = String(interimChunk || "").trim();
      if (getText()) {
        scheduleSilenceFinalize();
      }
      return getText();
    }

    function commitInterimOnRestart() {
      if (latestInterim) {
        committed = `${committed} ${latestInterim}`.trim();
        latestInterim = "";
      }
    }

    function dispose() {
      closed = true;
      cancelTimer();
    }

    return {
      push,
      flush,
      commitInterimOnRestart,
      getText,
      hasSpeech: () => Boolean(getText()),
      isClosed: () => closed,
      dispose,
    };
  }

  function isConversationalQuery(rawTranscript, match) {
    if (!rawTranscript || !String(rawTranscript).trim()) return false;
    const norm = normalizeText(rawTranscript);
    const words = norm.split(" ").filter(Boolean);
    if (words.length < 2) return false;

    // Never divert destructive or playback commands away from safety gates/controls
    if (match && (DESTRUCTIVE_INTENTS.has(match.intent) || ["stop_all", "pause_audio", "resume_audio", "dictate_brief", "analyze_request"].includes(match.intent))) {
      return false;
    }

    // Clear unknown utterance -> route to AI Assistant
    if (!match || match.intent === "unknown") {
      return true;
    }

    // Exact phrase match for short UI commands (e.g. "what is the score", "open risks") executes directly
    if (match.confidence >= 0.86) {
      return false;
    }

    // Longer natural questions that only hit a loose single keyword ("why is my readiness score only forty percent")
    // should be answered by the dedicated BriefReady AI Assistant!
    const questionStarter = /^(why|how|explain|describe|tell me|what are|what is|which|where|when|who|could you|can you explain|enna|epdi|yen)\b/;
    if (questionStarter.test(norm) && words.length >= 4) {
      return true;
    }
    if (words.length >= 6 && match.confidence < 0.85) {
      return true;
    }
    return false;
  }

  return {
    DESTRUCTIVE_INTENTS,
    TTS_LANG_MAP,
    WAIT_PROFILES,
    normalizeText,
    matchConfirmation,
    matchVoiceIntent,
    isConversationalQuery,
    createTurnBuffer,
    resolveOutputLang,
    buildMultilingualSummary,
    buildQuestionsSpeech,
    classifySpeechError,
    classifyMediaError,
    diagnoseVoiceSupport,
  };
});

