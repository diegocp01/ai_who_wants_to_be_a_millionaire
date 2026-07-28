# Model Millionaire

A subscription-powered Flask + Three.js game show where Claude Code and Codex
race through ten verified frontier questions.

![Model Millionaire studio](docs/model-millionaire-studio.png)

Both integrations use subscription login:

- Claude runs through the installed `claude` CLI in print mode.
- Codex runs through the official `openai-codex` Python SDK.
- API-key environment variables are removed by the app before either provider
  starts, preventing accidental API-key billing.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Log in to each local tool with its subscription account:

```bash
claude login
codex login
```

Check the sessions:

```bash
claude auth status
codex login status
```

Then start the app:

```bash
.venv/bin/flask --app app run --debug
```

Open <http://127.0.0.1:5000>.

## How the match works

- Both contestants start simultaneously.
- Claude runs with tools disabled and `--no-session-persistence`.
- Codex creates a new ephemeral SDK thread with read-only sandbox access and
  permission escalation denied.
- New games default to Claude Haiku and GPT-5.3-Codex-Spark; both selectors
  remain available on the setup screen. Every contestant inference explicitly
  uses the model's lowest supported reasoning effort (`low`).
- Every benchmark question is presented with four deterministic A–D options.
  Contestants may return the correct letter or exact option text; both are
  checked against the verified ground truth in
  `ai_frontier_hard_questions.json`.
- If both models are correct, the lower end-to-end latency wins the point.
- No prompt, answer, or thread is carried into the next round.
- The selected model is shown above each contestant.
- The presenter uses macOS's built-in offline `say` voice and locally served WAV
  files. No external speech or summarization API is used. Long prompts are
  shortened locally before narration. The exact saved narration is also shown
  beneath the presenter as short subtitles synchronized to audio playback.
- Every completed round is appended to `history.json` with the question,
  expected and contestant answers, independent response times in seconds, and
  the UTC prompt-send timestamp for each model.
- Each ten-question game creates one timestamped episode in `narration.json`.
  Every question stores the exact opening narration and closing verdict; the
  tenth verdict also announces the final episode score.
- `narration.json` doubles as a durable game checkpoint. A round is committed
  atomically only after both contestants return valid answers. If the server is
  restarted while either contestant is still running or fails, neither answer
  from that round is kept and both contestants rerun it. Earlier completed
  rounds remain saved, and a completed game restores its final scoreboard.

The Three.js dependency is pinned and vendored in `static/vendor`, so the studio
does not depend on a CDN at runtime.
