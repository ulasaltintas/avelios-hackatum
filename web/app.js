// Anamnesis browser client: patient generation, press-to-talk, playback, auto-ending, results.
"use strict";

const $ = (id) => document.getElementById(id);
const state = {
  status: null, personas: [], specialty: "any", persona: "random", sessionId: null, patient: null,
  busy: false, listening: false, ending: false, stream: null, recorder: null, microphoneRequest: null,
  recognition: null, heard: "", turns: 0, turnMs: [],
  playlist: [], playing: null, idleWaiters: [], readTimer: null, playDone: null, utterance: null,
  ready: false, identity: null,
  source: "real", difficulty: "realistic", realCounts: {},
};

// Where the patient comes from. "real" is instant and every fact is quote-checked against a recorded
// consultation; "generate" writes a brand-new patient (10-30 s).
const SOURCES = [
  { id: "real", label: "📚 Real interview", desc: "An instant patient from a real recorded consultation (Fareez, PriMock57, AgentClinic). Every fact is checked against what the real patient said." },
  { id: "generate", label: "✨ Generate a new patient", desc: "A brand-new patient written for you in 10-30 seconds, checked and reviewed automatically." },
];
const DIFFICULTIES = [
  { id: "gentle", label: "🌱 Gentle", desc: "The patient is open and shares related details readily." },
  { id: "realistic", label: "🩺 Realistic", desc: "Facts come out when you ask the right questions." },
  { id: "challenging", label: "🧗 Challenging", desc: "Vague and emotional at first; needs good questions, empathy and a reason before agreeing to tests." },
];

const EMOTIONS = { // emoji, colour, soft colour, browser-voice [rate, pitch]
  neutral: ["😐", "#6366f1", "#eef2ff", [1, 1]],
  anxious: ["😰", "#d97706", "#fffbeb", [1.15, 1.1]],
  worried: ["😟", "#ea580c", "#fff7ed", [1.05, 1.05]],
  in_pain: ["😣", "#e11d48", "#fff1f2", [0.9, 0.95]],
  tired: ["😴", "#64748b", "#f1f5f9", [0.85, 0.9]],
  embarrassed: ["😳", "#db2777", "#fdf2f8", [0.95, 1.05]],
  irritated: ["😠", "#dc2626", "#fef2f2", [1.1, 0.95]],
  sad: ["😢", "#2563eb", "#eff6ff", [0.85, 0.9]],
  relieved: ["😌", "#059669", "#ecfdf5", [1, 1]],
  amused: ["😄", "#ca8a04", "#fefce8", [1.05, 1.1]],
};
const PERSONA_EMOJI = { random: "🎲", anxious: "😰", chatty: "💬", downplayer: "🤷", matter_of_fact: "🙂",
  reserved: "🤐", frustrated: "😤", sceptical: "🤨" };
const SPECIALTY_EMOJI = {
  any: "🎲", respiratory: "🫁", cardiovascular: "❤️", gastrointestinal: "🍽️", musculoskeletal: "🦴",
  neurological: "🧠", genitourinary: "💧", endocrine: "⚖️", infection_ent: "🤧", mental_health: "🌧️",
};
const GEN_MESSAGES = ["Choosing a condition that fits them...", "Writing a medical history...",
  "Adding family and social history...", "Double-checking the story...", "Giving them a personality...",
  "The patient is in the waiting room..."];

// ---------------------------------------------------------------- utils --
async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({ error: `Server error ${res.status}` }));
  if (!res.ok) throw new Error(data.error || `Server error ${res.status}`);
  return data;
}

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

