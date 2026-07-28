import * as THREE from "./vendor/three.module.min.js";

const DEFAULT_CODEX_MODEL = "gpt-5.3-codex-spark";
const QUESTION_PRIZES = [
  500,
  1_000,
  2_500,
  5_000,
  10_000,
  25_000,
  50_000,
  100_000,
  250_000,
  1_000_000,
];

const dom = {
  studio: document.querySelector("#studio"),
  fallback: document.querySelector("[data-webgl-fallback]"),
  setup: document.querySelector("[data-setup]"),
  start: document.querySelector("[data-start]"),
  startLabel: document.querySelector("[data-start-label]"),
  startRound: document.querySelector("[data-start-round]"),
  checkpointNote: document.querySelector("[data-checkpoint-note]"),
  setupError: document.querySelector("[data-setup-error]"),
  narratorToggle: document.querySelector("[data-toggle-narrator]"),
  narratorAudio: document.querySelector("[data-narrator-audio]"),
  presenterSubtitles: document.querySelector("[data-presenter-subtitles]"),
  presenterSubtitleText: document.querySelector(
    "[data-presenter-subtitle-text]",
  ),
  models: {
    claude: document.querySelector('[data-model="claude"]'),
    codex: document.querySelector('[data-model="codex"]'),
  },
  status: {
    claude: document.querySelector('[data-status="claude"]'),
    codex: document.querySelector('[data-status="codex"]'),
  },
  modelLabels: {
    claude: document.querySelector("[data-claude-model-label]"),
    codex: document.querySelector("[data-codex-model-label]"),
  },
  roundNumber: document.querySelector("[data-round-number]"),
  questionValue: document.querySelector("[data-question-value]"),
  progress: document.querySelector("[data-progress]"),
  hostLine: document.querySelector("[data-host-line]"),
  source: document.querySelector("[data-question-source]"),
  subject: document.querySelector("[data-question-subject]"),
  question: document.querySelector("[data-question]"),
  questionScroll: document.querySelector("[data-question-scroll]"),
  expandQuestion: document.querySelector("[data-expand-question]"),
  choices: [...document.querySelectorAll("[data-choice]")],
  roundAction: document.querySelector("[data-round-action]"),
  actionLabel: document.querySelector("[data-action-label]"),
  groundTruth: document.querySelector("[data-ground-truth]"),
  questionModal: document.querySelector("[data-question-modal]"),
  modalRound: document.querySelector("[data-modal-round]"),
  fullQuestion: document.querySelector("[data-full-question]"),
  closeQuestion: document.querySelector("[data-close-question]"),
  final: document.querySelector("[data-final]"),
  finalTitle: document.querySelector("[data-final-title]"),
  finalScore: document.querySelector("[data-final-score]"),
  restart: document.querySelector("[data-restart]"),
  live: document.querySelector("[data-live-region]"),
  winnings: Object.fromEntries(
    ["claude", "codex"].map((name) => [
      name,
      document.querySelector(`[data-winnings="${name}"]`),
    ]),
  ),
  prizeStacks: Object.fromEntries(
    ["claude", "codex"].map((name) => [
      name,
      document.querySelector(`[data-prize-stack="${name}"]`),
    ]),
  ),
};

const state = {
  questions: [],
  statuses: null,
  round: 0,
  scores: { claude: 0, codex: 0 },
  winnings: { claude: 0, codex: 0 },
  prizeWins: { claude: [], codex: [] },
  settled: false,
  racing: false,
  started: false,
  checkpoint: null,
  episodeId: null,
  episodeDayTime: null,
  openingNarrations: {},
  narrationPromise: null,
  timerInterval: null,
  timerStartedAt: { claude: 0, codex: 0 },
  timerFinished: { claude: true, codex: true },
};

const narrator = {
  enabled: true,
  supported: Boolean(dom.narratorAudio),
  audio: dom.narratorAudio,
  subtitleChunks: [],
  subtitleIndex: -1,
  subtitleHideTimeout: null,
};

const contestantDom = Object.fromEntries(
  ["claude", "codex"].map((name) => [
    name,
    {
      panel: document.querySelector(`[data-contestant="${name}"]`),
      score: document.querySelector(`[data-score="${name}"]`),
      card: document.querySelector(`[data-answer-card="${name}"]`),
      state: document.querySelector(`[data-result-state="${name}"]`),
      answer: document.querySelector(`[data-answer="${name}"]`),
      verdict: document.querySelector(`[data-verdict="${name}"]`),
      latency: document.querySelector(`[data-latency="${name}"]`),
    },
  ]),
);

for (let index = 0; index < 10; index += 1) {
  const step = document.createElement("li");
  step.setAttribute("aria-label", `Round ${index + 1}`);
  dom.progress.append(step);
}

function formatRound(value) {
  return String(value).padStart(2, "0");
}

function formatCurrency(value) {
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  }).format(value);
}

function cashBagSize(value) {
  const minimum = Math.log10(QUESTION_PRIZES[0]);
  const maximum = Math.log10(QUESTION_PRIZES.at(-1));
  const position = (Math.log10(value) - minimum) / (maximum - minimum);
  return Math.round(82 + position * 70);
}

function renderPrizeState(newWinner = null) {
  for (const name of ["claude", "codex"]) {
    dom.winnings[name].textContent =
      `${formatCurrency(state.winnings[name])} won`;
    const stack = dom.prizeStacks[name];
    stack.replaceChildren();
    state.prizeWins[name].forEach((value, index, values) => {
      const bag = document.createElement("div");
      bag.className = "cash-bag";
      if (newWinner === name && index === values.length - 1) {
        bag.classList.add("is-new");
      }
      bag.style.setProperty("--bag-size", `${cashBagSize(value)}px`);
      const image = document.createElement("img");
      image.src = "/static/assets/money-bag-clear.svg";
      image.alt = "";
      const label = document.createElement("span");
      label.textContent = formatCurrency(value);
      bag.append(image, label);
      stack.append(bag);
    });
  }
}

function truncateForStage(value, limit = 230) {
  const compact = value.replace(/\s+/g, " ").trim();
  if (compact.length <= limit) return compact;
  return `${compact.slice(0, limit - 3).trimEnd()}...`;
}

function stopNarration() {
  if (!narrator.audio) return;
  narrator.audio.pause();
  narrator.audio.currentTime = 0;
  hidePresenterSubtitles();
}

function splitNarrationForSubtitles(text, wordsPerChunk = 10) {
  const words = text.trim().split(/\s+/).filter(Boolean);
  const chunks = [];
  for (let index = 0; index < words.length; index += wordsPerChunk) {
    chunks.push(words.slice(index, index + wordsPerChunk).join(" "));
  }
  return chunks;
}

function hidePresenterSubtitles() {
  window.clearTimeout(narrator.subtitleHideTimeout);
  narrator.subtitleHideTimeout = null;
  narrator.subtitleIndex = -1;
  narrator.subtitleChunks = [];
  dom.presenterSubtitles.classList.remove("is-speaking");
  dom.presenterSubtitles.hidden = true;
  dom.presenterSubtitleText.textContent = "";
  dom.hostLine.classList.remove("is-captioned");
}

function showPresenterSubtitle(index) {
  if (!narrator.subtitleChunks.length) return;
  const safeIndex = Math.max(
    0,
    Math.min(index, narrator.subtitleChunks.length - 1),
  );
  if (safeIndex === narrator.subtitleIndex) return;
  narrator.subtitleIndex = safeIndex;
  dom.presenterSubtitleText.textContent = narrator.subtitleChunks[safeIndex];
  dom.presenterSubtitles.hidden = false;
  dom.hostLine.classList.add("is-captioned");
  dom.presenterSubtitles.classList.remove("is-speaking");
  requestAnimationFrame(() => {
    dom.presenterSubtitles.classList.add("is-speaking");
  });
}

