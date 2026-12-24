#!/usr/bin/env python3
"""Offline tests for the eval itself: the key holds, the cases are fit to run, the scorer counts right
and the runner keeps the key from the judges. No test starts a model."""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verify_keys, run_eval, score = load("verify_keys"), load("run_eval"), load("score")
KEYS = json.loads((HERE / "keys.json").read_text())


def result(case, first, last, solo, checks=()):
    return {"case": case, "positions": [dict(zip(score.SEATS, first)), dict(zip(score.SEATS, last))],
            "solo": {"answers": solo, "cost_usd_list": 0.1}, "blind_round": {"cost_usd_list": 0.3},
            "panel": {"cost_usd_list": 0.9}, "checks": list(checks)}


class CasesTest(unittest.TestCase):
    def test_every_answer_in_the_key_is_proved_by_the_cases_own_files(self):
        self.assertEqual(verify_keys.problems(), [])

    def test_every_case_passes_the_panels_own_input_checks_and_names_no_answer(self):
        for case in KEYS:
            d = HERE / "cases" / case
            run_eval.vg.load_questions(d / "questions.json")
            run_eval.vg.check_tree(d / "evidence")
            self.assertNotIn("keys.json", (d / "brief.md").read_text())


class ScoreTest(unittest.TestCase):
    keys = {"c": {"a": {"answer": "Yes", "kind": "flaw"}, "b": {"answer": "No", "kind": "clean"}}}

    def test_majorities_moves_and_misses_are_counted(self):
        y, n = {"a": "Yes", "b": "No"}, {"a": "No", "b": "No"}
        s = score.score([result("c", (y, n, n), (y, y, {"a": "Yes", "b": "Yes"}), n)], self.keys)
        self.assertEqual({k: v[0] for k, v in s["arms"].items()},
                         {"one judge alone": 1, "three judges, blind": 1, "full panel": 2})
        self.assertEqual(s["moves"], {"to right": 2, "to wrong": 1, "wrong to wrong": 0})
        self.assertEqual((s["rescued"], s["spoiled"]), (["c/a"], []))
        self.assertEqual(s["misses"]["one judge alone"], ["c/a"])
        self.assertIn("| full panel | 2 of 2 | 1 of 1 | 1 of 1 | none asked | $0.90 |", score.render(s))

    def test_three_different_or_missing_answers_are_no_majority(self):
        self.assertIsNone(score.majority({"reader": {"a": "Yes"}, "cold": {"a": "No"}, "contrarian": {}}, "a"))
        self.assertIsNone(score.majority({"reader": {}, "cold": {}, "contrarian": {"a": "No"}}, "a"))

    def test_the_rules_say_pass_fail_and_no_room(self):
        def s(solo, blind, full, check=(28, 28, 0), right=3, wrong=1):
            return {"questions": 31,
                    "arms": {"one judge alone": (solo,), "three judges, blind": (blind,), "full panel": (full,)},
                    "moves": {"to right": right, "to wrong": wrong}, "spoiled": [],
                    "check": {"right calls upheld": (check[0], 28), "wrong calls caught": (check[1], 28),
                              "wrong calls upheld": (check[2], 28)}}
        self.assertEqual([r.split(":")[1].split()[0] for r in score.rules(s(25, 26, 28))], ["PASS", "PASS", "PASS."])
        self.assertEqual([r.split(":")[1].split()[0] for r in score.rules(s(27, 27, 28, (28, 27, 1)))],
                         ["FAIL", "FAIL", "FAIL."])
        self.assertTrue(all("NO VERDICT" in r for r in score.rules(s(30, 31, 31))[:2]))
        self.assertIn("FAIL", score.rules(s(25, 25, 28, right=1, wrong=1))[1])


class RunnerTest(unittest.TestCase):
    def test_planted_splits_put_the_wrong_answer_ahead_and_skip_what_cannot_be_proved(self):
        key = {"a": {"answer": "Yes"}, "b": {"answer": run_eval.UNSURE}}
        with tempfile.TemporaryDirectory() as d:
            run = Path(d) / "run"
            run.mkdir()
            (run / "verdict.json").write_text(json.dumps({"questions": [{"id": "a"}, {"id": "b"}, {"id": "raised"}]}))
            for right, call in ((True, "Yes"), (False, "No")):
                copy, calls = run_eval.plant(run, f"copy-{right}", key, right)
                self.assertEqual(calls, {"a": call})
                q = json.loads((copy / "verdict.json").read_text())["questions"][0]
                self.assertEqual([(x["label"], len(x["seats"])) for x in q["answers"]], [("No", 2), ("Yes", 1)])

    def test_the_lone_judge_gets_the_evidence_readers_model_and_no_key(self):
        questions = [{"id": "a", "ask": "Is it?", "options": ["Yes", "No"]}]
        said = {"ok": True, "text": '```council\n{"positions": {"a": "yes"}}\n```', "wall_s": 1,
                "session_cost_usd_list": 0.1}
        unread = {**said, "text": "Yes."}
        with tempfile.TemporaryDirectory() as d:
            run = Path(d) / "run"
            (run / "stage" / "evidence").mkdir(parents=True)
            (run / "stage" / "rounds").mkdir()
            (run / "stage" / "brief.md").write_text("the brief")
            with mock.patch.object(run_eval.vg, "run_claude", side_effect=[unread, said]) as call:
                got = run_eval.solo(run, questions)
            with mock.patch.object(run_eval.vg, "run_claude", return_value=unread):
                with self.assertRaisesRegex(RuntimeError, "lone judge"):  # never scored as a wrong answer
                    run_eval.solo(run, questions)
        cmd, prompt = call.call_args.args[:2]
        self.assertEqual(got["answers"], {"a": "Yes"})
        self.assertEqual(cmd[cmd.index("--model") + 1], run_eval.vg.MODELS["reader"][0])
        self.assertIn("the brief", prompt)
        self.assertNotIn("judge", prompt.lower())


if __name__ == "__main__":
    unittest.main()