function show(view) {
  for (const id of ["setup", "talk", "results"]) $(id).hidden = id !== view;
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function showError(message) {
  $("error").textContent = message || "";
  $("error").hidden = !message;
}

const initials = (name) => name.split(" ").map((p) => p[0]).join("").slice(0, 2).toUpperCase();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---------------------------------------------------------------- setup --
function renderChips(containerId, items, current, onPick) {
  const box = $(containerId);
  box.replaceChildren();
  for (const item of items) {
    const chip = el("button", `chip${item.id === current ? " active" : ""}`, item.label);
    chip.type = "button";
    chip.disabled = Boolean(item.disabled);
    chip.onclick = () => onPick(item.id);
    box.append(chip);
  }
}

function renderChoices() {
  const hasReal = (state.realCounts.any || 0) > 0;
  if (!hasReal && state.source === "real") state.source = "generate";
  renderChips("sources", SOURCES.map((s) => ({ ...s, disabled: s.id === "real" && !hasReal })), state.source,
    (id) => { if (state.source !== id) { state.source = id; renderChoices(); loadIdentity(); } });
  $("source-desc").textContent = (SOURCES.find((s) => s.id === state.source) || {}).desc || "";
  renderChips("difficulties", DIFFICULTIES, state.difficulty, (id) => { state.difficulty = id; renderChoices(); });
  $("difficulty-desc").textContent = (DIFFICULTIES.find((d) => d.id === state.difficulty) || {}).desc || "";
  $("start").textContent = state.source === "real" ? "▶ Meet this patient" : "✨ Generate this patient and start";

  const specialties = $("specialties");
  specialties.replaceChildren();
  for (const s of state.specialties) {
    const count = state.source === "real" ? state.realCounts[s.id] || 0 : null;
    const label = `${SPECIALTY_EMOJI[s.id] || "🩺"} ${s.label}${count === null ? "" : ` · ${count}`}`;
    const chip = el("button", `chip${s.id === state.specialty ? " active" : ""}`, label);
    chip.type = "button";
    chip.onclick = () => { if (state.specialty !== s.id) { state.specialty = s.id; renderChoices(); loadIdentity(); } };
    specialties.append(chip);
  }
  const personas = $("personas");
  personas.replaceChildren();
  const options = [{ persona_id: "random", label: "Surprise me", description: "A random personality: you find out by talking to them." }, ...state.personas];
  for (const p of options) {
    const card = el("button", `choice${p.persona_id === state.persona ? " active" : ""}`);
    card.type = "button";
    card.append(el("span", null, PERSONA_EMOJI[p.persona_id] || "🙂"), document.createTextNode(p.label));
    card.onclick = () => { state.persona = p.persona_id; renderChoices(); };
    personas.append(card);
  }
  const chosen = options.find((p) => p.persona_id === state.persona);
  $("persona-desc").textContent = chosen ? chosen.description : "";
}

// The next patient's name, age and sex (picked by the server in code, free). Their condition, story and
// mood are only generated when Start is clicked, fitting this person.
async function loadIdentity() {
  if (state.source === "real") {  // a real interview: the patient is picked when you start
    state.identity = null;
    $("next-patient").hidden = true;
    return;
  }
  try {
    state.identity = await api(`/api/identity?specialty=${encodeURIComponent(state.specialty)}`);
    const p = state.identity;
    $("np-avatar").textContent = initials(p.name);
    $("np-text").textContent = `${p.name}, ${p.age}-year-old ${p.gender}`;
    $("next-patient").hidden = false;
  } catch {
    state.identity = null;  // Start still works: the server then picks someone itself
    $("next-patient").hidden = true;
  }
}

// ------------------------------------------------------------- emotion --
function setEmotion(emotion) {
  const [emoji, colour, soft] = EMOTIONS[emotion] || EMOTIONS.neutral;
  document.documentElement.style.setProperty("--emo", colour);
  document.documentElement.style.setProperty("--emo-soft", soft);
  const badge = $("emotion");
  badge.textContent = `${emoji} ${(emotion || "neutral").replace("_", " ")}`;
  badge.classList.remove("pop"); void badge.offsetWidth; badge.classList.add("pop");
}

function setSpeaking(on) { $("avatar-wrap").classList.toggle("speaking", on); }

// ---------------------------------------------------------------- chat --
function addRow(role, text, emotion) {
  const row = el("div", `row ${role}`);
  const bubble = el("div", "bubble");
  const label = role === "doctor" ? "You" : `${state.patient.name}${emotion ? ` · ${(EMOTIONS[emotion] || EMOTIONS.neutral)[0]}` : ""}`;
  bubble.append(el("span", "who", label));
  if (text === null) {
    const dots = el("span", "dots");
    dots.append(el("i"), el("i"), el("i"));
    bubble.append(dots);
  } else {
    bubble.append(document.createTextNode(text));
  }
  if (role === "patient") row.append(el("div", "face", initials(state.patient.name)));
  row.append(bubble);
  $("log").append(row);
  $("log").scrollTop = $("log").scrollHeight;
  return row;
}

function setBusy(busy) {
  state.busy = busy;
  $("end").disabled = busy || state.ending;
  // Talking and typing stay possible while the patient answers: that is how a student interrupts.
  for (const id of ["talk-btn", "text-input"]) $(id).disabled = state.ending;
  $("text-form").querySelector("button").disabled = state.ending;
}

// The student starts talking or typing while the patient is still answering: stop the patient now.
function interrupt() {
  const turn = state.current;
  if (turn && !turn.finished) turn.cut = true;
  stopPlayback();
}

function updateStats(resp) {
  $("stat-q").textContent = String(state.turns);
  if (resp && resp.facts_found !== undefined) $("stat-f").textContent = String(resp.facts_found);
  if (state.turnMs.length) {
    const avg = state.turnMs.reduce((a, b) => a + b, 0) / state.turnMs.length;  // time until the patient speaks
    $("stat-t").textContent = `${(avg / 1000).toFixed(1)}s`;
  }
  if (resp && state.status.mode === "openai") $("cost").textContent = `~$${resp.session_cost_usd.toFixed(3)} spent this session`;
}

function showTimings(resp) {
  const t = resp.timings_ms;
  const pills = [];
  if (t.stt !== undefined) pills.push(["🎧 hearing", t.stt, "bg-sky-100 text-sky-700"]);
  pills.push(["🧠 thinking", t.llm, "bg-violet-100 text-violet-700"]);
  if (t.tts !== undefined) pills.push(["🗣️ voice", t.tts, "bg-pink-100 text-pink-700"]);
  const box = $("timings");
  box.replaceChildren(...pills.map(([label, ms, cls]) => el("span", `pill ${cls}`, `${label} ${ms} ms`)));
  if (t.first_audio !== undefined) {
    box.append(el("span", "pill bg-emerald-600 text-white", `💬 first words after ${(t.first_audio / 1000).toFixed(2)} s`));
  }
  box.append(el("span", "pill bg-slate-800 text-white", `⏱️ ${(t.total / 1000).toFixed(2)} s total`));
  if (resp.jargon && resp.jargon.length) box.append(el("span", "pill bg-rose-100 text-rose-700", `jargon: ${resp.jargon.join(", ")}`));
}

// ------------------------------------------------------------ playback --
// Audio pieces (the reply's first sentence, then the rest) play one after another.
function enqueue(src, { onStart = null } = {}) {
  state.playlist.push({ src, onStart });
  pump();
}

function pump() {
  if (state.playing) return;
  const item = state.playlist.shift();
  if (!item) { setSpeaking(false); notifyIdle(); return; }
  const audio = new Audio(item.src);
  state.playing = audio;
  if (item.onStart) item.onStart();
  setSpeaking(true);
  const next = () => { if (state.playing === audio) { state.playing = null; pump(); } };
  audio.onended = next; audio.onerror = next;
  audio.play().catch(next);
}

function notifyIdle() {
  const waiters = state.idleWaiters;
  state.idleWaiters = [];
  waiters.forEach((resolve) => resolve());
}

// Resolves once everything queued has been played (or playback was stopped).
function whenIdle() {
  return new Promise((resolve) => {
    if (!state.playing && !state.playlist.length) resolve(); else state.idleWaiters.push(resolve);
  });
}

function stopPlayback() {
  state.playlist = [];
  if (state.playing) { const audio = state.playing; state.playing = null; audio.pause(); }
  if (window.speechSynthesis) speechSynthesis.cancel();
  if (state.readTimer) { clearTimeout(state.readTimer); state.readTimer = null; }
  if (state.playDone) { const done = state.playDone; state.playDone = null; done(); }
  setSpeaking(false);
  notifyIdle();
}

function pickBrowserVoice() {
  const voices = speechSynthesis.getVoices().filter((v) => v.lang.startsWith("en"));
  const female = /female|aria|jenny|zira|samantha|susan|hazel|libby|sonia/i;
  const male = /\bmale|guy|david|mark|daniel|george|ryan|alex/i;
  const wantFemale = state.patient.gender.toLowerCase().startsWith("f");
  return voices.find((v) => (wantFemale ? female.test(v.name) : male.test(v.name) && !/female/i.test(v.name))) || voices[0];
}

// Plays the reply; resolves when the patient has finished speaking.
function play(resp, text, emotion) {
  if (resp.audio_b64) {
    enqueue(`data:${resp.audio_mime};base64,${resp.audio_b64}`);
    return whenIdle();
  }
  stopPlayback();
  return new Promise((resolve) => {
    const done = () => {
      if (state.playDone !== done) return;  // already finished or interrupted
      state.playDone = null; state.utterance = null;
      if (state.readTimer) { clearTimeout(state.readTimer); state.readTimer = null; }
      setSpeaking(false); resolve();
    };
    state.playDone = done;
    if ($("speak").checked && state.status.voice === "browser" && window.speechSynthesis) {
      const utterance = new SpeechSynthesisUtterance(text);
      state.utterance = utterance;  // keep a reference: Chrome may otherwise drop it before it finishes
      const [rate, pitch] = (EMOTIONS[emotion] || EMOTIONS.neutral)[3];
      utterance.rate = rate; utterance.pitch = pitch;
      const voice = pickBrowserVoice();
      if (voice) utterance.voice = voice;
      utterance.onend = done; utterance.onerror = done;
      setSpeaking(true);
      speechSynthesis.speak(utterance);
      state.readTimer = setTimeout(done, 20000);  // safety net if the browser never reports the end
    } else {
      setSpeaking(true);
      state.readTimer = setTimeout(done, Math.min(4000, Math.max(1500, text.length * 45))); // time to read it
    }
  });
}

// ------------------------------------------------------------- talking --
// Turns run one after another: a question asked while the patient is still answering waits for that
// (interrupted) turn to finish on the server, then goes out with what the student actually heard.
function sendTurn(payload) {
  if (state.ending) return Promise.resolve();
  state.chain = (state.chain || Promise.resolve()).then(() => runTurn(payload)).catch(() => {});
  return state.chain;
}

async function runTurn(payload) {
  if (state.ending || !state.sessionId) return;
  const voiced = $("speak").checked && state.status.voice !== "browser";
  const turn = { heard: [], cut: false, finished: false };
  const heardBefore = state.pendingHeard;
  state.pendingHeard = null;
  state.current = turn;
  setBusy(true); showError("");
  document.querySelector(".waiting-hint")?.remove();  // the conversation has started
  if (payload.text) addRow("doctor", payload.text);
  const thinking = addRow("patient", null);
  let replyRow = null, resp = null, gotAudio = false;
  const showReply = (text, emotion) => {
    if (!replyRow) { thinking.remove(); replyRow = addRow("patient", text, emotion); setEmotion(emotion); }
    else replyRow.querySelector(".bubble").lastChild.textContent = text;
  };
  try {
    const res = await fetch("/api/turn", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: state.sessionId, stream: true, speak: voiced,
        ...(heardBefore !== null && heardBefore !== undefined ? { interrupted_heard: heardBefore } : {}), ...payload }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new Error(data.error || `Server error ${res.status}`);
    }
    for await (const ev of readEvents(res)) {
      if (ev.type === "transcript" && !payload.text) {
        $("log").insertBefore(addRow("doctor", ev.text), thinking);
      } else if (ev.type === "audio") {
        if (turn.cut) continue;  // the student already interrupted: don't play the rest
        gotAudio = true;  // show each piece's words as it starts playing
        enqueue(`data:${ev.mime};base64,${ev.audio_b64}`, {
          onStart: () => { turn.heard.push(ev.text); showReply(turn.heard.join(" "), ev.emotion); },
        });
      } else if (ev.type === "done") {
        resp = ev;
      } else if (ev.type === "error") {
        throw new Error(ev.error);
      }
    }
    if (!resp) throw new Error("The connection ended before the patient finished.");
    if (!voiced) showReply(resp.reply, resp.emotion);  // text mode: the student reads the whole reply
    setEmotion(resp.emotion);
    state.turns += 1; state.turnMs.push(resp.timings_ms.first_audio ?? resp.timings_ms.total);
    showTimings(resp); updateStats(resp);
    const spoken = gotAudio ? whenIdle() : (voiced ? Promise.resolve() : play(resp, resp.reply, resp.emotion));
    spoken.then(() => {
      if (voiced && turn.cut) {  // cut off: show and remember only what was heard
        const heard = turn.heard.join(" ");
        state.pendingHeard = heard;
        showReply(heard ? `${heard} —` : "—", resp.emotion);
      } else {
        showReply(resp.reply, resp.emotion);
      }
      turn.finished = true;
    });
    if (resp.ending && !turn.cut) {
      state.ending = true;
      $("leaving").hidden = false;
      await Promise.race([spoken, sleep(15000)]);
      await sleep(700);
      await endSession();
    }
  } catch (err) {
    // The server takes a failed turn back, so don't leave half a reply playing or on screen.
    stopPlayback();
    thinking.remove();
    if (replyRow) replyRow.remove();
    showError(`${err.message} Please ask again.`);
  } finally {
    setBusy(false);
  }
}