function syncPresenterSubtitle() {
  const audio = narrator.audio;
  if (!audio || !narrator.subtitleChunks.length) return;
  if (!Number.isFinite(audio.duration) || audio.duration <= 0) {
    showPresenterSubtitle(0);
    return;
  }
  const progress = Math.min(audio.currentTime / audio.duration, 0.999999);
  showPresenterSubtitle(
    Math.floor(progress * narrator.subtitleChunks.length),
  );
}

function playNarration(audioUrl, narrationText) {
  if (
    !narrator.enabled ||
    !narrator.supported ||
    !audioUrl ||
    !narrationText
  ) {
    return;
  }
  stopNarration();
  narrator.subtitleChunks = splitNarrationForSubtitles(narrationText);
  narrator.subtitleIndex = -1;
  const audio = narrator.audio;
  audio.src = audioUrl;
  audio.load();
  audio.onloadedmetadata = syncPresenterSubtitle;
  audio.ontimeupdate = syncPresenterSubtitle;
  audio.onplay = () => showPresenterSubtitle(0);
  audio.onended = () => {
    showPresenterSubtitle(narrator.subtitleChunks.length - 1);
    audio.removeAttribute("src");
    narrator.subtitleHideTimeout = window.setTimeout(
      hidePresenterSubtitles,
      1800,
    );
  };
  audio.play().catch(() => {
    audio.removeAttribute("src");
    hidePresenterSubtitles();
    narrator.enabled = false;
    dom.narratorToggle.setAttribute("aria-pressed", "false");
    dom.narratorToggle.textContent = "Narrator off";
  });
}

if (!narrator.supported) {
  narrator.enabled = false;
  dom.narratorToggle.textContent = "Narrator unavailable";
  dom.narratorToggle.setAttribute("aria-pressed", "false");
  dom.narratorToggle.disabled = true;
}

function setConnection(name, status) {
  dom.status[name].textContent = status.label;
  dom.status[name].classList.toggle("is-connected", Boolean(status.available));
}

function populateCodexModels(models) {
  dom.models.codex.replaceChildren();
  if (!models.length) {
    dom.models.codex.add(new Option("No models available", ""));
    return;
  }

  if (!models.some((model) => model.id === DEFAULT_CODEX_MODEL)) {
    models = [
      {
        id: DEFAULT_CODEX_MODEL,
        name: "GPT-5.3-Codex-Spark",
        default: false,
      },
      ...models,
    ];
  }

  for (const model of models) {
    const suffix = model.id === DEFAULT_CODEX_MODEL ? " · default" : "";
    dom.models.codex.add(new Option(`${model.name}${suffix}`, model.id));
  }
  dom.models.codex.value = DEFAULT_CODEX_MODEL;
}

function selectCheckpointModel(name, model) {
  const select = dom.models[name];
  if (![...select.options].some((option) => option.value === model)) {
    select.add(new Option(model, model));
  }
  select.value = model;
}

function configureCheckpoint(checkpoint) {
  if (!checkpoint?.active) return;
  state.checkpoint = checkpoint;
  selectCheckpointModel("claude", checkpoint.claude_model);
  selectCheckpointModel("codex", checkpoint.codex_model);
  for (const name of ["claude", "codex"]) {
    dom.models[name].disabled = true;
  }

  const completedCount = checkpoint.completed_rounds.length;
  const roundWord = completedCount === 1 ? "round" : "rounds";
  if (checkpoint.episode_completed) {
    dom.checkpointNote.textContent =
      `Saved episode restored · ${completedCount} ${roundWord} complete · ` +
      "no model will be called again.";
    dom.startLabel.textContent = "View saved result";
    dom.startRound.textContent = "Episode complete";
  } else {
    dom.checkpointNote.textContent =
      `Checkpoint restored · ${completedCount} ${roundWord} complete · ` +
      `continuing with question ${checkpoint.next_rank}.`;
    dom.startLabel.textContent = "Resume the episode";
    dom.startRound.textContent =
      `Continue round ${formatRound(checkpoint.next_rank)}`;
  }
  dom.checkpointNote.hidden = false;
}

async function bootstrap() {
  dom.setupError.textContent = "";
  try {
    const [statusResponse, questionsResponse, checkpointResponse] = await Promise.all([
      fetch("/api/status"),
      fetch("/api/game/questions"),
      fetch("/api/game/checkpoint"),
    ]);
    if (!statusResponse.ok || !questionsResponse.ok || !checkpointResponse.ok) {
      throw new Error("Could not prepare the studio.");
    }

    state.statuses = await statusResponse.json();
    const questionPayload = await questionsResponse.json();
    const checkpoint = await checkpointResponse.json();
    state.questions = questionPayload.questions;
    setConnection("claude", state.statuses.claude);
    setConnection("codex", state.statuses.codex);
    populateCodexModels(state.statuses.codex.models || []);

    const ready = state.statuses.claude.available && state.statuses.codex.available;
    dom.start.disabled = !ready;
    dom.roundAction.disabled = !ready;
    if (!ready) {
      dom.setupError.textContent =
        "Both local subscription sessions must be connected before the match can start.";
    }

    const previewMode =
      new URLSearchParams(window.location.search).get("preview") === "prizes";
    if (checkpoint.active && !previewMode) {
      configureCheckpoint(checkpoint);
    }

    if (previewMode) {
      state.started = true;
      state.round = 3;
      state.scores = { claude: 2, codex: 1 };
      state.winnings = { claude: 3_000, codex: 1_000 };
      state.prizeWins = { claude: [500, 2_500], codex: [1_000] };
      contestantDom.claude.score.textContent = "2";
      contestantDom.codex.score.textContent = "1";
      dom.modelLabels.claude.textContent = "Haiku · default · low effort";
      dom.modelLabels.codex.textContent =
        "GPT-5.3-Codex-Spark · default · low effort";
      dom.setup.hidden = true;
      renderPrizeState();
      renderRound();
    }
  } catch (error) {
    dom.setupError.textContent = error.message || "Could not prepare the studio.";
    setConnection("claude", { label: "Unavailable", available: false });
    setConnection("codex", { label: "Unavailable", available: false });
  }
}

function selectedModelLabel(select) {
  return select.options[select.selectedIndex]?.textContent || "Default model";
}

function updateProgress() {
  [...dom.progress.children].forEach((step, index) => {
    step.classList.toggle("is-current", index === state.round);
    step.classList.toggle("is-complete", index < state.round);
  });
}

function resetContestant(name) {
  const elements = contestantDom[name];
  elements.panel.classList.remove("is-thinking", "is-winner");
  elements.card.className = "answer-card";
  elements.state.textContent = "Standing by";
  elements.answer.textContent = "—";
  elements.verdict.textContent = "No verdict";
  elements.latency.textContent = "—";
  elements.latency.classList.remove("is-live");
}

