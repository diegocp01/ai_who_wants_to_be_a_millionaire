from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import (
    Flask,
    Response,
    jsonify,
    render_template,
    request,
    send_from_directory,
    stream_with_context,
)
from openai_codex import ApprovalMode, Codex, CodexConfig, Sandbox


BASE_DIR = Path(__file__).resolve().parent
QUESTION_FILE = BASE_DIR / "ai_frontier_hard_questions.json"
HISTORY_FILE = BASE_DIR / "history.json"
NARRATION_FILE = BASE_DIR / "narration.json"
NARRATION_AUDIO_DIR = BASE_DIR / "static" / "narration"
MAX_PROMPT_LENGTH = 20_000
CLAUDE_TIMEOUT_SECONDS = 600
MAX_TRACE_LENGTH = 700
DEFAULT_CLAUDE_MODEL = "haiku"
DEFAULT_CODEX_MODEL = "gpt-5.3-codex-spark"
DEFAULT_NARRATOR_VOICE = "Daniel"
LOWEST_REASONING_EFFORT = "low"
CONTESTANT_NAMES = {"claude": "Claude Code", "codex": "Codex"}
QUESTION_PRIZES = [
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
]
HISTORY_LOCK = threading.Lock()
NARRATION_LOCK = threading.Lock()

# This app is intentionally subscription-only. Removing API credentials from
# its process prevents either provider from silently charging an API account.
for credential_name in (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "OPENAI_API_KEY",
    "CODEX_API_KEY",
):
    os.environ.pop(credential_name, None)

app = Flask(__name__)
app.config["JSON_SORT_KEYS"] = False


class ProviderError(RuntimeError):
    pass


class RoundAlreadyCompleteError(ProviderError):
    def __init__(self, episode_id: str, rank: int):
        super().__init__(
            f"Round {rank} is already complete for this episode. "
            "Restoring the saved game state."
        )
        self.episode_id = episode_id


@dataclass(slots=True)
class ProviderResponse:
    answer: str
    trace: str | None = None


def _load_questions() -> list[dict[str, Any]]:
    try:
        payload = json.loads(QUESTION_FILE.read_text(encoding="utf-8"))
        questions = payload["questions"]
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise RuntimeError(f"Could not load {QUESTION_FILE.name}.") from exc

    if not isinstance(questions, list) or len(questions) != 10:
        raise RuntimeError("The game requires exactly 10 questions.")
    return questions


QUESTIONS = _load_questions()
QUESTIONS_BY_RANK = {int(question["rank"]): question for question in QUESTIONS}

# The source benchmark is free-response. These deterministic distractors turn it
# into a four-choice studio game without changing the verified ground truth.
ANSWER_OPTIONS_BY_RANK: dict[int, list[str]] = {
    1: [
        "11636861;5571337",
        "get pwned!!!!1;5571337",
        "get pwned!!!!;5571337",
        "11636861;5561337",
    ],
    2: [
        "$R/2$, $1/4$",
        "$R/3$, $1/3$",
        "$R/3$, $1/4$",
        "$2R/3$, $1/2$",
    ],
    3: [
        "$\\exp\\left(2n-4+\\frac{2}{n}\\right)$",
        "$\\exp\\left(2n-4+\\frac{1}{n}\\right)$",
        "$\\exp\\left(2n-2+\\frac{2}{n}\\right)$",
        "$\\exp\\left(n-4+\\frac{2}{n}\\right)$",
    ],
    4: [
        "$\\ln(n+1)+(n-1)\\ln k-\\frac{2n-1}{n}k^2$",
        "$0.5\\ln(n+1)+n\\ln k-\\frac{2n-1}{n}k^2$",
        "$0.5\\ln(n+1)+(n-1)\\ln k-\\frac{2n+1}{n}k^2$",
        "$0.5\\ln(n+1)+(n-1)\\ln k-\\frac{2n-1}{n}k^2$",
    ],
    5: [
        "3126826975036021918421449648904939195595",
        "3126826975036021918421449648904939195594",
        "3126826975036021918421449648904939195994",
        "3126826975036021918421449648904939195590",
    ],
    6: [
        "$(2^{2n+1}(3^n-1)-2^n(3^{n+1}-1))/(3^n+1)$",
        "$(2^{2n}(3^n-1)+2^n(3^{n+1}-1))/(3^n+1)$",
        "$(2^{2n+1}(3^n-1)+2^n(3^{n+1}-1))/(3^n-1)$",
        "$(2^{2n+1}(3^n-1)+2^n(3^{n+1}-1))/(3^n+1)$",
    ],
    7: [
        "$\\frac{hk\\sinh(kh)}{\\cosh^2(kh)+(kh)^2}$",
        "$\\frac{hk\\cosh(kh)}{\\cosh^2(kh)-(kh)^2}$",
        "$\\frac{hk\\cosh(kh)}{\\cosh^2(kh)+(kh)^2}$",
        "$\\frac{k\\cosh(kh)}{\\cosh^2(kh)+(kh)^2}$",
    ],
    8: [
        "$(p^n + (1-p)^n)/(p^2-(1-p)^2)$",
        "$(p^n - (1-p)^n)/(p^2+(1-p)^2)$",
        "$(p^{n-1} - (1-p)^{n-1})/(p^2-(1-p)^2)$",
        "$(p^n - (1-p)^n)/(p^2-(1-p)^2)$",
    ],
    9: [
        "4,6,7,8,10,11,12",
        "4,5,6,7,8,10,12",
        "3,4,6,7,8,10,11",
        "4,6,7,9,10,11,12",
    ],
    10: [
        "$(1-F_1-F_2+21F_1F_2)/22$",
        "$(1-F_1+F_2+22F_1F_2)/21$",
        "$(1-F_1-F_2+22F_1F_2)/21$",
        "$(1-F_1-F_2+22F_1F_2)/22$",
    ],
}