// Newline-delimited JSON events from a streamed response.
async function* readEvents(res) {
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let i;
      while ((i = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, i).trim();
        buffer = buffer.slice(i + 1);
        if (line) yield JSON.parse(line);
      }
    }
    buffer += decoder.decode();  // flush any last bytes
    if (buffer.trim()) yield JSON.parse(buffer);
  } finally {
    reader.cancel().catch(() => {});  // stop reading if we bail out early (e.g. an error event)
  }
}

function setListening(listening) {
  state.listening = listening;
  const button = $("talk-btn");
  const label = listening ? "Stop recording" : "Press to talk";
  button.classList.toggle("listening", listening);
  button.setAttribute("aria-label", label);
  button.title = label;
}

async function startListening() {
  if (state.listening || state.ending || !state.sessionId) return;
  interrupt(); // talking over the patient cuts them off
  showError("");
  setListening(true);
  try {
    if (state.status.voice !== "browser") {
      if (!state.stream) {
        const request = state.microphoneRequest ?? navigator.mediaDevices.getUserMedia({ audio: true });
        state.microphoneRequest = request;
        try {
          const stream = await request;
          if (state.microphoneRequest !== request) {
            if (state.stream !== stream) stream.getTracks().forEach((track) => track.stop());
            return;
          }
          state.stream = stream;
        } finally {
          if (state.microphoneRequest === request) state.microphoneRequest = null;
        }
      }
      if (!state.listening || state.recorder) return;
      const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"].find((m) => MediaRecorder.isTypeSupported(m));
      state.recorder = new MediaRecorder(state.stream, mime ? { mimeType: mime } : undefined);
      const recorder = state.recorder;
      const chunks = [];
      recorder.ondataavailable = (e) => e.data.size && chunks.push(e.data);
      recorder.onstop = async () => {
        const blob = new Blob(chunks, { type: recorder.mimeType });
        if (blob.size < 1500) return showError("That was too short. Press to talk and try again.");
        const ext = recorder.mimeType.includes("mp4") ? "mp4" : "webm";
        const b64 = await new Promise((resolve) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result.split(",")[1]);
          reader.readAsDataURL(blob);
        });
        sendTurn({ audio_b64: b64, audio_name: `speech.${ext}` });
      };
      recorder.start();
    } else {
      const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!Recognition) throw new Error("This browser has no speech recognition. Use Chrome or Edge, or type instead.");
      const recognition = new Recognition();
      recognition.lang = "en-US"; recognition.continuous = true; recognition.interimResults = true;
      state.heard = "";
      let failed = null;
      recognition.onresult = (e) => {
        state.heard = Array.from(e.results).map((r) => r[0].transcript).join(" ").trim();
        $("text-input").value = state.heard;
      };
      recognition.onerror = (e) => { failed = e.error; };
      // Runs once when recognition ends, whether the student pressed stop or the browser stopped it early.
      recognition.onend = () => {
        if (state.recognition !== recognition) return;
        state.recognition = null;
        setListening(false);
        const text = (state.heard || $("text-input").value).trim();
        $("text-input").value = "";
        if (text) sendTurn({ text });
        else showError(failed === "not-allowed" ? "Microphone access was blocked. Allow it in the browser and try again."
          : "I didn't catch anything. Try again or type.");
      };
      state.recognition = recognition;
      recognition.start();
    }
  } catch (err) {
    setListening(false);
    showError(err.name === "NotAllowedError" ? "Microphone access was blocked. Allow it in the browser and try again." : err.message);
  }
}