function renderRound() {
  const question = state.questions[state.round];
  if (!question) return;

  state.settled = false;
  state.racing = false;
  stopRaceTimers();
  dom.roundNumber.textContent = formatRound(state.round + 1);
  dom.questionValue.textContent = formatCurrency(QUESTION_PRIZES[state.round]);
  dom.source.textContent = question.benchmark;
  dom.subject.textContent = question.subject;
  dom.question.textContent = truncateForStage(question.question);
  dom.question.title = question.question;
  dom.questionScroll.scrollTop = 0;
  dom.choices.forEach((choice, index) => {
    const option = question.options?.[index];
    const label = option?.label || String.fromCharCode(65 + index);
    const text = option?.text || "Option unavailable";
    choice.className = "choice";
    choice.dataset.label = label;
    choice.dataset.baseLabel = `${label}: ${text}`;
    choice.querySelector("[data-choice-label]").textContent = label;
    choice.querySelector("[data-choice-text]").textContent = text;
    choice.querySelector("[data-choice-tooltip]").textContent = text;
    choice.title = text;
    choice.setAttribute("aria-label", choice.dataset.baseLabel);
  });
  dom.expandQuestion.disabled = false;
  dom.groundTruth.textContent = "Ground truth is revealed after both answers land.";
  dom.groundTruth.classList.remove("is-revealed");
  dom.hostLine.textContent = `Round ${formatRound(state.round + 1)}. Both contenders, prepare your answer.`;
  dom.actionLabel.textContent = "Lock in both answers";
  dom.roundAction.disabled = false;
  resetContestant("claude");
  resetContestant("codex");
  updateProgress();
  studio.setMode("idle");
  state.narrationPromise = state.episodeId ? narrateCurrentQuestion() : null;
}

async function startMatch() {
  if (!state.questions.length) return;
  stopNarration();
  dom.start.disabled = true;
  dom.setupError.textContent = "";

  if (state.checkpoint?.active) {
    resumeMatchFromCheckpoint(state.checkpoint);
    return;
  }

  try {
    const response = await fetch("/api/narration/episode", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        claude_model: dom.models.claude.value || "default",
        codex_model: dom.models.codex.value || "default",
      }),
    });
    const episode = await response.json();
    if (!response.ok) {
      throw new Error(episode.error || "Could not start the narrated episode.");
    }

    if (episode.checkpoint?.active) {
      resumeMatchFromCheckpoint(episode.checkpoint);
      return;
    }

    state.episodeId = episode.episode_id;
    state.episodeDayTime = episode.episode_day_time;
    state.checkpoint = null;
    state.openingNarrations = {};
    state.started = true;
    state.round = 0;
    state.scores = { claude: 0, codex: 0 };
    state.winnings = { claude: 0, codex: 0 };
    state.prizeWins = { claude: [], codex: [] };
    renderPrizeState();
    for (const name of ["claude", "codex"]) {
      contestantDom[name].score.textContent = "0";
      dom.models[name].disabled = true;
      dom.modelLabels[name].textContent =
        `${selectedModelLabel(dom.models[name])} · low effort`;
    }
    dom.setup.hidden = true;
    renderRound();
  } catch (error) {
    dom.setupError.textContent =
      error.message || "Could not start the narrated episode.";
    dom.start.disabled = false;
  }
}

function resumeMatchFromCheckpoint(checkpoint) {
  state.episodeId = checkpoint.episode_id;
  state.episodeDayTime = checkpoint.episode_day_time;
  state.openingNarrations = {};
  state.started = true;
  state.round = checkpoint.episode_completed
    ? state.questions.length - 1
    : checkpoint.next_rank - 1;
  state.scores = { ...checkpoint.scores };
  state.winnings = { ...checkpoint.winnings };
  state.prizeWins = {
    claude: [...checkpoint.prize_wins.claude],
    codex: [...checkpoint.prize_wins.codex],
  };
  state.checkpoint = null;
  renderPrizeState();
  for (const name of ["claude", "codex"]) {
    contestantDom[name].score.textContent = state.scores[name];
    dom.models[name].disabled = true;
    dom.modelLabels[name].textContent =
      `${selectedModelLabel(dom.models[name])} · low effort`;
  }
  dom.setup.hidden = true;
  if (checkpoint.episode_completed) {
    state.racing = false;
    state.settled = true;
    showFinal();
    return;
  }

  renderRound();
}

async function narrateCurrentQuestion() {
  const question = state.questions[state.round];
  if (!question || !state.episodeId) return;
  const rank = question.rank;
  try {
    const response = await fetch("/api/narration/question", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        episode_id: state.episodeId,
        rank,
      }),
    });
    const payload = await response.json();
    if (!response.ok) {
      throw new Error(payload.error || "The narrator could not prepare this question.");
    }
    state.openingNarrations[rank] = payload;
    if (
      state.questions[state.round]?.rank === rank &&
      !state.racing &&
      !state.settled
    ) {
      playNarration(payload.audio_url, payload.narration);
    }
  } catch (error) {
    dom.hostLine.textContent =
      error.message || "The narrator could not prepare this question.";
  }
}

function setThinking() {
  state.racing = true;
  dom.roundAction.disabled = true;
  dom.actionLabel.textContent = "Inference live";
  dom.hostLine.textContent = "The clock is running. Accuracy first. Speed breaks the tie.";
  dom.groundTruth.textContent = "Fresh sessions are thinking independently…";
  for (const name of ["claude", "codex"]) {
    const elements = contestantDom[name];
    elements.panel.classList.add("is-thinking");
    elements.card.classList.add("is-thinking");
    elements.state.textContent = "Thinking";
    elements.answer.textContent = "Solving this round from scratch";
    elements.verdict.textContent = "Pending";
    elements.latency.textContent = "0.00s";
    elements.latency.classList.add("is-live");
  }
  studio.setMode("thinking");
}

function updateRaceTimers() {
  const now = performance.now();
  for (const name of ["claude", "codex"]) {
    if (state.timerFinished[name]) continue;
    const elapsedSeconds = (now - state.timerStartedAt[name]) / 1000;
    contestantDom[name].latency.textContent = `${elapsedSeconds.toFixed(2)}s`;
  }
}

function startRaceTimers() {
  stopRaceTimers();
  const startedAt = performance.now();
  state.timerStartedAt = { claude: startedAt, codex: startedAt };
  state.timerFinished = { claude: false, codex: false };
  updateRaceTimers();
  state.timerInterval = window.setInterval(updateRaceTimers, 50);
}

function freezeRaceTimer(name, latencyMs) {
  state.timerFinished[name] = true;
  contestantDom[name].latency.textContent = `${(latencyMs / 1000).toFixed(2)}s`;
  contestantDom[name].latency.classList.remove("is-live");
  if (state.timerFinished.claude && state.timerFinished.codex) {
    window.clearInterval(state.timerInterval);
    state.timerInterval = null;
  }
}

function stopRaceTimers() {
  if (state.timerInterval !== null) {
    window.clearInterval(state.timerInterval);
    state.timerInterval = null;
  }
  for (const name of ["claude", "codex"]) {
    contestantDom[name].latency.classList.remove("is-live");
  }
  state.timerFinished = { claude: true, codex: true };
}

function renderContestantResult(name, result, winner) {
  const elements = contestantDom[name];
  elements.panel.classList.remove("is-thinking");
  elements.card.classList.remove("is-thinking");
  elements.answer.textContent = result.error ? result.error : result.answer || "No answer";
  elements.latency.textContent = `${(result.latency_ms / 1000).toFixed(2)}s`;

  if (result.error) {
    elements.card.classList.add("is-error");
    elements.state.textContent = "Error";
    elements.verdict.textContent = "No answer";
  } else if (result.correct) {
    elements.card.classList.add("is-correct");
    elements.state.textContent = "Answer locked";
    elements.verdict.textContent = "Correct";
  } else {
    elements.card.classList.add("is-wrong");
    elements.state.textContent = "Answer locked";
    elements.verdict.textContent = "Incorrect";
  }

  if (winner === name) {
    elements.card.classList.add("is-winner");
    elements.panel.classList.add("is-winner");
  }

}