def _answer_options(question: dict[str, Any]) -> list[dict[str, str]]:
    rank = int(question["rank"])
    values = ANSWER_OPTIONS_BY_RANK.get(rank)
    if not values or len(values) != 4:
        raise RuntimeError(f"Question {rank} must have exactly four answer options.")

    ground_truth = question["ground_truth"]["answer"]
    if values.count(ground_truth) != 1:
        raise RuntimeError(
            f"Question {rank} must contain its ground truth exactly once."
        )
    return [
        {"label": chr(65 + index), "text": value}
        for index, value in enumerate(values)
    ]


def _correct_option_label(question: dict[str, Any]) -> str:
    ground_truth = question["ground_truth"]["answer"]
    return next(
        option["label"]
        for option in _answer_options(question)
        if option["text"] == ground_truth
    )


for loaded_question in QUESTIONS:
    _answer_options(loaded_question)


def _clean_prompt(payload: dict[str, Any]) -> str:
    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ProviderError("Enter a prompt first.")

    prompt = prompt.strip()
    if len(prompt) > MAX_PROMPT_LENGTH:
        raise ProviderError(
            f"Prompt is too long. Keep it under {MAX_PROMPT_LENGTH:,} characters."
        )
    return prompt


def _clean_model(payload: dict[str, Any]) -> str | None:
    model = payload.get("model")
    if model is None or model == "":
        return None
    if not isinstance(model, str) or len(model) > 100:
        raise ProviderError("Invalid model selection.")
    return model


def _claude_command() -> str:
    command = shutil.which("claude")
    if not command:
        raise ProviderError("Claude Code is not installed or is not on PATH.")
    return command