function stopListening() {
  if (!state.listening) return;
  setListening(false);
  if (state.recorder) {
    const recorder = state.recorder;
    state.recorder = null;
    recorder.stop();
  } else if (state.recognition) {
    state.recognition.stop();  // its onend sends what was heard
  }
}

// ----------------------------------------------------------- lifecycle --
async function startSession() {
  if (!state.ready) return;  // the page hasn't finished loading its options yet
  $("start").disabled = true;
  $("generating").hidden = false;
  let i = 0;
  const messages = state.source === "real" ? ["Bringing your patient in..."] : GEN_MESSAGES;
  const ticker = setInterval(() => {
    i = Math.min(i + 1, messages.length - 1);
    $("gen-text").textContent = messages[i];
  }, 1800);
  $("gen-text").textContent = messages[0];
  try {
    const resp = await api("/api/session", {
      specialty: state.specialty, persona_id: state.persona, identity: state.identity,
      source: state.source, difficulty: state.difficulty,
      speak: $("speak").checked && state.status.voice !== "browser",
    });
    stopPlayback();
    Object.assign(state, { sessionId: resp.session_id, patient: resp.patient, ending: false, turns: 0, turnMs: [],
      chain: Promise.resolve(), current: null, pendingHeard: null });
    const p = resp.patient;
    $("avatar").textContent = initials(p.name);
    $("patient-name").textContent = p.name;
    const age = p.age_text ? `${p.age_text} old` : `${p.age}-year-old`;
    $("patient-meta").textContent = [`${age} ${p.gender}`, p.occupation].filter(Boolean).join(" · ");
    $("patient-tags").replaceChildren(
      el("span", "tag", `${PERSONA_EMOJI[resp.persona.persona_id] || "🙂"} ${state.persona === "random" ? "Personality: hidden" : resp.persona.label}`),
      el("span", "tag", `${SPECIALTY_EMOJI[state.specialty] || "🩺"} ${state.specialty === "any" ? "Surprise case" : resp.specialty}`),
    );
    if (resp.real) $("patient-tags").append(el("span", "tag", "📚 Real interview"));
    if (resp.speaker && resp.speaker.toLowerCase() !== "patient") $("patient-tags").append(el("span", "tag", `👪 You're talking to the ${resp.speaker}`));
    if (resp.difficulty && resp.difficulty !== "realistic") $("patient-tags").append(el("span", "tag", (DIFFICULTIES.find((d) => d.id === resp.difficulty) || {}).label || resp.difficulty));
    if (resp.note) $("patient-tags").append(el("span", "tag", `ℹ️ ${resp.note}`));
    if (state.persona === "random") $("patient-tags").firstChild.textContent = "🎲 Personality: find out";
    $("log").replaceChildren(); $("timings").replaceChildren(); $("cost").textContent = "";
    $("leaving").hidden = true; $("stat-f").textContent = "0"; $("stat-t").textContent = "-";
    updateStats();
    show("talk");
    setBusy(false);
    // The doctor opens the consultation: the patient waits until the student speaks.
    setEmotion(resp.emotion);
    $("log").append(el("p", "waiting-hint", `${p.name} is waiting for you. Greet them to begin (press the mic or type).`));
    $("text-input").focus();
  } catch (err) {
    alert(`Could not create a patient: ${err.message}`);
  } finally {
    clearInterval(ticker);
    $("generating").hidden = true;
    $("start").disabled = false;
  }
}