async function readRoundStream(response, onEvent) {
  if (!response.body) {
    throw new Error("This browser cannot read the live race stream.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";

    for (const line of lines) {
      if (line.trim()) onEvent(JSON.parse(line));
    }
    if (done) break;
  }

  if (buffer.trim()) onEvent(JSON.parse(buffer));
}

function renderChoiceSelections(results) {
  const selections = new Map();
  for (const name of ["claude", "codex"]) {
    const label = results[name]?.selected_label;
    if (!label) continue;
    if (!selections.has(label)) selections.set(label, []);
    selections.get(label).push(name);
  }

  for (const choice of dom.choices) {
    const pickedBy = selections.get(choice.dataset.label) || [];
    const both = pickedBy.includes("claude") && pickedBy.includes("codex");
    choice.classList.toggle("is-picked-both", both);
    choice.classList.toggle(
      "is-picked-claude",
      !both && pickedBy.includes("claude"),
    );
    choice.classList.toggle(
      "is-picked-codex",
      !both && pickedBy.includes("codex"),
    );

    const selectedText = both
      ? " Selected by Claude Code and Codex."
      : pickedBy[0] === "claude"
        ? " Selected by Claude Code."
        : pickedBy[0] === "codex"
          ? " Selected by Codex."
          : "";
    choice.setAttribute(
      "aria-label",
      `${choice.dataset.baseLabel || ""}.${selectedText}`.replace("..", "."),
    );
  }
}

function hostVerdict(result) {
  if (!result.winner) {
    const hadError = Object.values(result.results).some((entry) => entry.error);
    return hadError
      ? "A technical foul. No point is awarded this round."
      : "Neither answer matches the ground truth. No point awarded.";
  }

  const winner = result.results[result.winner];
  const otherName = result.winner === "claude" ? "codex" : "claude";
  const other = result.results[otherName];
  if (other.correct) {
    const delta = Math.abs(winner.latency_ms - other.latency_ms) / 1000;
    return `${winner.name} wins the speed race by ${delta.toFixed(2)} seconds.`;
  }
  return `${winner.name} is the only correct contender and takes the point.`;
}

async function playCurrentRound() {
  if (state.racing || state.settled) return;
  state.racing = true;
  dom.roundAction.disabled = true;
  dom.actionLabel.textContent = "Presenter ready";
  if (state.narrationPromise) await state.narrationPromise;
  stopNarration();
  setThinking();
  startRaceTimers();

  try {
    const response = await fetch("/api/game/round/stream", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/x-ndjson",
      },
      body: JSON.stringify({
        rank: state.questions[state.round].rank,
        claude_model: dom.models.claude.value,
        codex_model: dom.models.codex.value,
        episode_id: state.episodeId,
        claude_score: state.scores.claude,
        codex_score: state.scores.codex,
      }),
    });
    if (!response.ok) {
      const errorPayload = await response.json();
      if (
        response.status === 409 &&
        errorPayload.code === "round_already_complete" &&
        errorPayload.checkpoint?.active
      ) {
        state.racing = false;
        stopRaceTimers();
        for (const name of ["claude", "codex"]) {
          contestantDom[name].panel.classList.remove("is-thinking");
          contestantDom[name].card.classList.remove("is-thinking");
        }
        resumeMatchFromCheckpoint(errorPayload.checkpoint);
        dom.live.textContent = errorPayload.checkpoint.episode_completed
          ? "That round was already saved. Showing the final result."
          : `That round was already saved. Continuing with question ${errorPayload.checkpoint.next_rank}.`;
        return;
      }
      throw new Error(errorPayload.error || "The round could not be completed.");
    }

    const partialResults = {};
    let result = null;
    await readRoundStream(response, (event) => {
      if (event.type === "contestant") {
        partialResults[event.name] = event.result;
        freezeRaceTimer(event.name, event.result.latency_ms);
        renderContestantResult(event.name, event.result, null);
        renderChoiceSelections(partialResults);

        const otherName = event.name === "claude" ? "Codex" : "Claude Code";
        dom.hostLine.textContent =
          `${event.result.name} locks an answer. ${otherName} is still on the clock.`;
        dom.live.textContent = dom.hostLine.textContent;
      } else if (event.type === "final") {
        result = event;
      }
    });

    if (!result) throw new Error("The race ended without a final result.");

    state.racing = false;
    stopRaceTimers();
    renderContestantResult("claude", result.results.claude, result.winner);
    renderContestantResult("codex", result.results.codex, result.winner);
    renderChoiceSelections(result.results);
    if (!result.round_complete) {
      state.settled = false;
      dom.hostLine.textContent =
        "Round incomplete. Nothing was saved; retrying calls both contestants again.";
      dom.live.textContent = dom.hostLine.textContent;
      dom.actionLabel.textContent = "Retry round";
      dom.roundAction.disabled = false;
      studio.setMode("idle");
      return;
    }

    state.settled = true;
    if (result.winner) {
      state.scores[result.winner] += 1;
      contestantDom[result.winner].score.textContent = state.scores[result.winner];
      const prize = QUESTION_PRIZES[state.round];
      state.winnings[result.winner] += prize;
      state.prizeWins[result.winner].push(prize);
      renderPrizeState(result.winner);
    }

    dom.groundTruth.textContent = `Ground truth · ${result.ground_truth}`;
    dom.groundTruth.classList.add("is-revealed");
    dom.hostLine.textContent = hostVerdict(result);
    dom.actionLabel.textContent =
      state.round === state.questions.length - 1 ? "See final result" : "Next question";
    dom.roundAction.disabled = false;
    dom.live.textContent = dom.hostLine.textContent;
    studio.setMode(result.winner || "no-winner");
    playNarration(result.narration_audio_url, result.narration);
  } catch (error) {
    state.racing = false;
    stopRaceTimers();
    dom.hostLine.textContent = error.message || "The round could not be completed.";
    dom.actionLabel.textContent = "Retry round";
    dom.roundAction.disabled = false;
    for (const name of ["claude", "codex"]) {
      contestantDom[name].panel.classList.remove("is-thinking");
      contestantDom[name].card.classList.remove("is-thinking");
    }
    studio.setMode("idle");
  }
}

function showFinal() {
  const { claude, codex } = state.scores;
  if (claude === codex) {
    dom.finalTitle.textContent = "The studio ends in a draw.";
  } else {
    dom.finalTitle.textContent =
      `${claude > codex ? "Claude Code" : "Codex"} takes the crown.`;
  }
  dom.finalScore.textContent =
    `Claude ${claude} · ${formatCurrency(state.winnings.claude)} won · ` +
    `Codex ${codex} · ${formatCurrency(state.winnings.codex)} won`;
  dom.final.hidden = false;
  studio.setMode(claude === codex ? "no-winner" : claude > codex ? "claude" : "codex");
}

function advanceRound() {
  if (!state.settled) {
    playCurrentRound();
    return;
  }
  if (state.round === state.questions.length - 1) {
    showFinal();
    return;
  }
  state.round += 1;
  renderRound();
}

function openQuestion() {
  const question = state.questions[state.round];
  if (!question) return;
  dom.modalRound.textContent = formatRound(state.round + 1);
  dom.fullQuestion.textContent = question.question;
  dom.questionModal.hidden = false;
  dom.closeQuestion.focus();
}

