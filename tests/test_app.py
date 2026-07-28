import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import (
    DEFAULT_CLAUDE_MODEL,
    DEFAULT_CODEX_MODEL,
    DEFAULT_NARRATOR_VOICE,
    LOWEST_REASONING_EFFORT,
    QUESTIONS,
    ProviderResponse,
    _answer_is_correct,
    _answer_options,
    _codex_reasoning_summary,
    _correct_option_label,
    _game_prompt,
    _is_chatgpt_account,
    _selected_option_label,
    app,
    run_claude,
    run_codex_with_trace,
)


class AppTestCase(TestCase):
    def setUp(self):
        self.temporary_directory = TemporaryDirectory()
        self.history_file = Path(self.temporary_directory.name) / "history.json"
        self.narration_file = (
            Path(self.temporary_directory.name) / "narration.json"
        )
        self.narration_audio_dir = (
            Path(self.temporary_directory.name) / "narration-audio"
        )
        app.config.update(
            TESTING=True,
            HISTORY_FILE=str(self.history_file),
            NARRATION_FILE=str(self.narration_file),
            NARRATION_AUDIO_DIR=str(self.narration_audio_dir),
        )
        self.client = app.test_client()

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_index_renders_both_providers(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Claude Code", response.data)
        self.assertIn(b"Codex", response.data)
        self.assertIn(b"Model Millionaire", response.data)
        self.assertIn(b"Presenter \xc2\xb7 live subtitles", response.data)
        self.assertIn(b"data-presenter-subtitle-text", response.data)
        self.assertIn(b'<option value="haiku" selected>', response.data)

    def test_rejects_blank_prompt(self):
        response = self.client.post(
            "/api/claude",
            json={"prompt": "   ", "model": ""},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "Enter a prompt first.")

    def test_chatgpt_account_detection_uses_sdk_root(self):
        account = type(
            "Account",
            (),
            {"root": type("ChatgptAccount", (), {"type": "chatgpt"})()},
        )()
        self.assertTrue(_is_chatgpt_account(account))

    @patch("app.run_claude", return_value="Hello from Claude")
    def test_claude_endpoint_returns_answer(self, run_claude):
        response = self.client.post(
            "/api/claude",
            json={"prompt": "Hello", "model": "sonnet"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"answer": "Hello from Claude"})
        run_claude.assert_called_once_with("Hello", "sonnet")

    @patch("app.run_codex", return_value="Hello from Codex")
    def test_codex_endpoint_returns_answer(self, run_codex):
        response = self.client.post(
            "/api/codex",
            json={"prompt": "Hello", "model": "gpt-test"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"answer": "Hello from Codex"})
        run_codex.assert_called_once_with("Hello", "gpt-test")

    @patch("app.run_claude", return_value="Hello from Claude")
    def test_claude_endpoint_uses_haiku_by_default(self, run_claude):
        response = self.client.post("/api/claude", json={"prompt": "Hello"})
        self.assertEqual(response.status_code, 200)
        run_claude.assert_called_once_with("Hello", DEFAULT_CLAUDE_MODEL)

    @patch("app.run_codex", return_value="Hello from Codex")
    def test_codex_endpoint_uses_spark_by_default(self, run_codex):
        response = self.client.post("/api/codex", json={"prompt": "Hello"})
        self.assertEqual(response.status_code, 200)
        run_codex.assert_called_once_with("Hello", DEFAULT_CODEX_MODEL)

    @patch("app.claude_status", return_value={"available": True})
    @patch("app.subprocess.run")
    def test_claude_uses_lowest_reasoning_effort(
        self,
        subprocess_run,
        _claude_status,
    ):
        subprocess_run.return_value = type(
            "Completed",
            (),
            {
                "returncode": 0,
                "stdout": json.dumps({"result": "B"}),
                "stderr": "",
            },
        )()

        self.assertEqual(run_claude("Question", "haiku"), "B")
        command = subprocess_run.call_args.args[0]
        effort_index = command.index("--effort")
        self.assertEqual(command[effort_index + 1], LOWEST_REASONING_EFFORT)

    @patch("app._codex_client")
    def test_codex_uses_lowest_reasoning_effort(self, codex_client):
        codex = codex_client.return_value.__enter__.return_value
        codex.account.return_value.account = type(
            "Account",
            (),
            {"root": type("ChatgptAccount", (), {"type": "chatgpt"})()},
        )()
        thread = codex.thread_start.return_value
        thread.run.return_value = type(
            "TurnResult",
            (),
            {"final_response": "B", "items": []},
        )()

        result = run_codex_with_trace("Question", "gpt-5.3-codex-spark")

        self.assertEqual(result.answer, "B")
        thread.run.assert_called_once_with(
            "Question",
            effort=LOWEST_REASONING_EFFORT,
        )

    def test_questions_endpoint_does_not_leak_ground_truth(self):
        response = self.client.get("/api/game/questions")
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["count"], 10)
        self.assertEqual(len(payload["questions"]), 10)
        self.assertNotIn("ground_truth", payload["questions"][0])
        for question in payload["questions"]:
            self.assertEqual(
                [option["label"] for option in question["options"]],
                ["A", "B", "C", "D"],
            )
            self.assertEqual(len(question["options"]), 4)

    def test_questions_download_includes_answers_and_attachment_name(self):
        response = self.client.get("/api/game/questions/download")
        payload = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/json")
        self.assertIn(
            'filename="model-millionaire-questions-and-answers.json"',
            response.headers["Content-Disposition"],
        )
        self.assertEqual(payload["count"], 10)
        self.assertEqual(len(payload["questions"]), 10)
        first = payload["questions"][0]
        self.assertEqual(first["correct_option"], "B")
        self.assertEqual(
            first["expected_answer"],
            first["options"][1]["text"],
        )

    def test_answer_matcher_allows_final_answer_label_and_latex_spacing(self):
        self.assertTrue(
            _answer_is_correct(
                "Final answer: $\\frac{hk \\cosh(kh)}"
                "{\\cosh^2(kh) + (kh)^2}$",
                "$\\frac{hk\\cosh(kh)}{\\cosh^2(kh)+(kh)^2}$",
            )
        )
        self.assertFalse(_answer_is_correct("42", "43"))

    def test_answer_matcher_accepts_correct_multiple_choice_letter(self):
        question = QUESTIONS[6]
        expected = question["ground_truth"]["answer"]
        correct_label = _correct_option_label(question)
        self.assertEqual(correct_label, "C")
        self.assertTrue(_answer_is_correct("C", expected, correct_label))
        self.assertTrue(_answer_is_correct("Option C.", expected, correct_label))
        self.assertTrue(
            _answer_is_correct(f"C. {expected}", expected, correct_label)
        )
        self.assertFalse(_answer_is_correct("A", expected, correct_label))

    def test_game_prompt_includes_all_four_options_and_exact_ground_truth(self):
        question = QUESTIONS[3]
        prompt = _game_prompt(question)
        options = _answer_options(question)
        self.assertIn("OPTIONS", prompt)
        for option in options:
            self.assertIn(f"{option['label']}. {option['text']}", prompt)
        self.assertEqual(
            sum(
                option["text"] == question["ground_truth"]["answer"]
                for option in options
            ),
            1,
        )

    def test_game_prompts_name_each_contestant_and_opponent(self):
        question = QUESTIONS[0]
        claude_prompt = _game_prompt(
            question,
            contestant_name="Claude Code",
            opponent_name="Codex",
        )
        codex_prompt = _game_prompt(
            question,
            contestant_name="Codex",
            opponent_name="Claude Code",
        )

        self.assertIn(
            "You are Claude Code, competing against Codex in "
            "Who Wants to Be a Millionaire.",
            claude_prompt,
        )
        self.assertIn(
            "You are Codex, competing against Claude Code in "
            "Who Wants to Be a Millionaire.",
            codex_prompt,
        )
        self.assertIn(
            "Your opponent receives the same question at the same time.",
            claude_prompt,
        )
        self.assertIn("the fastest response wins", codex_prompt)

    def test_selected_option_label_accepts_letter_and_exact_text(self):
        options = _answer_options(QUESTIONS[0])
        self.assertEqual(_selected_option_label("B", options), "B")
        self.assertEqual(_selected_option_label("Option B.", options), "B")
        self.assertEqual(
            _selected_option_label("get pwned!!!!1;5571337", options),
            "B",
        )
        self.assertIsNone(_selected_option_label("Not one of the choices", options))

    def test_narration_episode_saves_shortened_question_script(self):
        episode_response = self.client.post(
            "/api/narration/episode",
            json={"claude_model": "haiku", "codex_model": "gpt-test"},
        )
        episode = episode_response.get_json()
        narration_response = self.client.post(
            "/api/narration/question",
            json={"episode_id": episode["episode_id"], "rank": 1},
        )
        narration_payload = narration_response.get_json()
        narration = narration_payload["narration"]

        self.assertEqual(episode_response.status_code, 200)
        self.assertEqual(narration_response.status_code, 200)
        self.assertIn("Question 1", narration)
        self.assertIn("short version", narration)
        self.assertLess(len(narration), 900)
        self.assertTrue(narration_payload["audio_url"].endswith("-opening.wav"))
        audio_response = self.client.get(narration_payload["audio_url"])
        self.assertEqual(audio_response.status_code, 200)
        self.assertEqual(audio_response.mimetype, "audio/wav")
        self.assertTrue(audio_response.data.startswith(b"RIFF"))
        audio_response.close()

        saved = json.loads(self.narration_file.read_text(encoding="utf-8"))
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["episode_id"], episode["episode_id"])
        self.assertTrue(saved[0]["episode_day_time"])
        self.assertEqual(saved[0]["claude_model"], "haiku")
        self.assertEqual(saved[0]["codex_model"], "gpt-test")
        self.assertEqual(
            saved[0]["narrator_voice"],
            DEFAULT_NARRATOR_VOICE,
        )
        self.assertEqual(saved[0]["questions"][0]["rank"], 1)
        self.assertEqual(
            saved[0]["questions"][0]["question_narration"],
            narration,
        )
        self.assertEqual(
            saved[0]["questions"][0]["question_audio_url"],
            narration_payload["audio_url"],
        )
        self.assertIsNone(saved[0]["questions"][0]["result_narration"])

    def test_checkpoint_restores_next_round_scores_and_prizes(self):
        self.narration_file.write_text(
            json.dumps(
                [
                    {
                        "episode_id": "checkpoint-episode",
                        "episode_day_time": "2026-07-28T12:59:16.666-04:00",
                        "claude_model": "haiku",
                        "codex_model": "gpt-5.3-codex-spark",
                        "episode_completed_at": None,
                        "questions": [
                            {
                                "rank": 1,
                                "winner": "codex",
                                "narration_completed_at":
                                    "2026-07-28T13:01:00.000-04:00",
                            },
                            {
                                "rank": 2,
                                "winner": None,
                                "narration_completed_at": None,
                            },
                        ],
                    }
                ]
            ),
            encoding="utf-8",
        )

        response = self.client.get("/api/game/checkpoint")
        checkpoint = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(checkpoint["active"])
        self.assertEqual(checkpoint["episode_id"], "checkpoint-episode")
        self.assertEqual(checkpoint["next_rank"], 2)
        self.assertEqual(checkpoint["completed_rounds"], [
            {"rank": 1, "winner": "codex"}
        ])
        self.assertEqual(checkpoint["scores"], {"claude": 0, "codex": 1})
        self.assertEqual(checkpoint["winnings"], {"claude": 0, "codex": 500})
        self.assertEqual(
            checkpoint["prize_wins"],
            {"claude": [], "codex": [500]},
        )
        self.assertEqual(checkpoint["claude_model"], "haiku")
        self.assertEqual(
            checkpoint["codex_model"],
            "gpt-5.3-codex-spark",
        )

    def test_legacy_incomplete_final_round_is_invalidated_and_pruned(self):
        completed_questions = [
            {
                "rank": rank,
                "winner": "codex",
                "narration_completed_at":
                    f"2026-07-28T13:{rank:02d}:00.000-04:00",
            }
            for rank in range(1, 10)
        ]
        completed_questions.append(
            {
                "rank": 10,
                "question": QUESTIONS[9]["question"],
                "winner": "codex",
                "narration_completed_at":
                    "2026-07-28T14:00:00.000-04:00",
            }
        )
        self.narration_file.write_text(
            json.dumps(
                [
                    {
                        "episode_id": "legacy-incomplete-final",
                        "episode_completed_at":
                            "2026-07-28T14:00:01.000-04:00",
                        "questions": completed_questions,
                    }
                ]
            ),
            encoding="utf-8",
        )
        self.history_file.write_text(
            json.dumps(
                [
                    {
                        "question": QUESTIONS[9]["question"],
                        "expected_answer":
                            QUESTIONS[9]["ground_truth"]["answer"],
                        "claude_code_answer": "",
                        "codex_answer": "C",
                    }
                ]
            ),
            encoding="utf-8",
        )

        checkpoint = self.client.get("/api/game/checkpoint").get_json()

        self.assertTrue(checkpoint["active"])
        self.assertFalse(checkpoint["episode_completed"])
        self.assertEqual(checkpoint["next_rank"], 10)
        self.assertEqual(len(checkpoint["completed_rounds"]), 9)
        self.assertEqual(
            json.loads(self.history_file.read_text(encoding="utf-8")),
            [],
        )
        with (
            patch(
                "app.run_claude_with_trace",
                return_value=ProviderResponse("C"),
            ) as run_claude,
            patch(
                "app.run_codex_with_trace",
                return_value=ProviderResponse("C"),
            ) as run_codex,
            patch(
                "app._complete_question_narration",
                return_value="/api/narration/audio/checkpoint/result.wav",
            ),
        ):
            response = self.client.post(
                "/api/game/round",
                json={
                    "rank": 10,
                    "episode_id": "legacy-incomplete-final",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["round_complete"])
        run_claude.assert_called_once()
        run_codex.assert_called_once()

    def test_checkpoint_does_not_revive_an_older_unfinished_episode(self):
        self.narration_file.write_text(
            json.dumps(
                [
                    {
                        "episode_id": "older-unfinished",
                        "episode_completed_at": None,
                        "questions": [],
                    },
                    {
                        "episode_id": "latest-complete",
                        "episode_completed_at":
                            "2026-07-28T14:00:00.000-04:00",
                        "questions": [],
                    },
                ]
            ),
            encoding="utf-8",
        )

        response = self.client.get("/api/game/checkpoint")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"active": False})

    def test_completed_model_pair_restores_saved_final_instead_of_new_game(self):
        completed_questions = [
            {
                "rank": rank,
                "winner": "codex",
                "narration_completed_at":
                    f"2026-07-28T13:{rank:02d}:00.000-04:00",
            }
            for rank in range(1, 11)
        ]
        self.narration_file.write_text(
            json.dumps(
                [
                    {
                        "episode_id": "completed-model-pair",
                        "episode_day_time": "2026-07-28T12:00:00.000-04:00",
                        "claude_model": "haiku",
                        "codex_model": "gpt-5.3-codex-spark",
                        "episode_completed_at":
                            "2026-07-28T14:00:00.000-04:00",
                        "questions": completed_questions,
                    },
                    {
                        "episode_id": "accidental-restart",
                        "episode_day_time": "2026-07-28T15:00:00.000-04:00",
                        "claude_model": "haiku",
                        "codex_model": "gpt-5.3-codex-spark",
                        "episode_completed_at": None,
                        "questions": [
                            {
                                "rank": 1,
                                "winner": None,
                                "narration_completed_at": None,
                            }
                        ],
                    },
                ]
            ),
            encoding="utf-8",
        )

        checkpoint = self.client.get("/api/game/checkpoint").get_json()
        episode = self.client.post(
            "/api/narration/episode",
            json={
                "claude_model": "haiku",
                "codex_model": "gpt-5.3-codex-spark",
            },
        ).get_json()

        self.assertTrue(checkpoint["active"])
        self.assertTrue(checkpoint["episode_completed"])
        self.assertEqual(checkpoint["episode_id"], "completed-model-pair")
        self.assertEqual(len(checkpoint["completed_rounds"]), 10)
        self.assertEqual(checkpoint["scores"], {"claude": 0, "codex": 10})
        self.assertTrue(episode["reused"])
        self.assertEqual(episode["episode_id"], "completed-model-pair")
        self.assertTrue(episode["checkpoint"]["episode_completed"])
        saved = json.loads(self.narration_file.read_text(encoding="utf-8"))
        self.assertEqual(len(saved), 2)

    @patch("app.run_codex_with_trace")
    @patch("app.run_claude_with_trace")
    def test_completed_checkpoint_round_cannot_run_twice(
        self,
        run_claude,
        run_codex,
    ):
        self.narration_file.write_text(
            json.dumps(
                [
                    {
                        "episode_id": "checkpoint-episode",
                        "episode_completed_at": None,
                        "questions": [
                            {
                                "rank": 1,
                                "winner": "claude",
                                "narration_completed_at":
                                    "2026-07-28T13:01:00.000-04:00",
                            }
                        ],
                    }
                ]
            ),
            encoding="utf-8",
        )

        response = self.client.post(
            "/api/game/round",
            json={"rank": 1, "episode_id": "checkpoint-episode"},
        )

        payload = response.get_json()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(payload["code"], "round_already_complete")
        self.assertIn("already complete", payload["error"])
        self.assertTrue(payload["checkpoint"]["active"])
        self.assertEqual(payload["checkpoint"]["episode_id"], "checkpoint-episode")
        self.assertEqual(payload["checkpoint"]["next_rank"], 2)

        stream_response = self.client.post(
            "/api/game/round/stream",
            json={"rank": 1, "episode_id": "checkpoint-episode"},
        )
        stream_payload = stream_response.get_json()
        self.assertEqual(stream_response.status_code, 409)
        self.assertEqual(stream_payload["code"], "round_already_complete")
        self.assertEqual(stream_payload["checkpoint"]["next_rank"], 2)
        run_claude.assert_not_called()
        run_codex.assert_not_called()

    @patch(
        "app._generate_narration_audio",
        return_value="/api/narration/audio/checkpoint/result.wav",
    )
    @patch("app.run_codex_with_trace", return_value=ProviderResponse("B"))
    @patch("app.run_claude_with_trace", return_value=ProviderResponse("B"))
    def test_incomplete_legacy_checkpoint_reruns_both_contestants(
        self,
        run_claude,
        run_codex,
        _generate_audio,
    ):
        codex_result = {
            "provider": "codex",
            "name": "Codex",
            "answer": "B",
            "selected_label": "B",
            "correct": True,
            "latency_ms": 1200,
            "prompt_sent_at": "2026-07-28T18:00:00.000Z",
            "trace": None,
            "error": None,
            "saved_at": "2026-07-28T14:00:01.000-04:00",
        }
        self.narration_file.write_text(
            json.dumps(
                [
                    {
                        "episode_id": "partial-episode",
                        "episode_day_time": "2026-07-28T14:00:00.000-04:00",
                        "claude_model": "haiku",
                        "codex_model": "gpt-test",
                        "episode_completed_at": None,
                        "questions": [
                            {
                                "rank": 1,
                                "winner": None,
                                "narration_completed_at": None,
                                "contestant_results": {
                                    "codex": codex_result,
                                },
                            }
                        ],
                    }
                ]
            ),
            encoding="utf-8",
        )

        response = self.client.post(
            "/api/game/round",
            json={
                "rank": 1,
                "claude_model": "haiku",
                "codex_model": "gpt-test",
                "episode_id": "partial-episode",
            },
        )
        payload = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload["round_complete"])
        self.assertTrue(payload["fresh_inference"])
        run_codex.assert_called_once()
        run_claude.assert_called_once()
        saved = json.loads(self.narration_file.read_text(encoding="utf-8"))
        self.assertEqual(
            set(saved[0]["questions"][0]["contestant_results"]),
            {"claude", "codex"},
        )

    @patch(
        "app._complete_question_narration",
        return_value="/api/narration/audio/checkpoint/result.wav",
    )
    @patch("app.run_codex_with_trace", side_effect=RuntimeError("timed out"))
    @patch("app.run_claude_with_trace", return_value=ProviderResponse("B"))
    def test_incomplete_round_saves_neither_answer(
        self,
        run_claude,
        run_codex,
        _complete_narration,
    ):
        self.narration_file.write_text(
            json.dumps(
                [
                    {
                        "episode_id": "incomplete-episode",
                        "claude_model": "haiku",
                        "codex_model": "gpt-test",
                        "episode_completed_at": None,
                        "questions": [
                            {
                                "rank": 1,
                                "winner": None,
                                "narration_completed_at": None,
                                "contestant_results": {},
                            }
                        ],
                    }
                ]
            ),
            encoding="utf-8",
        )

        response = self.client.post(
            "/api/game/round",
            json={
                "rank": 1,
                "claude_model": "haiku",
                "codex_model": "gpt-test",
                "episode_id": "incomplete-episode",
            },
        )
        payload = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertFalse(payload["round_complete"])
        self.assertIsNone(payload["winner"])
        self.assertIsNone(payload["ground_truth"])
        run_claude.assert_called_once()
        run_codex.assert_called_once()
        _complete_narration.assert_not_called()
        saved = json.loads(self.narration_file.read_text(encoding="utf-8"))
        question = saved[0]["questions"][0]
        self.assertEqual(question["contestant_results"], {})
        self.assertIsNone(question["narration_completed_at"])
        self.assertFalse(self.history_file.exists())

    def test_extracts_only_codex_reasoning_summary(self):
        reasoning = type(
            "Reasoning",
            (),
            {
                "root": type(
                    "ReasoningRoot",
                    (),
                    {
                        "type": "reasoning",
                        "summary": ["Checked the formula.", "Verified the boundary case."],
                        "content": ["hidden internal reasoning"],
                    },
                )()
            },
        )()
        result = type("TurnResult", (), {"items": [reasoning]})()
        self.assertEqual(
            _codex_reasoning_summary(result),
            "Checked the formula. Verified the boundary case.",
        )

    @patch("app.run_codex_with_trace")
    @patch("app.run_claude_with_trace")
    def test_game_round_awards_fastest_correct_answer(
        self,
        run_claude,
        run_codex,
    ):
        def claude_answer(prompt, model):
            time.sleep(0.04)
            return ProviderResponse("4,6,7,8,10,11,12")

        def codex_answer(prompt, model):
            time.sleep(0.01)
            return ProviderResponse(
                "4,6,7,8,10,11,12",
                "Checked the candidate values against the required condition.",
            )

        run_claude.side_effect = claude_answer
        run_codex.side_effect = codex_answer
        response = self.client.post(
            "/api/game/round",
            json={
                "rank": 9,
                "claude_model": "haiku",
                "codex_model": "gpt-test",
            },
        )
        payload = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["winner"], "codex")
        self.assertTrue(payload["fresh_inference"])
        self.assertTrue(payload["results"]["claude"]["correct"])
        self.assertTrue(payload["results"]["codex"]["correct"])
        self.assertEqual(payload["results"]["claude"]["selected_label"], "A")
        self.assertEqual(payload["results"]["codex"]["selected_label"], "A")
        self.assertIsNone(payload["results"]["claude"]["trace"])
        self.assertIn("candidate values", payload["results"]["codex"]["trace"])
        self.assertGreater(
            payload["results"]["claude"]["latency_ms"],
            payload["results"]["codex"]["latency_ms"],
        )
        claude_prompt = run_claude.call_args.args[0]
        codex_prompt = run_codex.call_args.args[0]
        self.assertIn(
            "Claude Code, competing against Codex",
            claude_prompt,
        )
        self.assertIn(
            "Codex, competing against Claude Code",
            codex_prompt,
        )

        history = json.loads(self.history_file.read_text(encoding="utf-8"))
        self.assertEqual(len(history), 1)
        record = history[0]
        self.assertEqual(
            list(record),
            [
                "question",
                "expected_answer",
                "codex_answer",
                "claude_code_answer",
                "claude_seconds",
                "codex_seconds",
                "prompt_sent_at",
            ],
        )
        self.assertEqual(record["expected_answer"], "4,6,7,8,10,11,12")
        self.assertEqual(record["codex_answer"], "4,6,7,8,10,11,12")
        self.assertEqual(record["claude_code_answer"], "4,6,7,8,10,11,12")
        self.assertGreaterEqual(record["claude_seconds"], 0.04)
        self.assertGreaterEqual(record["codex_seconds"], 0.01)
        self.assertEqual(set(record["prompt_sent_at"]), {"claude_code", "codex"})
        self.assertTrue(record["prompt_sent_at"]["claude_code"].endswith("Z"))
        self.assertTrue(record["prompt_sent_at"]["codex"].endswith("Z"))

    @patch("app.run_codex_with_trace")
    @patch("app.run_claude_with_trace")
    def test_streaming_round_emits_each_result_before_final(
        self,
        run_claude,
        run_codex,
    ):
        def claude_answer(prompt, model):
            time.sleep(0.025)
            return ProviderResponse("C")

        def codex_answer(prompt, model):
            time.sleep(0.005)
            return ProviderResponse("C")

        run_claude.side_effect = claude_answer
        run_codex.side_effect = codex_answer
        episode = self.client.post(
            "/api/narration/episode",
            json={"claude_model": "haiku", "codex_model": "gpt-test"},
        ).get_json()
        self.client.post(
            "/api/narration/question",
            json={"episode_id": episode["episode_id"], "rank": 10},
        )
        response = self.client.post(
            "/api/game/round/stream",
            json={
                "rank": 10,
                "claude_model": "haiku",
                "codex_model": "gpt-test",
                "episode_id": episode["episode_id"],
                "claude_score": 2,
                "codex_score": 3,
            },
        )
        events = [
            json.loads(line)
            for line in response.get_data(as_text=True).splitlines()
            if line
        ]

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/x-ndjson")
        self.assertEqual(
            [event["type"] for event in events],
            ["contestant", "contestant", "final"],
        )
        self.assertEqual(events[0]["name"], "codex")
        self.assertEqual(events[1]["name"], "claude")
        self.assertEqual(events[2]["winner"], "codex")
        self.assertIn("Codex wins round 10", events[2]["narration"])
        self.assertIn("wins the episode", events[2]["narration"])
        self.assertTrue(
            events[2]["narration_audio_url"].endswith("-result.wav")
        )
        self.assertEqual(events[0]["result"]["selected_label"], "C")
        self.assertEqual(events[1]["result"]["selected_label"], "C")

        saved = json.loads(self.narration_file.read_text(encoding="utf-8"))
        question_record = saved[0]["questions"][0]
        self.assertEqual(question_record["winner"], "codex")
        self.assertEqual(
            question_record["result_narration"],
            events[2]["narration"],
        )
        self.assertEqual(
            question_record["result_audio_url"],
            events[2]["narration_audio_url"],
        )
        self.assertTrue(question_record["narration_completed_at"])
        self.assertTrue(saved[0]["episode_completed_at"])

    @patch(
        "app.run_codex_with_trace",
        return_value=ProviderResponse("wrong but quick"),
    )
    @patch(
        "app.run_claude_with_trace",
        return_value=ProviderResponse("4,6,7,8,10,11,12"),
    )
    def test_correctness_beats_speed(self, run_claude, run_codex):
        response = self.client.post("/api/game/round", json={"rank": 9})
        payload = response.get_json()
        self.assertEqual(payload["winner"], "claude")
        self.assertTrue(payload["results"]["claude"]["correct"])
        self.assertFalse(payload["results"]["codex"]["correct"])