async function endSession() {
  if (!state.sessionId) return;
  stopPlayback();
  state.ending = true;
  if (state.recorder) state.recorder.onstop = null;
  const recognition = state.recognition;
  state.recognition = null;
  stopListening();
  recognition?.stop();
  state.microphoneRequest = null;
  setBusy(true);
  $("end").textContent = "Writing feedback...";
  try {
    const result = await api("/api/end", { session_id: state.sessionId });
    renderResults(result);
    show("results");
    requestAnimationFrame(() => requestAnimationFrame(animateResults));
    if (state.stream) { state.stream.getTracks().forEach((t) => t.stop()); state.stream = null; }  // mic off
  } catch (err) {
    $("leaving").hidden = true;
    showError(`Couldn't finish the consultation: ${err.message} Press "End consultation" to try again.`);
  } finally {
    $("end").textContent = "End consultation";
    state.ending = false;
    setBusy(false);
  }
}

// ------------------------------------------------------------- results --
function ring(target, percent, caption, colour) {
  const r = 46, c = 2 * Math.PI * r;
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 108 108");
  for (const cls of ["track", "value"]) {
    const circle = document.createElementNS(ns, "circle");
    circle.setAttribute("cx", "54"); circle.setAttribute("cy", "54"); circle.setAttribute("r", String(r));
    circle.setAttribute("class", cls);
    if (cls === "value") {
      circle.style.stroke = colour;
      circle.style.strokeDasharray = String(c);
      circle.style.strokeDashoffset = String(c);
      circle.dataset.target = String(c * (1 - (percent ?? 0) / 100));
    }
    svg.append(circle);
  }
  const num = el("div", "num", percent === null ? "-" : "0%");
  num.dataset.target = String(percent ?? "");
  target.replaceChildren(svg, num, el("div", "cap", caption));
}