function closeQuestion() {
  dom.questionModal.hidden = true;
  dom.expandQuestion.focus();
}

dom.start.addEventListener("click", startMatch);
dom.roundAction.addEventListener("click", advanceRound);
dom.expandQuestion.addEventListener("click", openQuestion);
dom.closeQuestion.addEventListener("click", closeQuestion);
dom.questionModal.addEventListener("click", (event) => {
  if (event.target === dom.questionModal) closeQuestion();
});
dom.restart.addEventListener("click", () => {
  stopNarration();
  dom.final.hidden = true;
  dom.setup.hidden = false;
  state.started = false;
  state.checkpoint = null;
  state.episodeId = null;
  state.episodeDayTime = null;
  state.narrationPromise = null;
  dom.start.disabled = !(
    state.statuses?.claude?.available && state.statuses?.codex?.available
  );
  dom.startLabel.textContent = "Enter the studio";
  dom.startRound.textContent = "Start round 01";
  dom.checkpointNote.hidden = true;
  for (const name of ["claude", "codex"]) dom.models[name].disabled = false;
});
dom.narratorToggle.addEventListener("click", () => {
  narrator.enabled = !narrator.enabled;
  dom.narratorToggle.setAttribute("aria-pressed", String(narrator.enabled));
  dom.narratorToggle.textContent = narrator.enabled ? "Narrator on" : "Narrator off";
  if (!narrator.enabled) {
    stopNarration();
  } else if (!state.racing && !state.settled) {
    playNarration(
      state.openingNarrations[state.questions[state.round]?.rank]?.audio_url,
      state.openingNarrations[state.questions[state.round]?.rank]?.narration,
    );
  }
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !dom.questionModal.hidden) closeQuestion();
});