def claude_status() -> dict[str, Any]:
    try:
        completed = subprocess.run(
            [_claude_command(), "auth", "status"],
            cwd=BASE_DIR,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            env=os.environ.copy(),
        )
        output = completed.stdout.strip() or completed.stderr.strip()
        details = json.loads(output)
        logged_in = bool(details.get("loggedIn"))
        auth_method = str(details.get("authMethod", "none"))
        subscription = logged_in and auth_method.lower() not in {
            "api_key",
            "apikey",
        }
        return {
            "available": subscription,
            "label": "Subscription connected" if subscription else "Login required",
        }
    except (ProviderError, OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return {"available": False, "label": "Unavailable"}


def run_claude(prompt: str, model: str | None) -> str:
    status = claude_status()
    if not status["available"]:
        raise ProviderError(
            "Claude subscription login required. Run `claude login` in a terminal, "
            "then refresh this page."
        )

    command = [
        _claude_command(),
        "-p",
        "--output-format",
        "json",
        "--permission-mode",
        "dontAsk",
        "--tools",
        "",
        "--no-session-persistence",
        "--effort",
        LOWEST_REASONING_EFFORT,
    ]
    if model:
        command.extend(["--model", model])
    command.append(prompt)

    try:
        completed = subprocess.run(
            command,
            cwd=BASE_DIR,
            capture_output=True,
            text=True,
            timeout=CLAUDE_TIMEOUT_SECONDS,
            check=False,
            env=os.environ.copy(),
        )
    except subprocess.TimeoutExpired as exc:
        raise ProviderError("Claude timed out before returning an answer.") from exc

    if completed.returncode != 0:
        message = completed.stderr.strip() or completed.stdout.strip()
        raise ProviderError(message or "Claude exited without an answer.")

    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise ProviderError("Claude returned an unreadable response.") from exc

    answer = payload.get("result")
    if not isinstance(answer, str) or not answer.strip():
        raise ProviderError("Claude returned an empty response.")
    return answer.strip()


def _codex_client() -> Codex:
    return Codex(CodexConfig(cwd=str(BASE_DIR)))


def _is_chatgpt_account(account: Any) -> bool:
    return getattr(getattr(account, "root", None), "type", None) == "chatgpt"


def codex_status() -> dict[str, Any]:
    try:
        with _codex_client() as codex:
            account = codex.account().account
            if not _is_chatgpt_account(account):
                return {
                    "available": False,
                    "label": "ChatGPT login required",
                    "models": [],
                }

            response = codex.models()
            models = [
                {
                    "id": model.id,
                    "name": model.display_name,
                    "default": model.is_default,
                }
                for model in response.data
                if not model.hidden
            ]
            return {
                "available": True,
                "label": "Subscription connected",
                "models": models,
            }
    except Exception:
        return {"available": False, "label": "Unavailable", "models": []}


def run_codex(prompt: str, model: str | None) -> str:
    return run_codex_with_trace(prompt, model).answer


def _codex_reasoning_summary(result: Any) -> str | None:
    summaries: list[str] = []
    for item in getattr(result, "items", []):
        root = getattr(item, "root", item)
        if getattr(root, "type", None) != "reasoning":
            continue
        for summary in getattr(root, "summary", None) or []:
            if isinstance(summary, str) and summary.strip():
                summaries.append(summary.strip())

    if not summaries:
        return None
    combined = " ".join(summaries)
    if len(combined) <= MAX_TRACE_LENGTH:
        return combined
    return f"{combined[: MAX_TRACE_LENGTH - 1].rstrip()}…"


def run_codex_with_trace(prompt: str, model: str | None) -> ProviderResponse:
    with _codex_client() as codex:
        account = codex.account().account
        if not _is_chatgpt_account(account):
            raise ProviderError(
                "Codex ChatGPT login required. Run `codex login` in a terminal, "
                "then refresh this page."
            )

        thread = codex.thread_start(
            approval_mode=ApprovalMode.deny_all,
            cwd=str(BASE_DIR),
            developer_instructions=(
                "You are answering one self-contained quiz question. Do not modify "
                "files, run commands, browse, or use tools. Solve it from the prompt "
                "and return only the requested final answer."
            ),
            ephemeral=True,
            model=model,
            sandbox=Sandbox.read_only,
        )
        result = thread.run(prompt, effort=LOWEST_REASONING_EFFORT)
        answer = result.final_response
        if not answer or not answer.strip():
            raise ProviderError("Codex returned an empty response.")
        return ProviderResponse(
            answer=answer.strip(),
            trace=_codex_reasoning_summary(result),
        )


def run_claude_with_trace(prompt: str, model: str | None) -> ProviderResponse:
    # Claude Code's print-mode JSON does not expose a public reasoning summary.
    # Keep this empty instead of manufacturing or exposing hidden reasoning.
    return ProviderResponse(answer=run_claude(prompt, model))


@app.get("/")
def index() -> str:
    return render_template("index.html")


@app.get("/api/status")
def provider_status():
    return jsonify({"claude": claude_status(), "codex": codex_status()})


@app.get("/api/game/questions")
def game_questions():
    return jsonify(
        {
            "count": len(QUESTIONS),
            "questions": [
                {
                    "rank": question["rank"],
                    "benchmark": question["benchmark"],
                    "domain": question["domain"],
                    "subject": question["subject"],
                    "question": question["question"],
                    "options": _answer_options(question),
                }
                for question in QUESTIONS
            ],
        }
    )


@app.get("/api/game/questions/download")
def download_questions():
    payload = {
        "title": "Model Millionaire questions and answers",
        "count": len(QUESTIONS),
        "questions": [
            {
                "rank": question["rank"],
                "benchmark": question["benchmark"],
                "domain": question["domain"],
                "subject": question["subject"],
                "question": question["question"],
                "options": _answer_options(question),
                "correct_option": _correct_option_label(question),
                "expected_answer": question["ground_truth"]["answer"],
            }
            for question in QUESTIONS
        ],
    }
    response = Response(
        f"{json.dumps(payload, indent=2, ensure_ascii=False)}\n",
        content_type="application/json; charset=utf-8",
    )
    response.headers["Content-Disposition"] = (
        'attachment; filename="model-millionaire-questions-and-answers.json"'
    )
    return response


def _game_prompt(
    question: dict[str, Any],
    *,
    contestant_name: str | None = None,
    opponent_name: str | None = None,
) -> str:
    options = "\n".join(
        f"{option['label']}. {option['text']}"
        for option in _answer_options(question)
    )
    contestant_intro = (
        f"You are {contestant_name}, competing against {opponent_name} in "
        "Who Wants to Be a Millionaire. "
        if contestant_name and opponent_name
        else "You are a contestant in Who Wants to Be a Millionaire. "
    )
    return (
        f"{contestant_intro}Your opponent receives the same question at the "
        "same time. Accuracy comes first; if both answers are correct, the "
        "fastest response wins. This is a brand-new, self-contained round with "
        "no memory of earlier rounds.\n\n"
        "Choose the correct option below. Return only the option letter or the "
        "exact option text: no reasoning, no markdown fences, and no commentary. "
        "Preserve exact mathematical notation where applicable.\n\n"
        f"QUESTION\n{question['question']}\n\nOPTIONS\n{options}"
    )


def _normalize_answer(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).strip().lower()
    normalized = re.sub(r"^```(?:\w+)?\s*|\s*```$", "", normalized)
    normalized = re.sub(
        r"^\s*(?:final\s+answer|answer|result)\s*(?:is|:|=)\s*",
        "",
        normalized,
    )
    normalized = normalized.replace("\\left", "").replace("\\right", "")
    normalized = normalized.replace("\\,", "").replace("\\!", "")
    normalized = normalized.replace("\\;", "").replace("\\:", "")
    normalized = normalized.replace("\\(", "").replace("\\)", "")
    normalized = normalized.replace("\\[", "").replace("\\]", "")
    normalized = normalized.replace("$", "")
    normalized = re.sub(r"\s+", "", normalized)
    normalized = normalized.rstrip(".")
    return normalized


def _selected_option_label(
    answer: str,
    options: list[dict[str, str]],
) -> str | None:
    candidates = [answer]
    lines = [line for line in answer.splitlines() if line.strip()]
    if lines:
        candidates.append(lines[-1])

    for candidate in candidates:
        label_match = re.match(
            r"^\s*(?:option\s*)?([a-d])(?:\s*[.):\-]|\s*$)",
            candidate,
            flags=re.IGNORECASE,
        )
        if label_match:
            return label_match.group(1).upper()

        normalized_candidate = _normalize_answer(candidate)
        for option in options:
            if normalized_candidate == _normalize_answer(option["text"]):
                return option["label"]
    return None


def _answer_is_correct(
    answer: str,
    ground_truth: str,
    correct_label: str | None = None,
) -> bool:
    candidate = _normalize_answer(answer)
    expected = _normalize_answer(ground_truth)
    if candidate == expected:
        return True

    if correct_label:
        raw_label_match = re.match(
            r"^\s*(?:option\s*)?([a-d])(?:\s*[.):\-]|\s*$)",
            answer,
            flags=re.IGNORECASE,
        )
        if (
            raw_label_match
            and raw_label_match.group(1).upper() == correct_label.upper()
        ):
            return True

        label_match = re.fullmatch(
            r"(?:option)?([a-d])(?:[.):])?",
            candidate,
            flags=re.IGNORECASE,
        )
        if label_match and label_match.group(1).upper() == correct_label.upper():
            return True

    # A model occasionally ignores the answer-only instruction and includes a
    # short label or derivation. Preserve deterministic exact-match judging,
    # while allowing the benchmark answer to appear as the final line.
    lines = [line for line in answer.splitlines() if line.strip()]
    return bool(lines) and _normalize_answer(lines[-1]) == expected


def _run_contestant(
    provider_name: str,
    provider,
    prompt: str,
    model: str | None,
    ground_truth: str,
    correct_label: str | None = None,
    answer_options: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    prompt_sent_at = (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )
    started = time.perf_counter()
    try:
        response = provider(prompt, model)
        if isinstance(response, ProviderResponse):
            answer = response.answer
            trace = response.trace
        else:
            answer = response
            trace = None
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        selected_label = (
            _selected_option_label(answer, answer_options)
            if answer_options
            else None
        )
        return {
            "provider": provider_name,
            "name": CONTESTANT_NAMES[provider_name],
            "answer": answer,
            "selected_label": selected_label,
            "correct": _answer_is_correct(answer, ground_truth, correct_label),
            "latency_ms": elapsed_ms,
            "prompt_sent_at": prompt_sent_at,
            "trace": trace,
            "error": None,
        }
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        app.logger.exception("%s failed during game round", provider_name)
        return {
            "provider": provider_name,
            "name": CONTESTANT_NAMES[provider_name],
            "answer": "",
            "selected_label": None,
            "correct": False,
            "latency_ms": elapsed_ms,
            "prompt_sent_at": prompt_sent_at,
            "trace": None,
            "error": str(exc),
        }


def _round_winner(results: dict[str, dict[str, Any]]) -> str | None:
    correct = [result for result in results.values() if result["correct"]]
    if not correct:
        return None
    return min(correct, key=lambda result: result["latency_ms"])["provider"]


def _round_results_complete(results: dict[str, dict[str, Any]]) -> bool:
    return all(
        name in results
        and not results[name].get("error")
        and bool(str(results[name].get("answer", "")).strip())
        for name in CONTESTANT_NAMES
    )


def _history_path() -> Path:
    configured = app.config.get("HISTORY_FILE")
    return Path(configured) if configured else HISTORY_FILE


def _history_record_complete(record: dict[str, Any]) -> bool:
    return all(
        isinstance(record.get(key), str) and bool(record[key].strip())
        for key in ("claude_code_answer", "codex_answer")
    )


def _read_history_records() -> list[dict[str, Any]]:
    try:
        history = json.loads(_history_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    if not isinstance(history, list):
        raise RuntimeError(f"{_history_path().name} must contain a JSON array.")
    return [item for item in history if isinstance(item, dict)]


def _prune_incomplete_history() -> None:
    history_path = _history_path()
    temporary_path = history_path.with_suffix(".json.tmp")
    with HISTORY_LOCK:
        history = _read_history_records()
        complete_history = [
            record for record in history if _history_record_complete(record)
        ]
        if len(complete_history) == len(history):
            return
        temporary_path.write_text(
            f"{json.dumps(complete_history, indent=2, ensure_ascii=False)}\n",
            encoding="utf-8",
        )
        temporary_path.replace(history_path)


def _append_history(
    question: dict[str, Any],
    ground_truth: str,
    results: dict[str, dict[str, Any]],
) -> None:
    record = {
        "question": question["question"],
        "expected_answer": ground_truth,
        "codex_answer": results["codex"]["answer"],
        "claude_code_answer": results["claude"]["answer"],
        "claude_seconds": round(results["claude"]["latency_ms"] / 1000, 3),
        "codex_seconds": round(results["codex"]["latency_ms"] / 1000, 3),
        "prompt_sent_at": {
            "claude_code": results["claude"]["prompt_sent_at"],
            "codex": results["codex"]["prompt_sent_at"],
        },
    }

    history_path = _history_path()
    temporary_path = history_path.with_suffix(".json.tmp")
    with HISTORY_LOCK:
        try:
            history = json.loads(history_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            history = []
        if not isinstance(history, list):
            raise RuntimeError(f"{history_path.name} must contain a JSON array.")

        history = [
            item
            for item in history
            if not (
                isinstance(item, dict)
                and item.get("question") == record["question"]
                and not _history_record_complete(item)
            )
        ]
        if any(
            item.get("question") == record["question"]
            and item.get("prompt_sent_at") == record["prompt_sent_at"]
            for item in history
            if isinstance(item, dict)
        ):
            return

        history.append(record)
        temporary_path.write_text(
            f"{json.dumps(history, indent=2, ensure_ascii=False)}\n",
            encoding="utf-8",
        )
        temporary_path.replace(history_path)


def _narration_path() -> Path:
    configured = app.config.get("NARRATION_FILE")
    return Path(configured) if configured else NARRATION_FILE


def _narration_audio_dir() -> Path:
    configured = app.config.get("NARRATION_AUDIO_DIR")
    return Path(configured) if configured else NARRATION_AUDIO_DIR


def _generate_narration_audio(
    episode_id: str,
    rank: int,
    phase: str,
    narration: str,
) -> str:
    command = shutil.which("say")
    if not command:
        raise ProviderError("The local macOS narrator voice is unavailable.")

    episode_directory = _narration_audio_dir() / episode_id
    episode_directory.mkdir(parents=True, exist_ok=True)
    filename = f"question-{rank:02d}-{phase}.wav"
    audio_path = episode_directory / filename
    completed = subprocess.run(
        [
            command,
            "-v",
            str(app.config.get("NARRATOR_VOICE", DEFAULT_NARRATOR_VOICE)),
            "-r",
            "175",
            "-o",
            str(audio_path),
            "--data-format=LEI16@22050",
            narration,
        ],
        cwd=BASE_DIR,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env=os.environ.copy(),
    )
    if completed.returncode != 0 or not audio_path.exists():
        message = completed.stderr.strip() or completed.stdout.strip()
        raise ProviderError(message or "The local narrator could not create audio.")
    return f"/api/narration/audio/{episode_id}/{filename}"


def _read_narration_episodes(path: Path) -> list[dict[str, Any]]:
    try:
        episodes = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    if not isinstance(episodes, list):
        raise RuntimeError(f"{path.name} must contain a JSON array.")
    return episodes


def _write_narration_episodes(
    path: Path,
    episodes: list[dict[str, Any]],
) -> None:
    temporary_path = path.with_suffix(".json.tmp")
    temporary_path.write_text(
        f"{json.dumps(episodes, indent=2, ensure_ascii=False)}\n",
        encoding="utf-8",
    )
    temporary_path.replace(path)


def _question_record_is_durable(
    question: dict[str, Any],
    history: list[dict[str, Any]],
) -> bool:
    if not question.get("narration_completed_at"):
        return False

    contestant_results = question.get("contestant_results")
    if isinstance(contestant_results, dict) and contestant_results:
        return _round_results_complete(contestant_results)

    question_text = question.get("question")
    if not question_text:
        return True
    matching_history = [
        record
        for record in history
        if record.get("question") == question_text
    ]
    return bool(
        matching_history
        and _history_record_complete(matching_history[-1])
    )


def _checkpoint_from_episode(episode: dict[str, Any]) -> dict[str, Any]:
    history = _read_history_records()
    completed_by_rank: dict[int, dict[str, Any]] = {}
    for question in episode.get("questions", []):
        rank = question.get("rank")
        if not (
            isinstance(rank, int)
            and rank in QUESTIONS_BY_RANK
        ):
            continue
        if _question_record_is_durable(question, history):
            completed_by_rank[rank] = question

    scores = {"claude": 0, "codex": 0}
    winnings = {"claude": 0, "codex": 0}
    prize_wins: dict[str, list[int]] = {"claude": [], "codex": []}
    completed_rounds = []
    for rank in sorted(completed_by_rank):
        winner = completed_by_rank[rank].get("winner")
        completed_rounds.append({"rank": rank, "winner": winner})
        if winner in scores:
            prize = QUESTION_PRIZES[rank - 1]
            scores[winner] += 1
            winnings[winner] += prize
            prize_wins[winner].append(prize)

    next_rank = next(
        (
            rank
            for rank in range(1, len(QUESTIONS) + 1)
            if rank not in completed_by_rank
        ),
        len(QUESTIONS) + 1,
    )
    episode_completed = bool(
        next_rank > len(QUESTIONS)
        or (
            episode.get("episode_completed_at")
            and not episode.get("questions")
        )
    )
    active = bool(
        (not episode_completed and next_rank <= len(QUESTIONS))
        or (episode_completed and completed_rounds)
    )
    return {
        "active": active,
        "episode_completed": episode_completed,
        "episode_id": episode.get("episode_id"),
        "episode_day_time": episode.get("episode_day_time"),
        "claude_model": episode.get("claude_model") or DEFAULT_CLAUDE_MODEL,
        "codex_model": episode.get("codex_model") or DEFAULT_CODEX_MODEL,
        "completed_rounds": completed_rounds,
        "next_rank": (
            next_rank
            if active and not episode_completed
            else None
        ),
        "scores": scores,
        "winnings": winnings,
        "prize_wins": prize_wins,
    }


def _episode_progress(episode: dict[str, Any]) -> tuple[int, int, int]:
    checkpoint = _checkpoint_from_episode(episode)
    completed_count = len(checkpoint["completed_rounds"])
    return (
        completed_count,
        1 if checkpoint.get("episode_completed") else 0,
        len(episode.get("questions", [])),
    )


def _best_episode_for_model_pair(
    episodes: list[dict[str, Any]],
    claude_model: str,
    codex_model: str,
) -> dict[str, Any] | None:
    candidates = [
        (index, episode)
        for index, episode in enumerate(episodes)
        if (episode.get("claude_model") or DEFAULT_CLAUDE_MODEL) == claude_model
        and (episode.get("codex_model") or DEFAULT_CODEX_MODEL) == codex_model
    ]
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda item: (*_episode_progress(item[1]), item[0]),
    )[1]


def _latest_game_checkpoint() -> dict[str, Any]:
    _prune_incomplete_history()
    path = _narration_path()
    with NARRATION_LOCK:
        episodes = _read_narration_episodes(path)
        if episodes:
            latest = episodes[-1]
            claude_model = latest.get("claude_model") or DEFAULT_CLAUDE_MODEL
            codex_model = latest.get("codex_model") or DEFAULT_CODEX_MODEL
            episode = _best_episode_for_model_pair(
                episodes,
                claude_model,
                codex_model,
            ) or latest
            checkpoint = _checkpoint_from_episode(episode)
            if checkpoint["active"]:
                return checkpoint
    return {"active": False}


def _game_checkpoint_for_episode(episode_id: str) -> dict[str, Any]:
    path = _narration_path()
    with NARRATION_LOCK:
        episodes = _read_narration_episodes(path)
        episode = next(
            (item for item in episodes if item.get("episode_id") == episode_id),
            None,
        )
    if episode is None:
        return {"active": False}
    return _checkpoint_from_episode(episode)


def _round_snapshot_for_episode(
    episode_id: str,
    rank: int,
    claude_model: str,
    codex_model: str,
) -> bool:
    path = _narration_path()
    with NARRATION_LOCK:
        episodes = _read_narration_episodes(path)
        episode = next(
            (item for item in episodes if item.get("episode_id") == episode_id),
            None,
        )
        if episode is None:
            raise ProviderError("Choose a valid narration episode.")

        saved_claude_model = (
            episode.get("claude_model") or DEFAULT_CLAUDE_MODEL
        )
        saved_codex_model = (
            episode.get("codex_model") or DEFAULT_CODEX_MODEL
        )
        if (
            saved_claude_model != claude_model
            or saved_codex_model != codex_model
        ):
            raise ProviderError(
                "This episode is locked to its original Claude and Codex models."
            )

        question_record = next(
            (
                item
                for item in episode.get("questions", [])
                if item.get("rank") == rank
            ),
            None,
        )
        if question_record is None:
            return False
        return _question_record_is_durable(
            question_record,
            _read_history_records(),
        )


def _now_local_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _truncate_spoken_text(value: str, limit: int) -> str:
    compact = re.sub(r"\s+", " ", value).strip()
    if len(compact) <= limit:
        return compact
    shortened = compact[: limit - 3].rsplit(" ", 1)[0].rstrip(" ,;:")
    return f"{shortened}..."


def _speech_friendly_text(value: str) -> str:
    text = re.sub(
        r"```.*?```",
        " This prompt includes a technical passage shown on screen. ",
        value,
        flags=re.DOTALL,
    )
    replacements = {
        "\\frac": " fraction ",
        "\\sqrt": " square root ",
        "\\ln": " natural log ",
        "\\exp": " exponential ",
        "\\cosh": " hyperbolic cosine ",
        "\\sinh": " hyperbolic sine ",
        "\\left": " ",
        "\\right": " ",
        "$": " ",
        "`": " ",
        "_": " ",
        "^": " to the power of ",
        "{": " ",
        "}": " ",
    }
    for source, replacement in replacements.items():
        text = text.replace(source, replacement)
    text = re.sub(r"https?://\S+", "a linked reference", text)
    return re.sub(r"\s+", " ", text).strip()


def _question_narration(question: dict[str, Any]) -> str:
    rank = int(question["rank"])
    subject = str(question.get("subject") or question.get("domain") or "general knowledge")
    original = str(question["question"])
    spoken = _speech_friendly_text(original)

    if len(original) > 700 or len(spoken) > 620:
        sentences = [
            sentence.strip()
            for sentence in re.split(r"(?<=[.!?])\s+", spoken)
            if sentence.strip()
        ]
        opening = _truncate_spoken_text(sentences[0] if sentences else spoken, 230)
        task = _truncate_spoken_text(sentences[-1] if sentences else spoken, 300)
        if task == opening:
            summary = opening
        else:
            summary = f"{opening} In short, your task is this: {task}"
        lead = f"Question {rank}, in {subject}. Here is the short version. "
    else:
        summary = _truncate_spoken_text(spoken, 620)
        lead = f"Question {rank}, in {subject}. "

    return (
        f"{lead}{summary} The four answer choices are displayed on screen. "
        "Contestants, lock in your answers."
    )


def _create_narration_episode(payload: dict[str, Any]) -> dict[str, Any]:
    now = datetime.now().astimezone()
    claude_model = payload.get("claude_model") or DEFAULT_CLAUDE_MODEL
    codex_model = payload.get("codex_model") or DEFAULT_CODEX_MODEL
    path = _narration_path()
    with NARRATION_LOCK:
        episodes = _read_narration_episodes(path)
        existing = _best_episode_for_model_pair(
            episodes,
            claude_model,
            codex_model,
        )
        if existing is not None:
            reused = dict(existing)
            reused["_reused"] = True
            return reused

        episode = {
            "episode_id": str(uuid.uuid4()),
            "episode_day_time": now.isoformat(timespec="milliseconds"),
            "episode_date": now.date().isoformat(),
            "episode_time": now.strftime("%H:%M:%S"),
            "episode_timezone": str(now.tzinfo),
            "claude_model": claude_model,
            "codex_model": codex_model,
            "claude_reasoning_effort": LOWEST_REASONING_EFFORT,
            "codex_reasoning_effort": LOWEST_REASONING_EFFORT,
            "narrator_voice": str(
                app.config.get("NARRATOR_VOICE", DEFAULT_NARRATOR_VOICE)
            ),
            "questions": [],
            "episode_completed_at": None,
            "_reused": False,
        }
        stored_episode = {
            key: value
            for key, value in episode.items()
            if key != "_reused"
        }
        episodes.append(stored_episode)
        _write_narration_episodes(path, episodes)
    return episode


def _record_question_narration(
    episode_id: str,
    question: dict[str, Any],
) -> dict[str, str]:
    narration = _question_narration(question)
    narrator_voice = str(
        app.config.get("NARRATOR_VOICE", DEFAULT_NARRATOR_VOICE)
    )
    path = _narration_path()
    with NARRATION_LOCK:
        episodes = _read_narration_episodes(path)
        episode = next(
            (item for item in episodes if item.get("episode_id") == episode_id),
            None,
        )
        if episode is None:
            raise ProviderError("Choose a valid narration episode.")

        rank = int(question["rank"])
        existing = next(
            (item for item in episode["questions"] if item.get("rank") == rank),
            None,
        )
        if existing is None or episode.get("narrator_voice") != narrator_voice:
            audio_url = _generate_narration_audio(
                episode_id,
                rank,
                "opening",
                narration,
            )
            if existing is None:
                episode["questions"].append(
                    {
                        "rank": rank,
                        "question": question["question"],
                        "question_narration": narration,
                        "question_audio_url": audio_url,
                        "result_narration": None,
                        "result_audio_url": None,
                        "winner": None,
                        "contestant_results": {},
                        "narration_started_at": _now_local_iso(),
                        "narration_completed_at": None,
                    }
                )
            else:
                existing["question_narration"] = narration
                existing["question_audio_url"] = audio_url
        else:
            narration = existing["question_narration"]
            audio_url = existing["question_audio_url"]
        episode["narrator_voice"] = narrator_voice
        _write_narration_episodes(path, episodes)
    return {"narration": narration, "audio_url": audio_url}


def _round_result_narration(
    round_data: dict[str, Any],
    results: dict[str, dict[str, Any]],
) -> str:
    winner = _round_winner(results)
    rank = round_data["rank"]
    correct_label = round_data["correct_label"]
    if winner:
        winner_result = results[winner]
        other_name = "codex" if winner == "claude" else "claude"
        seconds = winner_result["latency_ms"] / 1000
        if results[other_name]["correct"]:
            delta = abs(
                winner_result["latency_ms"] - results[other_name]["latency_ms"]
            ) / 1000
            narration = (
                f"Both contestants are correct. {winner_result['name']} wins "
                f"round {rank} by {delta:.2f} seconds."
            )
        else:
            narration = (
                f"{winner_result['name']} wins round {rank} with the correct "
                f"answer in {seconds:.2f} seconds."
            )
    else:
        narration = (
            f"Neither contestant wins round {rank}. No point is awarded."
        )
    narration += f" The correct choice was {correct_label}."

    if rank == len(QUESTIONS):
        scores = dict(round_data["prior_scores"])
        if winner:
            scores[winner] += 1
        if scores["claude"] == scores["codex"]:
            narration += (
                f" After ten questions, the episode ends in a draw at "
                f"{scores['claude']} points each."
            )
        else:
            champion = "Claude Code" if scores["claude"] > scores["codex"] else "Codex"
            narration += (
                f" After ten questions, {champion} wins the episode, "
                f"{scores['claude']} to {scores['codex']}."
            )
    return narration


def _complete_question_narration(
    episode_id: str,
    round_data: dict[str, Any],
    results: dict[str, dict[str, Any]],
    result_narration: str,
) -> str:
    path = _narration_path()
    with NARRATION_LOCK:
        episodes = _read_narration_episodes(path)
        episode = next(
            (item for item in episodes if item.get("episode_id") == episode_id),
            None,
        )
        if episode is None:
            raise ProviderError("Choose a valid narration episode.")

        question_record = next(
            (
                item
                for item in episode["questions"]
                if item.get("rank") == round_data["rank"]
            ),
            None,
        )
        if question_record is None:
            raise ProviderError("Narrate the question before completing its round.")

        audio_url = _generate_narration_audio(
            episode_id,
            round_data["rank"],
            "result",
            result_narration,
        )
        question_record["result_narration"] = result_narration
        question_record["result_audio_url"] = audio_url
        question_record["winner"] = _round_winner(results)
        saved_at = _now_local_iso()
        question_record["contestant_results"] = {
            name: {**result, "saved_at": saved_at}
            for name, result in results.items()
            if name in CONTESTANT_NAMES
        }
        question_record["narration_completed_at"] = _now_local_iso()
        episode["narrator_voice"] = str(
            app.config.get("NARRATOR_VOICE", DEFAULT_NARRATOR_VOICE)
        )
        if round_data["rank"] == len(QUESTIONS):
            episode["episode_completed_at"] = _now_local_iso()
        _write_narration_episodes(path, episodes)
    return audio_url


@app.post("/api/narration/episode")
def create_narration_episode():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Send a JSON request body."}), 400
    episode = _create_narration_episode(payload)
    checkpoint = _checkpoint_from_episode(episode)
    return jsonify(
        {
            "episode_id": episode["episode_id"],
            "episode_day_time": episode["episode_day_time"],
            "reused": bool(episode.get("_reused")),
            "checkpoint": checkpoint,
        }
    )


@app.get("/api/game/checkpoint")
def game_checkpoint():
    return jsonify(_latest_game_checkpoint())


@app.post("/api/narration/question")
def narrate_question():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Send a JSON request body."}), 400
    episode_id = payload.get("episode_id")
    rank = payload.get("rank")
    if not isinstance(episode_id, str) or not episode_id:
        return jsonify({"error": "Choose a valid narration episode."}), 400
    if not isinstance(rank, int) or rank not in QUESTIONS_BY_RANK:
        return jsonify({"error": "Choose a valid question rank from 1 to 10."}), 400
    try:
        narration_payload = _record_question_narration(
            episode_id,
            QUESTIONS_BY_RANK[rank],
        )
        return jsonify({"rank": rank, **narration_payload})
    except ProviderError as exc:
        return jsonify({"error": str(exc)}), 400


@app.get("/api/narration/audio/<episode_id>/<filename>")
def narration_audio(episode_id: str, filename: str):
    if not re.fullmatch(r"[0-9a-f-]{36}", episode_id) or not re.fullmatch(
        r"question-\d{2}-(?:opening|result)\.wav",
        filename,
    ):
        return jsonify({"error": "Invalid narration audio path."}), 404
    return send_from_directory(
        _narration_audio_dir() / episode_id,
        filename,
        mimetype="audio/wav",
        conditional=True,
    )


def _prepare_round(payload: dict[str, Any]) -> dict[str, Any]:
    rank = payload.get("rank")
    if not isinstance(rank, int) or rank not in QUESTIONS_BY_RANK:
        raise ProviderError("Choose a valid question rank from 1 to 10.")

    claude_model = (
        _clean_model({"model": payload.get("claude_model")})
        or DEFAULT_CLAUDE_MODEL
    )
    codex_model = (
        _clean_model({"model": payload.get("codex_model")})
        or DEFAULT_CODEX_MODEL
    )

    question = QUESTIONS_BY_RANK[rank]
    prompts = {
        "claude": _game_prompt(
            question,
            contestant_name=CONTESTANT_NAMES["claude"],
            opponent_name=CONTESTANT_NAMES["codex"],
        ),
        "codex": _game_prompt(
            question,
            contestant_name=CONTESTANT_NAMES["codex"],
            opponent_name=CONTESTANT_NAMES["claude"],
        ),
    }
    ground_truth = question["ground_truth"]["answer"]
    correct_label = _correct_option_label(question)
    answer_options = _answer_options(question)
    episode_id = payload.get("episode_id")
    if episode_id is not None and (
        not isinstance(episode_id, str) or not episode_id
    ):
        raise ProviderError("Choose a valid narration episode.")
    if episode_id:
        completed = _round_snapshot_for_episode(
            episode_id,
            rank,
            claude_model,
            codex_model,
        )
        if completed:
            raise RoundAlreadyCompleteError(episode_id, rank)

    prior_scores = {
        "claude": payload.get("claude_score", 0),
        "codex": payload.get("codex_score", 0),
    }
    if any(
        not isinstance(value, int) or value < 0
        for value in prior_scores.values()
    ):
        raise ProviderError("Scores must be non-negative integers.")
    return {
        "rank": rank,
        "question": question,
        "prompts": prompts,
        "ground_truth": ground_truth,
        "correct_label": correct_label,
        "answer_options": answer_options,
        "claude_model": claude_model,
        "codex_model": codex_model,
        "episode_id": episode_id,
        "prior_scores": prior_scores,
    }


def _submit_round(pool: ThreadPoolExecutor, round_data: dict[str, Any]):
    providers = {
        "claude": (
            run_claude_with_trace,
            round_data["claude_model"],
        ),
        "codex": (
            run_codex_with_trace,
            round_data["codex_model"],
        ),
    }
    return {
        name: pool.submit(
            _run_contestant,
            name,
            provider,
            round_data["prompts"][name],
            model,
            round_data["ground_truth"],
            round_data["correct_label"],
            round_data["answer_options"],
        )
        for name, (provider, model) in providers.items()
    }


def _round_response(
    round_data: dict[str, Any],
    results: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    round_complete = _round_results_complete(results)
    return {
        "rank": round_data["rank"],
        "ground_truth": round_data["ground_truth"] if round_complete else None,
        "winner": _round_winner(results) if round_complete else None,
        "results": results,
        "fresh_inference": True,
        "round_complete": round_complete,
    }


@app.post("/api/game/round")
def play_round():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Send a JSON request body."}), 400

    try:
        round_data = _prepare_round(payload)
    except RoundAlreadyCompleteError as exc:
        return jsonify(
            {
                "error": str(exc),
                "code": "round_already_complete",
                "checkpoint": _game_checkpoint_for_episode(exc.episode_id),
            }
        ), 409
    except ProviderError as exc:
        return jsonify({"error": str(exc)}), 400

    # Each task invokes a separate, stateless provider session. Starting both
    # futures before collecting either result makes the latency race genuine.
    with ThreadPoolExecutor(
        max_workers=2,
        thread_name_prefix=f"round-{round_data['rank']}",
    ) as pool:
        futures = _submit_round(pool, round_data)
        results = {}
        for name, future in futures.items():
            results[name] = future.result()

    round_complete = _round_results_complete(results)
    result_narration = (
        _round_result_narration(round_data, results)
        if round_complete
        else None
    )
    narration_audio_url = None
    if round_complete and round_data["episode_id"]:
        narration_audio_url = _complete_question_narration(
            round_data["episode_id"],
            round_data,
            results,
            result_narration,
        )
    if round_complete:
        _append_history(round_data["question"], round_data["ground_truth"], results)
    response_payload = _round_response(round_data, results)
    response_payload["narration"] = result_narration
    response_payload["narration_audio_url"] = narration_audio_url
    return jsonify(response_payload)


@app.post("/api/game/round/stream")
def play_round_stream():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Send a JSON request body."}), 400

    try:
        round_data = _prepare_round(payload)
    except RoundAlreadyCompleteError as exc:
        return jsonify(
            {
                "error": str(exc),
                "code": "round_already_complete",
                "checkpoint": _game_checkpoint_for_episode(exc.episode_id),
            }
        ), 409
    except ProviderError as exc:
        return jsonify({"error": str(exc)}), 400

    @stream_with_context
    def generate():
        results: dict[str, dict[str, Any]] = {}
        with ThreadPoolExecutor(
            max_workers=2,
            thread_name_prefix=f"round-{round_data['rank']}",
        ) as pool:
            futures = _submit_round(pool, round_data)
            names_by_future = {future: name for name, future in futures.items()}
            for future in as_completed(names_by_future):
                name = names_by_future[future]
                result = future.result()
                results[name] = result
                yield (
                    json.dumps(
                        {"type": "contestant", "name": name, "result": result},
                        ensure_ascii=False,
                    )
                    + "\n"
                )

        round_complete = _round_results_complete(results)
        result_narration = (
            _round_result_narration(round_data, results)
            if round_complete
            else None
        )
        narration_audio_url = None
        if round_complete and round_data["episode_id"]:
            narration_audio_url = _complete_question_narration(
                round_data["episode_id"],
                round_data,
                results,
                result_narration,
            )
        if round_complete:
            _append_history(
                round_data["question"],
                round_data["ground_truth"],
                results,
            )
        final_payload = _round_response(round_data, results)
        final_payload["narration"] = result_narration
        final_payload["narration_audio_url"] = narration_audio_url
        yield (
            json.dumps(
                {"type": "final", **final_payload},
                ensure_ascii=False,
            )
            + "\n"
        )

    return Response(
        generate(),
        content_type="application/x-ndjson; charset=utf-8",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/claude")
def ask_claude():
    return _handle_provider(run_claude, DEFAULT_CLAUDE_MODEL)


@app.post("/api/codex")
def ask_codex():
    return _handle_provider(run_codex, DEFAULT_CODEX_MODEL)


def _handle_provider(provider, default_model: str):
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Send a JSON request body."}), 400

    try:
        answer = provider(
            _clean_prompt(payload),
            _clean_model(payload) or default_model,
        )
        return jsonify({"answer": answer})
    except ProviderError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        app.logger.exception("Provider request failed")
        return jsonify({"error": f"Provider error: {exc}"}), 502


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