function animateResults() {
  document.querySelectorAll(".ring-stat .value").forEach((c) => { c.style.strokeDashoffset = c.dataset.target; });
  document.querySelectorAll(".bar > i").forEach((b) => { b.style.width = b.dataset.width; });
  document.querySelectorAll(".ring-stat .num").forEach((n) => {
    const target = Number(n.dataset.target);
    if (!n.dataset.target) return;
    const t0 = performance.now();
    const step = (now) => {
      const k = Math.min(1, (now - t0) / 1200);
      n.textContent = `${Math.round(target * (1 - Math.pow(1 - k, 3)))}%`;
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  });
}

function card(title, items, cls) {
  if (!items || !items.length) return null;
  const box = el("div", `fb-card ${cls}`);
  box.append(el("h3", null, title));
  const ul = el("ul");
  items.forEach((i) => ul.append(el("li", null, i)));
  box.append(ul);
  return box;
}

function renderResults(r) {
  const c = r.coverage;
  $("res-patient").textContent = `${state.patient.name}, ${state.patient.age} · ${r.turns} questions` +
    (r.saved_to ? ` · saved to ${r.saved_to}` : "");
  ring($("ring-key"), c.key_percent, "key facts found", "#6366f1");
  ring($("ring-all"), c.percent, "all facts found", "#06b6d4");
  $("res-q").textContent = String(r.turns);
  $("res-t").textContent = r.avg_turn_ms === null ? "-" : `${(r.avg_turn_ms / 1000).toFixed(1)}s`;

  const missed = $("missed");
  missed.replaceChildren();
  missed.className = "space-y-6";
  missed.append(el("p", "text-center text-xs text-slate-500", r.coverage_method === "evidence"
    ? "Every fact was checked against the transcript: ✓ fully said, ◐ partly said (half credit), ✗ never came up."
    : "Approximate: based on the patient's own live tracking (mock mode or the evidence check failed)."));
  const m = card("🎯 Key facts you didn't uncover", c.missed_key, "border-rose-200 bg-rose-50/80 text-rose-900");
  if (m) missed.append(m);
  const half = card("◐ Key facts you only partly uncovered",
    (c.partial_key || []).map((p) => `${p.clinical}${p.missing ? ` (missing: ${p.missing})` : ""}`),
    "border-amber-200 bg-amber-50/80 text-amber-900");
  if (half) missed.append(half);

  $("diagnosis").textContent = r.diagnosis || "Not given for this case.";
  $("diagnosis").classList.remove("shown");
  $("reveal").hidden = false;

  const fb = $("feedback");
  fb.replaceChildren();
  if (r.feedback_note) fb.append(el("p", "note", r.feedback_note));  // shown even when feedback exists
  if (r.feedback) {
    const f = r.feedback;
    if (f.overall) {  // older results only: the written summary is no longer generated
      const overall = el("div", "glass p-6");
      overall.append(el("h3", "text-lg font-bold mb-2", "💬 Your teacher's feedback"), el("p", "text-slate-700", f.overall));
      fb.append(overall);
    }
    const grid = el("div", "grid gap-6 md:grid-cols-2");
    [card("✅ What went well", f.strengths, "border-emerald-200 bg-emerald-50/80 text-emerald-900"),
      card("📈 What to improve", f.improvements, "border-amber-200 bg-amber-50/80 text-amber-900"),
      f.communication && card("🗣️ Communication", [  // older results only: no longer generated
        `Open questions: ${f.communication.open_questions}`, `Empathy: ${f.communication.empathy}`,
        `Structure: ${f.communication.structure}`,
        `Jargon you used: ${f.communication.jargon_used.join(", ") || "none"}`], "border-sky-200 bg-sky-50/80 text-sky-900"),
      card("🩺 Diagnoses your history points to", f.likely_diagnoses_from_history, "border-violet-200 bg-violet-50/80 text-violet-900"),
    ].forEach((x) => x && grid.append(x));
    fb.append(grid);
    if (f.history) {  // older results only: the structured history is no longer generated
    const hist = el("details", "glass p-6");
    hist.append(el("summary", "cursor-pointer font-bold text-indigo-700", "📝 The patient history you took (structured)"));
    const dl = el("dl", "mt-4 space-y-3");
    for (const [k, v] of Object.entries(f.history)) {
      dl.append(el("dt", "text-xs font-bold uppercase tracking-wide text-slate-500", k.replaceAll("_", " ")), el("dd", "text-slate-700", v));
    }
    hist.append(dl);
    fb.append(hist);
    }
  }

  const cats = $("categories");
  cats.replaceChildren();
  for (const cat of c.categories) {
    const partial = cat.partial || [];
    const total = cat.found.length + partial.length + cat.missed.length;
    const score = cat.found.length + partial.length / 2;
    const box = el("div");
    const head = el("div", "mb-1 flex items-center justify-between text-sm");
    head.append(el("span", "font-semibold capitalize", cat.category),
      el("span", "text-slate-500", `${cat.found.length} ✓${partial.length ? ` · ${partial.length} ◐` : ""} of ${total}`));
    const bar = el("div", "bar");
    const fill = el("i");
    fill.dataset.width = `${Math.round((100 * score) / total)}%`;
    bar.append(fill);
    const ul = el("ul", "mt-2 space-y-2 text-sm");
    const item = (cls, text, quote, note) => {
      const li = el("li", cls, text);
      if (quote) li.append(el("span", "block pl-5 text-xs italic text-slate-500", `“${quote}”`));
      if (note) li.append(el("span", "block pl-5 text-xs text-amber-700", note));
      ul.append(li);
    };
    const keyTag = (f) => (f.key ? " (key)" : "");
    cat.found.forEach((f) => item("text-emerald-700", `✓ ${f.clinical}${keyTag(f)}`, f.evidence));
    partial.forEach((f) => item("text-amber-700", `◐ ${f.clinical}${keyTag(f)}`, f.evidence, f.missing && `missing: ${f.missing}`));
    cat.missed.forEach((f) => item(f.key ? "font-semibold text-rose-600" : "text-slate-400", `✗ ${f.clinical}${keyTag(f)}`,
      "", f.unverified ? "(a quote offered as evidence wasn't in the transcript, so it doesn't count)" : ""));
    box.append(head, bar, ul);
    cats.append(box);
  }
}

// ---------------------------------------------------------------- init --
async function init() {
  try {
    state.status = await api("/api/status");
    const options = await api("/api/cases");
    state.personas = options.personas;
    state.specialties = options.specialties;
    state.realCounts = options.real_case_counts || {};
    const mock = state.status.mode === "mock";
    $("mode").textContent = mock ? "● mock mode (offline)" : `● live · ${state.status.models.chat}`;
    $("mode").classList.toggle("mock", mock);
    $("mock-note").hidden = !mock;
    renderChoices();
    await loadIdentity();
    state.ready = true;
    $("start").disabled = false;
  } catch (err) {
    $("mode").textContent = "server not reachable";
    alert(`Could not reach the Anamnesis server: ${err.message}`);
  }
}

$("start").onclick = startSession;
$("again").onclick = () => { state.sessionId = null; show("setup"); loadIdentity(); };
$("np-reroll").onclick = loadIdentity;
$("end").onclick = endSession;
$("reveal").onclick = () => { $("diagnosis").classList.add("shown"); $("reveal").hidden = true; };
$("text-form").onsubmit = (e) => {
  e.preventDefault();
  const text = $("text-input").value.trim();
  if (text && !state.ending) { $("text-input").value = ""; interrupt(); sendTurn({ text }); }
};
function toggleTalk() {
  if (state.listening) stopListening();
  else startListening();
}

$("talk-btn").addEventListener("click", toggleTalk);
document.addEventListener("keydown", (e) => {
  if (e.code !== "Space" || e.defaultPrevented || $("talk").hidden) return;
  if (e.target instanceof Element && e.target.closest("button, input, textarea, select, a[href], [contenteditable]")) return;
  e.preventDefault();
  if (!e.repeat) toggleTalk();
});
if (window.speechSynthesis) speechSynthesis.onvoiceschanged = () => {};
init();