function createStudio() {
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({
      canvas: dom.studio,
      antialias: true,
      powerPreference: "high-performance",
    });
  } catch {
    dom.fallback.hidden = false;
    return { setMode() {} };
  }

  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.8));
  renderer.setSize(window.innerWidth, window.innerHeight);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap;
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.42;

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x0c1018);
  scene.fog = new THREE.FogExp2(0x0c1018, 0.016);

  const camera = new THREE.PerspectiveCamera(
    42,
    window.innerWidth / window.innerHeight,
    0.1,
    100,
  );
  const desktopCamera = new THREE.Vector3(7.2, 6.15, 17.35);
  const portraitCamera = new THREE.Vector3(0.4, 6.2, 19.4);
  const desktopLookAt = new THREE.Vector3(-0.3, 1.45, -0.2);
  const portraitLookAt = new THREE.Vector3(0, 1.8, -0.2);
  const activeCameraBase = desktopCamera.clone();
  const activeLookAt = desktopLookAt.clone();
  camera.position.copy(activeCameraBase);
  camera.lookAt(activeLookAt);

  const world = new THREE.Group();
  world.position.y = 0.2;
  scene.add(world);

  const floorMaterial = new THREE.MeshPhysicalMaterial({
    color: 0x06142b,
    metalness: 0.92,
    roughness: 0.09,
    clearcoat: 1,
    clearcoatRoughness: 0.06,
  });
  const floor = new THREE.Mesh(new THREE.CylinderGeometry(9.4, 10, 0.32, 96), floorMaterial);
  floor.receiveShadow = true;
  world.add(floor);

  const stageRingMaterial = new THREE.MeshStandardMaterial({
    color: 0xd7b767,
    emissive: 0xb88b31,
    emissiveIntensity: 1.15,
    metalness: 0.6,
    roughness: 0.25,
  });
  for (const radius of [5.8, 8.1]) {
    const ring = new THREE.Mesh(
      new THREE.TorusGeometry(radius, 0.035, 10, 128),
      stageRingMaterial,
    );
    ring.rotation.x = Math.PI / 2;
    ring.position.y = 0.19;
    world.add(ring);
  }

  const blueFloorLight = new THREE.MeshStandardMaterial({
    color: 0x2875e8,
    emissive: 0x115fd4,
    emissiveIntensity: 0.5,
    metalness: 0.45,
    roughness: 0.18,
  });
  for (const radius of [1.8, 3.25, 6.75, 8.85]) {
    const detailRing = new THREE.Mesh(
      new THREE.TorusGeometry(radius, radius < 4 ? 0.026 : 0.018, 8, 144),
      radius === 3.25 || radius === 8.85 ? stageRingMaterial : blueFloorLight,
    );
    detailRing.rotation.x = Math.PI / 2;
    detailRing.position.y = 0.205;
    world.add(detailRing);
  }

  for (let index = 0; index < 28; index += 1) {
    const angle = (index / 28) * Math.PI * 2;
    const spoke = new THREE.Mesh(
      new THREE.BoxGeometry(8.7, 0.016, index % 3 === 0 ? 0.038 : 0.018),
      index % 4 === 0 ? stageRingMaterial : blueFloorLight,
    );
    spoke.position.set(Math.cos(angle) * 4.35, 0.195, Math.sin(angle) * 4.35);
    spoke.rotation.y = -angle;
    world.add(spoke);
  }

  const backRing = new THREE.Mesh(
    new THREE.TorusGeometry(4.7, 0.045, 12, 160),
    stageRingMaterial,
  );
  backRing.position.set(3.85, 4.25, -3.72);
  world.add(backRing);

  const logoTexture = new THREE.TextureLoader().load(
    "/static/assets/millionaire-logo-clean-cutout.png",
  );
  logoTexture.colorSpace = THREE.SRGBColorSpace;
  logoTexture.wrapS = THREE.ClampToEdgeWrapping;
  logoTexture.wrapT = THREE.ClampToEdgeWrapping;
  logoTexture.repeat.set(1, 1);
  logoTexture.offset.set(0, 0);
  logoTexture.anisotropy = renderer.capabilities.getMaxAnisotropy();

  const backdropLogo = new THREE.Mesh(
    new THREE.CircleGeometry(2.85, 96),
    new THREE.MeshBasicMaterial({
      map: logoTexture,
      color: 0xd7b767,
      opacity: 0.96,
      transparent: true,
      toneMapped: false,
    }),
  );
  backdropLogo.position.set(3.85, 4.12, -4.14);
  backdropLogo.renderOrder = -1;
  world.add(backdropLogo);

  const panelMaterial = new THREE.MeshPhysicalMaterial({
    color: 0x142037,
    metalness: 0.48,
    roughness: 0.34,
    clearcoat: 0.6,
  });
  for (let index = -4; index <= 4; index += 1) {
    const panel = new THREE.Mesh(new THREE.BoxGeometry(1.35, 7.8, 0.16), panelMaterial);
    panel.position.set(index * 1.65, 4.1, -4.45 - Math.abs(index) * 0.12);
    panel.rotation.y = -index * 0.035;
    world.add(panel);

    const bar = new THREE.Mesh(
      new THREE.BoxGeometry(0.025, 6.8, 0.025),
      new THREE.MeshBasicMaterial({ color: index % 2 ? 0x23579b : 0x9b7a37 }),
    );
    bar.position.set(index * 1.65 + 0.67, 4.1, -4.32 - Math.abs(index) * 0.12);
    world.add(bar);
  }

  const table = new THREE.Group();
  const tabletop = new THREE.Mesh(
    new THREE.CylinderGeometry(2.55, 2.55, 0.22, 64, 1, false, 0, Math.PI),
    new THREE.MeshPhysicalMaterial({
      color: 0x111a28,
      metalness: 0.85,
      roughness: 0.16,
      clearcoat: 1,
    }),
  );
  tabletop.rotation.y = Math.PI / 2;
  tabletop.scale.z = 0.68;
  tabletop.position.y = 2;
  tabletop.castShadow = true;
  table.add(tabletop);
  const tableBase = new THREE.Mesh(
    new THREE.CylinderGeometry(0.85, 1.25, 1.9, 48),
    panelMaterial,
  );
  tableBase.position.y = 1.02;
  tableBase.castShadow = true;
  table.add(tableBase);
  const tableLight = new THREE.Mesh(
    new THREE.TorusGeometry(2.05, 0.045, 10, 96),
    blueFloorLight,
  );
  tableLight.rotation.x = Math.PI / 2;
  tableLight.position.y = 0.27;
  table.add(tableLight);

  function addDeskRail(points, radius, material) {
    const curve = new THREE.CatmullRomCurve3(
      points.map(([x, y, z]) => new THREE.Vector3(x, y, z)),
    );
    const rail = new THREE.Mesh(
      new THREE.TubeGeometry(curve, 48, radius, 10, false),
      material,
    );
    rail.castShadow = true;
    table.add(rail);
  }

  const deskCore = new THREE.MeshPhysicalMaterial({
    color: 0x050a13,
    metalness: 0.88,
    roughness: 0.15,
    clearcoat: 1,
  });
  for (const side of [-1, 1]) {
    addDeskRail(
      [
        [side * 1.72, 0.28, 0.4],
        [side * 1.48, 0.86, 0.28],
        [side * 1.08, 1.55, 0.12],
        [side * 0.92, 2.08, 0],
      ],
      0.18,
      deskCore,
    );
    addDeskRail(
      [
        [side * 1.74, 0.3, 0.57],
        [side * 1.5, 0.88, 0.45],
        [side * 1.1, 1.58, 0.29],
        [side * 0.94, 2.1, 0.17],
      ],
      0.035,
      blueFloorLight,
    );
  }

  for (const side of [-1, 1]) {
    const monitor = new THREE.Mesh(
      new THREE.BoxGeometry(1.28, 0.66, 0.1),
      deskCore,
    );
    monitor.position.set(side * 0.82, 2.35, 0.02);
    monitor.rotation.y = side * -0.18;
    monitor.rotation.z = side * -0.035;
    table.add(monitor);

    const monitorEdge = new THREE.Mesh(
      new THREE.BoxGeometry(1.24, 0.025, 0.025),
      blueFloorLight,
    );
    monitorEdge.position.set(side * 0.82, 2.66, 0.09);
    monitorEdge.rotation.y = side * -0.18;
    monitorEdge.rotation.z = side * -0.035;
    table.add(monitorEdge);
  }
  table.position.set(2.15, 0, -0.38);
  table.rotation.y = -0.28;
  table.scale.set(1.12, 1, 1.08);
  world.add(table);

  function skinMaterial() {
    return new THREE.MeshPhysicalMaterial({
      color: 0xa9684b,
      roughness: 0.58,
      clearcoat: 0.14,
    });
  }

  function createHost() {
    const host = new THREE.Group();
    const suit = new THREE.MeshPhysicalMaterial({
      color: 0x111722,
      metalness: 0.08,
      roughness: 0.54,
      clearcoat: 0.18,
    });
    const shirt = new THREE.MeshStandardMaterial({ color: 0xe7e9e4, roughness: 0.7 });

    const chairMaterial = new THREE.MeshPhysicalMaterial({
      color: 0x060b14,
      metalness: 0.58,
      roughness: 0.22,
      clearcoat: 0.9,
    });
    const chairBack = new THREE.Mesh(
      new THREE.CapsuleGeometry(0.62, 1.05, 10, 28),
      chairMaterial,
    );
    chairBack.position.set(0, 2.15, -0.46);
    chairBack.scale.set(1.42, 1, 0.32);
    host.add(chairBack);
    const chairSeat = new THREE.Mesh(
      new THREE.CylinderGeometry(0.72, 0.64, 0.18, 36),
      chairMaterial,
    );
    chairSeat.position.set(0, 1.48, -0.06);
    host.add(chairSeat);
    const chairStem = new THREE.Mesh(
      new THREE.CylinderGeometry(0.08, 0.12, 1.15, 24),
      new THREE.MeshStandardMaterial({
        color: 0x9aa8bb,
        metalness: 0.9,
        roughness: 0.18,
      }),
    );
    chairStem.position.set(0, 0.83, -0.18);
    host.add(chairStem);
    for (const side of [-1, 1]) {
      const armrest = new THREE.Mesh(
        new THREE.CapsuleGeometry(0.075, 0.62, 8, 18),
        chairMaterial,
      );
      armrest.position.set(side * 0.7, 1.86, -0.02);
      armrest.rotation.z = Math.PI / 2;
      host.add(armrest);
    }
    const chairFoot = new THREE.Mesh(
      new THREE.TorusGeometry(0.58, 0.045, 8, 48),
      chairStem.material,
    );
    chairFoot.rotation.x = Math.PI / 2;
    chairFoot.position.set(0, 0.25, -0.18);
    host.add(chairFoot);
    const body = new THREE.Mesh(new THREE.CylinderGeometry(0.52, 0.75, 1.5, 36), suit);
    body.position.y = 2.5;
    body.castShadow = true;
    host.add(body);

    const shirtFront = new THREE.Mesh(new THREE.ConeGeometry(0.26, 0.7, 3), shirt);
    shirtFront.position.set(0, 2.83, 0.49);
    shirtFront.rotation.z = Math.PI;
    host.add(shirtFront);

    const tie = new THREE.Mesh(
      new THREE.ConeGeometry(0.09, 0.6, 4),
      new THREE.MeshStandardMaterial({ color: 0xc39d4e, metalness: 0.3 }),
    );
    tie.position.set(0, 2.56, 0.57);
    tie.rotation.z = Math.PI;
    host.add(tie);

    const head = new THREE.Mesh(new THREE.SphereGeometry(0.42, 40, 30), skinMaterial());
    head.scale.set(0.85, 1.08, 0.9);
    head.position.y = 3.6;
    head.castShadow = true;
    host.add(head);

    const hair = new THREE.Mesh(
      new THREE.SphereGeometry(0.43, 40, 22, 0, Math.PI * 2, 0, Math.PI * 0.48),
      new THREE.MeshStandardMaterial({ color: 0x17110e, roughness: 0.8 }),
    );
    hair.scale.set(0.86, 0.8, 0.92);
    hair.position.y = 3.74;
    host.add(hair);

    for (const x of [-0.15, 0.15]) {
      const eye = new THREE.Mesh(
        new THREE.SphereGeometry(0.026, 12, 10),
        new THREE.MeshBasicMaterial({ color: 0x160d09 }),
      );
      eye.position.set(x, 3.65, 0.36);
      host.add(eye);
    }

    const armGeometry = new THREE.CapsuleGeometry(0.13, 0.78, 8, 18);
    for (const side of [-1, 1]) {
      const arm = new THREE.Mesh(armGeometry, suit);
      arm.position.set(side * 0.62, 2.45, 0.04);
      arm.rotation.z = side * -0.3;
      arm.castShadow = true;
      host.add(arm);
    }
    host.position.set(4.25, 0, -0.88);
    host.rotation.y = -0.5;
    return host;
  }

  function addPodium(character, dark, glow) {
    const podium = new THREE.Group();
    const top = new THREE.Mesh(
      new THREE.BoxGeometry(1.95, 0.16, 1.25),
      new THREE.MeshPhysicalMaterial({
        color: 0x0a1528,
        metalness: 0.78,
        roughness: 0.18,
        clearcoat: 1,
      }),
    );
    top.position.y = 1.38;
    top.castShadow = true;
    podium.add(top);
    const base = new THREE.Mesh(new THREE.CylinderGeometry(0.48, 0.72, 1.32, 32), dark);
    base.position.y = 0.66;
    podium.add(base);
    const edge = new THREE.Mesh(new THREE.BoxGeometry(1.82, 0.025, 0.025), glow);
    edge.position.set(0, 1.34, 0.63);
    podium.add(edge);
    character.add(podium);
  }

  function createClaudeMascot(x) {
    const mascot = new THREE.Group();
    const orange = new THREE.MeshPhysicalMaterial({
      color: 0xff7d43,
      emissive: 0x3a0b00,
      emissiveIntensity: 0.32,
      metalness: 0.12,
      roughness: 0.42,
      clearcoat: 0.58,
      clearcoatRoughness: 0.28,
    });
    const dark = new THREE.MeshPhysicalMaterial({
      color: 0x090b0e,
      metalness: 0.35,
      roughness: 0.3,
      clearcoat: 0.65,
    });
    const glow = new THREE.MeshStandardMaterial({
      color: 0xff8751,
      emissive: 0xff5f24,
      emissiveIntensity: 2.3,
      metalness: 0.2,
      roughness: 0.28,
    });

    const body = new THREE.Mesh(new THREE.BoxGeometry(1.9, 1.4, 1.08), orange);
    body.position.y = 2.58;
    body.castShadow = true;
    mascot.add(body);

    for (const side of [-1, 1]) {
      const ear = new THREE.Mesh(new THREE.BoxGeometry(0.48, 0.56, 0.72), orange);
      ear.position.set(side * 1.04, 2.67, 0);
      ear.castShadow = true;
      mascot.add(ear);
    }

    for (const eyeX of [-0.46, 0.46]) {
      const eye = new THREE.Mesh(new THREE.BoxGeometry(0.22, 0.23, 0.18), dark);
      eye.position.set(eyeX, 2.82, 0.61);
      eye.castShadow = true;
      mascot.add(eye);
    }

    for (const legX of [-0.62, -0.2, 0.44, 0.78]) {
      const leg = new THREE.Mesh(new THREE.BoxGeometry(0.28, 0.72, 0.38), orange);
      leg.position.set(legX, 1.78, legX < 0.2 ? 0.22 : -0.05);
      leg.castShadow = true;
      mascot.add(leg);
    }

    addPodium(mascot, dark, glow);
    mascot.position.set(x, 0.15, 0);
    mascot.userData.glow = glow;
    return mascot;
  }

  function createCodexMascot(x) {
    const mascot = new THREE.Group();
    const figure = new THREE.Group();
    mascot.add(figure);
    // Lighting-compensated palette targeting the supplied Codex reference:
    // shell #79a1f8, body #5d7cf7, face #1f2a66, glow #bdf3fe.
    const codexPalette = {
      body: 0x345fdd,
      shell: 0x4d83e8,
      face: 0x0c1238,
      glow: 0xbdf3fe,
      glowEmissive: 0x72e5f4,
    };
    const blue = new THREE.MeshPhysicalMaterial({
      color: codexPalette.body,
      emissive: 0x0c1952,
      emissiveIntensity: 0.08,
      metalness: 0.04,
      roughness: 0.4,
      clearcoat: 0.76,
      clearcoatRoughness: 0.28,
    });
    const blueSoft = new THREE.MeshPhysicalMaterial({
      color: codexPalette.shell,
      emissive: 0x121f56,
      emissiveIntensity: 0.08,
      metalness: 0.02,
      roughness: 0.44,
      clearcoat: 0.72,
      clearcoatRoughness: 0.3,
    });
    const dark = new THREE.MeshPhysicalMaterial({
      color: codexPalette.face,
      emissive: 0x030718,
      emissiveIntensity: 0.1,
      metalness: 0.12,
      roughness: 0.2,
      clearcoat: 0.9,
      clearcoatRoughness: 0.12,
    });
    const glow = new THREE.MeshStandardMaterial({
      color: codexPalette.glow,
      emissive: codexPalette.glowEmissive,
      emissiveIntensity: 2.2,
      metalness: 0.02,
      roughness: 0.22,
    });

    function roundedPanelGeometry(width, height, depth, radius) {
      const halfWidth = width / 2;
      const halfHeight = height / 2;
      const shape = new THREE.Shape();
      shape.moveTo(-halfWidth + radius, -halfHeight);
      shape.lineTo(halfWidth - radius, -halfHeight);
      shape.quadraticCurveTo(halfWidth, -halfHeight, halfWidth, -halfHeight + radius);
      shape.lineTo(halfWidth, halfHeight - radius);
      shape.quadraticCurveTo(halfWidth, halfHeight, halfWidth - radius, halfHeight);
      shape.lineTo(-halfWidth + radius, halfHeight);
      shape.quadraticCurveTo(-halfWidth, halfHeight, -halfWidth, halfHeight - radius);
      shape.lineTo(-halfWidth, -halfHeight + radius);
      shape.quadraticCurveTo(-halfWidth, -halfHeight, -halfWidth + radius, -halfHeight);
      const geometry = new THREE.ExtrudeGeometry(shape, {
        depth,
        bevelEnabled: true,
        bevelSegments: 5,
        bevelSize: 0.045,
        bevelThickness: 0.045,
        curveSegments: 24,
        steps: 1,
      });
      geometry.center();
      return geometry;
    }

    const torso = new THREE.Mesh(
      roundedPanelGeometry(0.98, 0.78, 0.56, 0.25),
      blue,
    );
    torso.position.set(0, 2.12, 0.1);
    torso.castShadow = true;
    figure.add(torso);

    const headShell = new THREE.Mesh(
      roundedPanelGeometry(1.52, 1.18, 0.74, 0.42),
      blueSoft,
    );
    headShell.position.set(0, 3.25, 0);
    headShell.castShadow = true;
    figure.add(headShell);

    const cloudParts = [
      [-0.55, 3.67, -0.08, 0.38],
      [-0.2, 3.82, -0.1, 0.43],
      [0.22, 3.82, -0.1, 0.43],
      [0.56, 3.66, -0.08, 0.38],
      [-0.78, 3.32, -0.06, 0.4],
      [0.78, 3.32, -0.06, 0.4],
      [-0.64, 2.98, -0.06, 0.32],
      [0.64, 2.98, -0.06, 0.32],
    ];
    for (const [partX, partY, partZ, scale] of cloudParts) {
      const puff = new THREE.Mesh(
        new THREE.SphereGeometry(scale, 32, 24),
        blueSoft,
      );
      puff.position.set(partX, partY, partZ);
      puff.scale.z = 0.82;
      puff.castShadow = true;
      figure.add(puff);
    }

    const face = new THREE.Mesh(
      roundedPanelGeometry(1.22, 0.78, 0.18, 0.22),
      dark,
    );
    face.position.set(0, 3.25, 0.48);
    face.castShadow = true;
    figure.add(face);

    for (const eyeX of [-0.22, 0.22]) {
      const eyeCurve = new THREE.QuadraticBezierCurve3(
        new THREE.Vector3(eyeX - 0.105, 3.3, 0.59),
        new THREE.Vector3(eyeX, 3.18, 0.61),
        new THREE.Vector3(eyeX + 0.105, 3.3, 0.59),
      );
      const eye = new THREE.Mesh(
        new THREE.TubeGeometry(eyeCurve, 16, 0.026, 8, false),
        glow,
      );
      figure.add(eye);
    }

    for (const side of [-1, 1]) {
      const arm = new THREE.Mesh(
        new THREE.CapsuleGeometry(0.115, 0.34, 10, 20),
        blue,
      );
      arm.position.set(side * 0.64, 2.1, 0.05);
      arm.rotation.z = side * -0.23;
      arm.rotation.x = 0.08;
      arm.castShadow = true;
      figure.add(arm);

      const leg = new THREE.Mesh(
        new THREE.CapsuleGeometry(0.125, 0.22, 10, 20),
        blue,
      );
      leg.position.set(side * 0.25, 1.58, 0.14);
      leg.castShadow = true;
      figure.add(leg);

      const foot = new THREE.Mesh(
        new THREE.SphereGeometry(0.16, 20, 14),
        blue,
      );
      foot.position.set(side * 0.25, 1.4, 0.22);
      foot.scale.set(1.15, 0.55, 1.3);
      foot.castShadow = true;
      figure.add(foot);
    }

    const terminalStrokeA = new THREE.Mesh(
      new THREE.BoxGeometry(0.055, 0.23, 0.045),
      glow,
    );
    terminalStrokeA.position.set(-0.2, 2.18, 0.42);
    terminalStrokeA.rotation.z = 0.72;
    figure.add(terminalStrokeA);
    const terminalStrokeB = terminalStrokeA.clone();
    terminalStrokeB.position.y = 2.03;
    terminalStrokeB.rotation.z = -0.72;
    figure.add(terminalStrokeB);
    const terminalUnderscore = new THREE.Mesh(
      new THREE.BoxGeometry(0.24, 0.055, 0.045),
      glow,
    );
    terminalUnderscore.position.set(0.18, 2.03, 0.42);
    figure.add(terminalUnderscore);

    const chestHighlight = new THREE.Mesh(
      roundedPanelGeometry(0.7, 0.5, 0.025, 0.17),
      new THREE.MeshPhysicalMaterial({
        color: 0xa9c3ff,
        transparent: true,
        opacity: 0.12,
        roughness: 0.12,
        metalness: 0,
      }),
    );
    chestHighlight.position.set(0, 2.17, 0.405);
    figure.add(chestHighlight);

    // Keep the feet planted on the podium while giving the character the
    // compact proportions and clear cloud silhouette of the reference mascot.
    figure.scale.y = 0.87;
    figure.position.y = 0.18;

    addPodium(mascot, dark, glow);
    mascot.position.set(x, 0.15, 0);
    mascot.userData.glow = glow;
    return mascot;
  }

  const host = createHost();
  const claude = createClaudeMascot(-6.55);
  const codex = createCodexMascot(-3.35);
  claude.rotation.y = 0.28;
  codex.rotation.y = 0.2;
  // The selected design uses a high-detail photographic presenter layered
  // over the real-time set. Keep the legacy mesh available for animation
  // state compatibility, but do not render it behind the cutout.
  host.visible = false;
  world.add(host, claude, codex);

  scene.add(new THREE.HemisphereLight(0xb9cbe5, 0x172032, 2.4));
  const key = new THREE.SpotLight(0xffedcb, 136, 28, 0.42, 0.62, 1.2);
  key.position.set(1.2, 11, 7);
  key.target.position.set(0, 2, 0);
  key.castShadow = true;
  key.shadow.mapSize.set(1024, 1024);
  scene.add(key, key.target);

  const claudeSpot = new THREE.SpotLight(0xff986b, 86, 22, 0.35, 0.7, 1.5);
  claudeSpot.position.set(-7.2, 9, 5);
  claudeSpot.target.position.set(-6.55, 2, 0);
  scene.add(claudeSpot, claudeSpot.target);

  const codexSpot = new THREE.SpotLight(0x7198ee, 48, 22, 0.35, 0.7, 1.5);
  codexSpot.position.set(-2.2, 9, 5);
  codexSpot.target.position.set(-3.35, 2, 0);
  scene.add(codexSpot, codexSpot.target);

  const hostSpot = new THREE.SpotLight(0xd6e8ff, 115, 24, 0.34, 0.62, 1.25);
  hostSpot.position.set(6.8, 9.5, 7);
  hostSpot.target.position.set(4.25, 2.2, -0.7);
  hostSpot.castShadow = true;
  scene.add(hostSpot, hostSpot.target);

  const rim = new THREE.PointLight(0x345ea8, 45, 20, 1.7);
  rim.position.set(3.8, 5, -3);
  scene.add(rim);

  const starPositions = [];
  for (let index = 0; index < 180; index += 1) {
    starPositions.push(
      (Math.random() - 0.5) * 24,
      Math.random() * 10 + 0.5,
      -3 - Math.random() * 7,
    );
  }
  const starGeometry = new THREE.BufferGeometry();
  starGeometry.setAttribute(
    "position",
    new THREE.Float32BufferAttribute(starPositions, 3),
  );
  const stars = new THREE.Points(
    starGeometry,
    new THREE.PointsMaterial({
      color: 0x9ab6ea,
      size: 0.025,
      transparent: true,
      opacity: 0.62,
    }),
  );
  scene.add(stars);

  let mode = "idle";
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const animationStartedAt = performance.now();

  function setMode(nextMode) {
    mode = nextMode;
    claudeSpot.intensity = nextMode === "claude" ? 190 : 86;
    codexSpot.intensity = nextMode === "codex" ? 115 : 48;
    key.intensity = nextMode === "no-winner" ? 158 : 136;
  }

  function animate(timestamp) {
    const elapsed = (timestamp - animationStartedAt) / 1000;
    if (!reducedMotion) {
      claude.position.y = 0.15 + Math.sin(elapsed * 1.25) * 0.035;
      codex.position.y = 0.15 + Math.sin(elapsed * 1.25 + 1.4) * 0.035;
      host.rotation.y = -0.5 + Math.sin(elapsed * 0.35) * 0.025;
      backRing.rotation.z = elapsed * 0.012;
      stars.rotation.y = elapsed * 0.008;
      camera.position.x = activeCameraBase.x + Math.sin(elapsed * 0.14) * 0.08;
      camera.lookAt(activeLookAt);
      if (mode === "thinking") {
        const pulse = 2.2 + Math.sin(elapsed * 5) * 1.2;
        claude.userData.glow.emissiveIntensity = pulse;
        codex.userData.glow.emissiveIntensity = 4.4 - pulse;
      } else {
        claude.userData.glow.emissiveIntensity = mode === "claude" ? 5 : 2.3;
        codex.userData.glow.emissiveIntensity = mode === "codex" ? 5 : 2.3;
      }
    }
    renderer.render(scene, camera);
    requestAnimationFrame(animate);
  }

  function resize() {
    camera.aspect = window.innerWidth / window.innerHeight;
    const portrait = camera.aspect < 0.72;
    camera.fov = portrait ? 68 : 42;
    activeCameraBase.copy(portrait ? portraitCamera : desktopCamera);
    activeLookAt.copy(portrait ? portraitLookAt : desktopLookAt);
    camera.position.copy(activeCameraBase);
    camera.lookAt(activeLookAt);
    camera.updateProjectionMatrix();
    renderer.setSize(window.innerWidth, window.innerHeight);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.8));
  }

  window.addEventListener("resize", resize);
  resize();
  requestAnimationFrame(animate);
  return { setMode };
}

const studio = createStudio();
bootstrap();
