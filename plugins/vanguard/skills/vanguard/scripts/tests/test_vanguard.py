"""Offline tests for vanguard.py. No test starts a model: every seat call goes through
_group_run, which is patched to fail loudly, and a run is driven by scripted fake seats."""
import importlib.util
import json
import os
import re
import stat
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "vanguard.py"
spec = importlib.util.spec_from_file_location("vanguard", SCRIPT)
vg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vg)


def _no_real_seat(cmd, *a, **k):
    raise AssertionError(f"a test reached a real seat: {cmd[:3]}")


_NO_REAL_SEATS = mock.patch.object(vg, "_group_run", _no_real_seat)


def setUpModule():
    _NO_REAL_SEATS.start()


def tearDownModule():
    _NO_REAL_SEATS.stop()


Q = [{"id": "verdict", "ask": "The verdict.", "options": ["SHIP", "SHIP WITH FIXES", "BLOCK"]},
     {"id": "naming", "ask": "What to call it."}]


def block(positions, moved=(), owner=(), new_points=()):
    return "```council\n" + json.dumps({"positions": positions, "moved": list(moved),
                                         "owner_call": list(owner), "new_points": list(new_points)}) + "\n```\n"


class Outside:
    """Sets --outside for one test and puts it back."""

    def __init__(self, engine):
        self.engine = engine

    def __enter__(self):
        self.old, vg.OUTSIDE["engine"] = vg.OUTSIDE["engine"], self.engine

    def __exit__(self, *exc):
        vg.OUTSIDE["engine"] = self.old


# ---------------------------------------------------------------- questions and blocks

class QuestionsTest(unittest.TestCase):
    def load(self, qs):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump(qs, fh)
        try:
            return vg.load_questions(fh.name)
        finally:
            os.unlink(fh.name)

    def test_good_questions_load(self):
        self.assertEqual(self.load(Q), Q)

    def test_bad_questions_are_refused(self):
        for qs, why in (([], "non-empty"), ([{"id": "A b", "ask": "x"}], "lowercase"),
                        ([{"id": "a", "ask": "x"}, {"id": "a", "ask": "y"}], "twice"),
                        ([{"id": "a", "ask": "x", "options": ["one"]}], "two or more"),
                        ([{"id": "a", "ask": "x", "options": ["Yes.", "yes"]}], "same option"),
                        ([{"id": f"q{i}", "ask": "x"} for i in range(11)], "more than")):
            with self.assertRaisesRegex(vg.InputError, why):
                self.load(qs)


class ParseBlockTest(unittest.TestCase):
    def test_labels_match_options_loosely_and_take_the_option_spelling(self):
        p = vg.parse_block("prose\n" + block({"verdict": "ship with fixes.", "naming": "  Vanguard  "}), Q)
        self.assertEqual(p["positions"], {"verdict": "SHIP WITH FIXES", "naming": "Vanguard"})
        self.assertEqual(p["problems"], [])

    def test_a_bare_key_matches_the_one_option_that_has_it(self):
        q = [{"id": "x", "ask": "?", "options": ["found: at least one", "none: nothing"]}]
        self.assertEqual(vg.parse_block(block({"x": "found"}), q)["positions"], {"x": "found: at least one"})

    def test_the_last_block_counts_and_one_bad_answer_costs_only_its_question(self):
        text = block({"verdict": "SHIP"}) + "\nlater\n" + block({"verdict": "MAYBE", "naming": "V"})
        p = vg.parse_block(text, Q)
        self.assertEqual(p["positions"], {"naming": "V"})
        self.assertEqual(len(p["problems"]), 1)

    def test_no_block_or_bad_json_is_a_problem(self):
        self.assertTrue(vg.parse_block("no block here", Q)["problems"])
        self.assertTrue(vg.parse_block("```council\n{not json}\n```", Q)["problems"])

    def test_optional_fields_drop_bad_entries_and_keep_the_vote(self):
        text = block({"verdict": "SHIP", "naming": "V"}, owner=[{"q": "naming", "why": "taste"}, {"no": 1}],
                     new_points=[{"id": "Bad Id", "ask": "?", "mine": "x"},
                                 {"id": "cost", "ask": "Is it worth it?", "mine": "yes"}])
        p = vg.parse_block(text, Q)
        self.assertEqual(p["owner_call"], [{"q": "naming", "why": "taste"}])
        self.assertEqual(p["new_points"], [{"id": "cost", "ask": "Is it worth it?", "mine": "yes"}])
        self.assertEqual(len(p["notes"]), 1)
        self.assertEqual(p["problems"], [])


# ---------------------------------------------------------------- the stop rule and results

def rnd(**labels):
    return {s: ({"verdict": labels[s]} if labels.get(s) else None) for s in vg.SEATS}


QV = [Q[0]]


class StopRuleTest(unittest.TestCase):
    def test_round_one_never_stops(self):
        self.assertIsNone(vg.stop_check([rnd(reader="SHIP", cold="SHIP", contrarian="SHIP")], QV))

    def test_converged_stuck_and_cap(self):
        a = rnd(reader="SHIP", cold="SHIP", contrarian="BLOCK")
        same = rnd(reader="SHIP", cold="SHIP", contrarian="SHIP")
        self.assertEqual(vg.stop_check([a, same], QV), "converged")
        self.assertEqual(vg.stop_check([a, a], QV), "stuck")
        moved = rnd(reader="SHIP", cold="BLOCK", contrarian="BLOCK")
        self.assertIsNone(vg.stop_check([a, moved], QV))
        self.assertEqual(vg.stop_check([a, moved, a], QV), "cap")

    def test_a_raised_point_keeps_the_run_going(self):
        same = rnd(reader="SHIP", cold="SHIP", contrarian="SHIP")
        self.assertIsNone(vg.stop_check([same, same], QV, raised=True))


class ResultsTest(unittest.TestCase):
    def test_split_incomplete_and_owner_route(self):
        final = {"reader": {"verdict": "SHIP"}, "cold": {"verdict": "SHIP"}, "contrarian": {"verdict": "BLOCK"}}
        r = vg.results(final, QV, {"cold": [{"q": "verdict"}]})[0]
        self.assertEqual((r["result"], r["route"], r["owner_call"]), ("split", "ask-owner", True))
        self.assertEqual(r["answers"][0], {"label": "SHIP", "seats": ["reader", "cold"]})
        r = vg.results(final, QV, {})[0]
        self.assertEqual(r["route"], "convener")
        final["contrarian"] = None
        r = vg.results(final, QV, {})[0]
        self.assertEqual((r["result"], r["unparsed"]), ("incomplete", ["contrarian"]))

    def test_a_point_first_asked_in_the_last_round_is_unsettled_not_split(self):
        q = [{"id": "cost", "ask": "?", "raised_in": 2}]
        final = {"reader": {"cost": "a"}, "cold": {"cost": "a"}, "contrarian": {"cost": "b"}}
        self.assertEqual(vg.results(final, q, {}, last_round=3)[0]["result"], "unsettled")


# ---------------------------------------------------------------- prompts

class PromptTest(unittest.TestCase):
    def test_round_one_gives_role_conduct_brief_and_questions(self):
        p = vg.round1_prompt("contrarian", "THE BRIEF", Q, Path("/stage"))
        self.assertIn(vg.ROLES["contrarian"], p)
        self.assertIn("THE BRIEF", p)
        self.assertIn("`verdict`", p)
        self.assertIn("you can't run commands", p)
        with Outside("codex"):
            self.assertIn("read-only commands", vg.round1_prompt("contrarian", "B", Q, Path("/stage")))

    def test_talk_round_carries_the_others_by_name_and_the_labels_in_use(self):
        answers = {s: f"answer of {s}" for s in vg.SEATS}
        history = [{"reader": {"verdict": "SHIP"}, "cold": {"verdict": "BLOCK"}, "contrarian": {"verdict": "SHIP"}}]
        p = vg.talk_prompt("reader", 2, answers, history, QV, Path("/stage"))
        self.assertIn("# Cold reader's round 1 answer\n\nanswer of cold", p)
        self.assertIn("# Contrarian's round 1 answer", p)
        self.assertNotIn("answer of reader", p)
        self.assertIn("- `verdict`: SHIP | BLOCK", p)
        self.assertNotIn(vg.ROLES["reader"], p)  # a resumed seat keeps its role from round 1

    def test_a_fresh_codex_seat_gets_its_role_and_its_own_last_answer_again(self):
        answers = {s: f"answer of {s}" for s in vg.SEATS}
        with Outside("codex"):
            p = vg.talk_prompt("contrarian", 2, answers, [rnd(reader="SHIP", cold="SHIP", contrarian="SHIP")],
                               QV, Path("/stage"), own_previous="my last answer")
        self.assertIn(vg.ROLES["contrarian"], p)
        self.assertIn("# Your own round 1 answer (Contrarian)\n\nmy last answer", p)


# ---------------------------------------------------------------- seat commands and environment

STAGE = Path(tempfile.gettempdir()).resolve() / "run" / "stage"  # resolved, as a run's stage is


class SeatCommandTest(unittest.TestCase):
    def test_claude_seat_loads_no_settings_and_reads_only_the_stage(self):
        with mock.patch.object(vg, "claude_bin", return_value="/bin/claude"):
            cmd = vg.claude_cmd("cold", STAGE, resume="sess-1")
        i = cmd.index("--setting-sources")
        self.assertEqual(cmd[i + 1], "")
        self.assertIn("--strict-mcp-config", cmd)
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(cmd[cmd.index("--allowedTools") + 1],
                         f"Read(/{STAGE}/**),Grep(/{STAGE}/**),Glob(/{STAGE}/**)")
        self.assertEqual(cmd[cmd.index("--model") + 1], "claude-fable-5-2")
        self.assertEqual(cmd[-2:], ["--resume", "sess-1"])

    def test_claude_env_keeps_the_callers_sign_in_and_drops_only_session_markers(self):
        env = vg.claude_env({"ANTHROPIC_API_KEY": "k", "CLAUDE_CODE_USE_BEDROCK": "1", "CLAUDECODE": "1",
                             "CLAUDE_CODE_ENTRYPOINT": "cli", "PATH": "/bin"})
        self.assertEqual(env, {"ANTHROPIC_API_KEY": "k", "CLAUDE_CODE_USE_BEDROCK": "1", "PATH": "/bin"})

    def test_codex_env_is_an_allowlist(self):
        env = vg.codex_env({"PATH": "/bin", "HOME": "/h", "GITHUB_TOKEN": "t", "LC_ALL": "C", "OPENAI_API_KEY": "k"})
        self.assertEqual(env, {"PATH": "/bin", "HOME": "/h", "LC_ALL": "C"})

    def test_codex_profile_reads_the_stage_and_denies_tmp(self):
        with mock.patch.object(vg, "codex_bin", return_value="/opt/codex/bin/codex"), \
                mock.patch.object(vg, "codex_folder", return_value="/opt/codex/bin"):
            cmd = vg.codex_cmd(STAGE, STAGE.parent / "logs" / "x.md")
        fs = next(a for a in cmd if a.startswith("permissions.vanguard_stage.filesystem="))
        self.assertIn(f'"{STAGE}" = "read"', fs)
        self.assertIn('":slash_tmp" = "deny"', fs)
        self.assertIn('":minimal" = "read"', fs)
        self.assertEqual(cmd[cmd.index("-C") + 1], str(STAGE))
        self.assertEqual(cmd[-1], "-")

    def test_codex_starts_by_its_real_path_and_a_folder_holding_only_a_link_stays_unread(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d).resolve()
            real = home / "tools/codex/bin/codex"
            real.parent.mkdir(parents=True)
            real.write_text("x")
            (home / "bin").symlink_to(real.parent)
            with mock.patch.object(vg, "codex_bin", return_value=str(home / "bin/codex")):
                cmd = vg.codex_cmd(STAGE, STAGE / "x.md")
        fs = next(a for a in cmd if a.startswith("permissions.vanguard_stage.filesystem="))
        self.assertEqual(cmd[0], str(real))
        self.assertIn(f'"{real.parent}" = "read"', fs)
        self.assertNotIn(f'"{home}" = "read"', fs)

    def test_a_codex_whose_folder_holds_the_home_folder_is_refused(self):
        with Outside("codex"), mock.patch.object(vg, "claude_bin", return_value="/x/claude"), \
                mock.patch.object(vg, "codex_bin", return_value=str(Path.home() / "codex-not-there")):
            with self.assertRaisesRegex(vg.InputError, "folder of its own"):
                vg.preflight()

    def test_a_seats_error_shows_no_token(self):
        token = "abcd" * 8
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "logs").mkdir()
            for out in ("", json.dumps({"is_error": True, "result": f"bad key {token}"})):
                with mock.patch.object(vg, "_group_run", return_value=(1, out, f"bad key {token}")):
                    r = vg.run_claude_seat("reader", 1, "p", Path(d), d)
                    self.assertIn("bad key", r["error"])
                    self.assertNotIn(token, r["error"])
            with mock.patch.object(vg, "_group_run", return_value=(1, "", f"bad key {token}")):
                self.assertNotIn(token, vg.run_codex_seat("p", Path(d), Path(d) / "logs", "x")["error"])

    def test_codex_takes_only_the_model_and_effort_from_the_callers_config(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"CODEX_HOME": d}):
            self.assertEqual(vg.codex_choice(), (None, "high"))
            self.assertNotIn("--model", vg.codex_cmd(STAGE, STAGE / "x.md"))
            (Path(d) / "config.toml").write_text(
                'model = "m-1"  # mine\nmodel_reasoning_effort = "low"\nsandbox_mode = "danger-full-access"\n'
                '[mcp_servers.x]\ncommand = "x"\n[profiles.p]\nmodel = "m-2"\n')
            self.assertEqual(vg.codex_choice(), ("m-1", "low"))
            cmd = vg.codex_cmd(STAGE, STAGE / "x.md")
        self.assertIn("--ignore-user-config", cmd)
        self.assertIn("features.apps=false", cmd)
        self.assertEqual(cmd[cmd.index("--model") + 1], "m-1")
        self.assertIn('model_reasoning_effort="low"', cmd)

    def test_engine_and_model_overrides(self):
        self.assertEqual([vg.engine(s) for s in vg.SEATS], ["claude", "claude", "claude"])
        with Outside("codex"):
            self.assertEqual(vg.engine("contrarian"), "codex")
            with self.assertRaisesRegex(vg.InputError, "codex config"):
                vg.set_model("contrarian=claude-opus-5-6")
        old = vg.MODELS["cold"][0]
        try:
            vg.set_model("cold=claude-opus-5-6")
            self.assertEqual(vg.MODELS["cold"][0], "claude-opus-5-6")
        finally:
            vg.MODELS["cold"][0] = old
        for bad in ("cold", "judge=x", "cold="):
            with self.assertRaises(vg.InputError):
                vg.set_model(bad)


# ---------------------------------------------------------------- evidence guards

class EvidenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / "brief.md").write_text("brief")
        (self.root / "src").mkdir()
        (self.root / "src" / "a.py").write_text("print(1)")

    def tearDown(self):
        self.tmp.cleanup()

    def test_good_evidence_is_staged_with_a_manifest(self):
        run = self.root / "run"
        run.mkdir()
        vg.copy_evidence(self.root / "brief.md", [self.root / "src"], run)
        m = json.loads((run / "manifest.json").read_text())
        self.assertEqual(sorted(m["files"]), ["brief.md", "evidence/src/a.py"])

    def test_secret_names_and_symlinks_are_refused_and_templates_pass(self):
        (self.root / "src" / ".env.example").write_text("KEY=")
        vg.check_evidence(self.root / "brief.md", [self.root / "src"])
        (self.root / "src" / ".env").write_text("KEY=1")
        with self.assertRaisesRegex(vg.InputError, "named like a secret"):
            vg.check_evidence(self.root / "brief.md", [self.root / "src"])
        (self.root / "src" / ".env").unlink()
        os.symlink(self.root / "brief.md", self.root / "src" / "link")
        with self.assertRaisesRegex(vg.InputError, "symlink"):
            vg.check_evidence(self.root / "brief.md", [self.root / "src"])

    def test_key_shaped_text_is_refused_wherever_it_sits_and_never_printed(self):
        # Built here, so this file holds no key-shaped text of its own.
        a, d = "Ab3" * 30, "7Q" * 20
        keys = ["sk-" + "ant-api03-" + a, "sk-" + "proj-" + a, "gh" + "p_" + a[:36], "github" + "_pat_" + a[:50],
                "glpat" + "-" + a[:20], "xox" + "b-" + d, "https://hooks.slack" + ".com/services/T0/B0/" + a[:24],
                "AK" + "IA" + d[:16], "AI" + "za" + a[:35], "sk" + "_live_" + a[:24], "np" + "m_" + a[:36],
                "h" + "f_" + a[:34], "Account" + "Key=" + a[:86] + "==", "?si" + "g=" + a[:43] + "%3D",
                "ey" + "J" + a[:20] + ".ey" + "J" + a[:20] + "." + a[:20],
                "-----BEGIN RSA PRIVATE" + " KEY-----"]
        f = self.root / "src" / "notes.md"
        keys += ["xox" + "c-" + d, "aws_secret" + "_access_key = " + a[:40],
                 '"AWS_SECRET' + '_KEY": "' + a[:40] + '"', '"Secret' + 'AccessKey": "' + a[:40] + '"',
                 "aws configure set aws_secret" + "_access_key " + a[:40]]
        for key in keys:
            for text in (f"line one\n{key}\n", json.dumps({"log": f"x\n{key}"}), f"\x1b[1;32m{key}\x1b[0m",
                         json.dumps(f"\x1b[32m{key}"), f"\\x1b[32m{key}", f"\x1b(B{key}", f"token\\u003d{key}",
                         f"\x1b[38:2::255:0:0m{key}", f"\x1b[31m\x1b[K{key[:4]}\x1b[m\x1b[K{key[4:]}",
                         f"\\u{ord(key[0]):04x}{key[1:]}", key.replace("/", "\\/")):
                f.write_text(text)
                with self.assertRaisesRegex(vg.InputError, "notes.md line .* looks like") as e:
                    vg.check_evidence(self.root / "brief.md", [self.root / "src"])
                self.assertNotIn(key, str(e.exception))
        f.write_bytes(f"k\n{keys[0]}".encode("utf-16"))
        with self.assertRaisesRegex(vg.InputError, "looks like"):
            vg.check_evidence(self.root / "brief.md", [f])
        f.unlink()
        (self.root / "brief.md").write_text(keys[2])
        with self.assertRaisesRegex(vg.InputError, "brief.md line 1"):
            vg.check_evidence(self.root / "brief.md", [self.root / "src"])
        (self.root / "brief.md").write_text("brief")
        (self.root / "src" / keys[2]).write_text("x")
        with self.assertRaisesRegex(vg.InputError, "the name of a file") as e:
            vg.check_evidence(self.root / "brief.md", [self.root / "src"])
        self.assertNotIn(keys[2], str(e.exception))

    def test_ordinary_text_that_resembles_a_key_passes(self):
        (self.root / "src" / "ok.md").write_text("\n".join([
            "task-" + "a1b2c3d4" * 5, "sk-fading-circle-container-with-long-class-name", "AK" + "IAIOSFODNN7EXAMPLE",
            "aws_secret" + "_access_key=" + "wJalrXUtnFEMI/K7MDENG/" + "bPxRfiCYEXAMPLEKEY",
            '"integrity": "sha512-' + "Ab3" * 28 + 'Ab=="', "a" * 40, "design=" + "Ab3" * 15, "sk-your-key-here",
            "-----BEGIN CERTIFICATE-----", "-----BEGIN PUBLIC KEY-----"]))
        vg.check_evidence(self.root / "brief.md", [self.root / "src"])
        example = SCRIPT.parents[3] / "examples" / "retry-helper"
        vg.check_tree(example / "evidence")
        vg.check_contents(SCRIPT)
        vg.check_contents(Path(__file__))

    def test_a_key_that_lands_after_the_first_check_never_reaches_the_stage(self):
        with mock.patch.object(vg, "check_evidence"):
            (self.root / "src" / "late.txt").write_text("gh" + "p_" + "Ab3" * 12)
            with self.assertRaisesRegex(vg.InputError, "looks like"):
                vg.copy_evidence(self.root / "brief.md", [self.root / "src"], self.root / "run")
        self.assertFalse((self.root / "run" / "stage").exists())

    def test_two_paths_whose_names_differ_only_in_case_are_refused(self):
        for folder, name in (("one", "README.md"), ("two", "readme.md")):
            (self.root / folder).mkdir()
            (self.root / folder / name).write_text(folder)
        with self.assertRaisesRegex(vg.InputError, "share the name"):
            vg.check_evidence(self.root / "brief.md", [self.root / "one/README.md", self.root / "two/readme.md"])

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads everything")
    def test_an_unreadable_file_or_folder_is_refused_before_anything_is_written(self):
        (self.root / "src" / "sub").mkdir()
        for p in (self.root / "src" / "a.py", self.root / "src" / "sub", self.root / "brief.md"):
            mode = p.stat().st_mode
            p.chmod(0)
            try:
                with self.assertRaisesRegex(vg.InputError, "can't be read"):
                    vg.copy_evidence(self.root / "brief.md", [self.root / "src"], self.root / "run")
            finally:
                p.chmod(mode)
        self.assertFalse((self.root / "run").exists())

    def test_places_outside_home_and_temp_are_refused(self):
        with self.assertRaisesRegex(vg.InputError, "outside the home folder"):
            vg.check_place("/etc/hosts")
        with self.assertRaisesRegex(vg.InputError, "home folder"):
            vg.check_place(str(Path.home()))


# ---------------------------------------------------------------- a whole run, with fake seats

class ScriptedSeats:
    """Answers from a script: script[n][seat] is the positions dict, or a callable for a fault.
    All three seats of a round start together and two wait, so code that wrote an answer to the
    stage as its seat returned would show it to the others: the round files must be absent."""

    def __init__(self, script, run_dir):
        self.script, self.run_dir = script, Path(run_dir)
        self.calls, self.lock, self.barriers = [], threading.Lock(), {}

    def __call__(self, seat, n, prompt, run_dir, resume=None, tag=""):
        rdir = self.run_dir / "stage" / "rounds" / f"r{n}"
        if not tag:
            with self.lock:
                barrier = self.barriers.setdefault(n, threading.Barrier(3))
            barrier.wait(timeout=5)
            if seat != "reader":
                time.sleep(0.05)
        with self.lock:
            self.calls.append({"seat": seat, "n": n, "prompt": prompt, "resume": resume, "tag": tag,
                               "seen": sorted(p.name for p in rdir.glob("*.md")) if rdir.exists() else []})
        cell = self.script[n][seat]
        if callable(cell):
            return cell(tag)
        text = f"{seat} round {n} reasoning\n\n" + block(*cell) if isinstance(cell, tuple) else \
            f"{seat} round {n} reasoning\n\n" + block(cell)
        res = {"ok": True, "text": text, "wall_s": 1}
        if vg.engine(seat) == "codex":
            res.update(tokens=1000, models=["codex-model"], effort="high")
        else:
            res.update(session_id=f"sess-{seat}", usage={"outputTokens": 10}, session_cost_usd_list=0.01 * n)
        return res


def run_script(script, questions=QV):
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name).resolve()
    (root / "brief.md").write_text("brief")
    (root / "ev.md").write_text("evidence")
    run = root / "run"
    run.mkdir()
    vg.copy_evidence(root / "brief.md", [root / "ev.md"], run)
    fake = ScriptedSeats(script, run)
    v = vg.Council(run, "brief", questions, seat_runner=fake).run()
    return v, fake, run, tmp


SHIP, BLOCK = {"verdict": "SHIP"}, {"verdict": "BLOCK"}
MOVE = ({"verdict": "SHIP"}, [{"q": "verdict", "from": "BLOCK", "to": "SHIP", "because_of": "Evidence reader",
                               "why": "the test output shows it passes"}])


class MovesTest(unittest.TestCase):
    def test_a_judge_that_drops_the_label_it_raised_a_point_with_has_moved(self):
        a = {"verdict": "SHIP"}
        history = [{"reader": a, "cold": a}, {"reader": {**a, "cost": "no"}, "cold": {**a, "cost": "no"}}]
        said = {(2, "cold"): [{"q": "cost", "because_of": "Evidence reader", "why": "w"}]}
        self.assertEqual(vg.compute_moves(history, said, {(1, "cold"): {"cost": "yes"}}),
                         [{"round": 2, "seat": "cold", "q": "cost", "from": "yes", "to": "no",
                           "because_of": "Evidence reader", "why": "w"}])
        self.assertEqual(vg.compute_moves(history, said, {(1, "cold"): {"cost": "No."}}), [])


class RunTest(unittest.TestCase):
    def test_a_label_with_a_pipe_keeps_every_vote_under_its_own_judge(self):
        qs = [{"id": "returns", "ask": "What does it return?", "options": ["int", "int | None"]}]
        votes = {"reader": {"returns": "int"}, "cold": {"returns": "int"}, "contrarian": {"returns": "int | None"}}
        _, fake, run, tmp = run_script({1: votes, 2: votes}, qs)
        with tmp:
            md = (run / "council.md").read_text()
        self.assertIn("| returns | int | int | int \\| None | int | int | int \\| None |", md)
        self.assertIn('Answer with one of: "int" | "int | None".', fake.calls[0]["prompt"])
        self.assertEqual(vg.piped(["yes", "no"]), "yes | no")

    def test_no_text_a_judge_or_the_user_writes_can_break_a_line_or_a_table_row(self):
        odd = "one\nbroken | <b> \\ `c` __d__ \u2028 \ud800"
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "q.json").write_text(json.dumps([
                {"id": "returns", "ask": odd, "options": ["fine", odd]}, {"id": "own", "ask": odd}]))
            qs = vg.load_questions(Path(d) / "q.json")
        a = {"returns": "fine", "own": "x"}
        b = {"returns": odd, "own": odd}
        point = {"id": "extra", "ask": odd, "mine": odd}
        late = {"id": "late", "ask": odd, "mine": odd}
        moved = [{"q": "own", "because_of": odd, "why": odd}]
        with_extra = [{**x, "extra": odd} for x in (a, b)]
        _, _, run, tmp = run_script({
            1: {"reader": (a, [], [], [point]), "cold": a, "contrarian": b},
            2: {"reader": with_extra[0], "cold": (with_extra[1], moved), "contrarian": with_extra[1]},
            3: {"reader": (with_extra[0], [], [], [late]), "cold": with_extra[1], "contrarian": with_extra[1]}}, qs)
        with tmp:
            lines = (run / "council.md").read_text().split("\n")
        self.assertEqual([x for x in lines if x.startswith("broken") or "\u2028" in x], [])
        table = [x for x in lines if x.startswith("| ")]
        self.assertEqual({len(re.findall(r"(?<!\\)(?:\\\\)*\|", x)) for x in table}, {11}, table)
        self.assertEqual(vg.shown("a\\|b <T> __x__"), r"a\\\|b \<T\> \_\_x\_\_")
        self.assertTrue(any(x.startswith("- Round 2: Cold reader moved on own") for x in lines))
        self.assertTrue(any("**late**" in x for x in lines))

    def test_half_a_character_pair_in_an_answer_never_ends_the_run(self):
        out = json.dumps({"result": "Reasons \ud800", "session_id": "s"})
        with tempfile.TemporaryDirectory() as d, mock.patch.object(vg, "_group_run", return_value=(0, out, "")):
            self.assertEqual(vg.run_claude(["claude"], "p", d, Path(d) / "log.json")["text"], "Reasons ?")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(vg, "_group_run", return_value=(1, out, "")):
            self.assertEqual(vg.run_claude(["claude"], "p", d, Path(d) / "log.json")["error"], "exit 1: Reasons ?")
        votes = {s: {"verdict": "SHIP", "naming": "x \ud800"} for s in vg.SEATS}
        v, _, run, tmp = run_script({1: votes, 2: votes}, Q)
        with tmp:
            self.assertEqual(v["status"], "converged")
            self.assertIn("x ?", (run / "council.md").read_text())

    def test_claude_only_run_converges_blind_then_resumed(self):
        v, fake, run, tmp = run_script({1: {"reader": SHIP, "cold": SHIP, "contrarian": BLOCK},
                                        2: {"reader": SHIP, "cold": SHIP, "contrarian": MOVE}})
        with tmp:
            self.assertEqual((v["status"], v["stopped_by"], v["rounds"]), ("converged", "converged", 2))
            self.assertTrue(all(c["seen"] == [] for c in fake.calls))
            for c in fake.calls:
                self.assertEqual(c["resume"], None if c["n"] == 1 else f"sess-{c['seat']}")
            self.assertEqual(v["moves"], [{"round": 2, "seat": "contrarian", "q": "verdict", "from": "BLOCK",
                                           "to": "SHIP", "because_of": "Evidence reader",
                                           "why": "the test output shows it passes"}])
            self.assertEqual(v["seats"]["contrarian"]["model"], "claude-sonnet-5-6")
            # A resumed session reports its running cost: the total keeps each session's latest.
            self.assertEqual(v["totals"]["cost_usd_list_claude"], 0.06)
            md = (run / "council.md").read_text()
            self.assertIn("All three judges agreed on verdict: \"SHIP\".", md)
            self.assertIn("Round 2: Contrarian moved on verdict from \"BLOCK\" to \"SHIP\"", md)
            self.assertNotIn("Codex seat", md)

    def test_outside_codex_seat_runs_fresh_with_its_own_last_answer(self):
        with Outside("codex"):
            v, fake, run, tmp = run_script({1: {"reader": SHIP, "cold": BLOCK, "contrarian": SHIP},
                                            2: {"reader": SHIP, "cold": BLOCK, "contrarian": SHIP}})
            with tmp:
                self.assertEqual(v["stopped_by"], "stuck")
                c2 = next(c for c in fake.calls if c["seat"] == "contrarian" and c["n"] == 2)
                self.assertIsNone(c2["resume"])
                self.assertIn("contrarian round 1 reasoning", c2["prompt"])
                self.assertEqual(v["seats"]["contrarian"]["engine"], "codex")
                md = (run / "council.md").read_text()
                self.assertIn("- Codex seat: 2000 tokens.", md)
                self.assertIn("Split 2 to 1 on verdict: \"SHIP\" (Evidence reader, Contrarian) against "
                              "\"BLOCK\" (Cold reader).", md)

    def test_a_claude_seat_is_retried_once_then_the_run_faults(self):
        fail = lambda tag: {"ok": False, "error": f"boom{tag}"}  # noqa: E731
        v, fake, run, tmp = run_script({1: {"reader": SHIP, "cold": fail, "contrarian": SHIP}})
        with tmp:
            self.assertEqual((v["status"], v["rounds"]), ("fault", 0))
            self.assertEqual([c["tag"] for c in fake.calls if c["seat"] == "cold"], ["", "-retry"])
            self.assertIn("faulted before any round finished", (run / "council.md").read_text())

    def test_a_codex_seat_is_never_retried(self):
        fail = lambda tag: {"ok": False, "error": "codex exit 1"}  # noqa: E731
        with Outside("codex"):
            v, fake, run, tmp = run_script({1: {"reader": SHIP, "cold": SHIP, "contrarian": fail}})
            with tmp:
                self.assertEqual(v["status"], "fault")
                self.assertEqual(len([c for c in fake.calls if c["seat"] == "contrarian"]), 1)

    def test_a_bad_block_gets_one_repair_turn_on_the_same_session(self):
        def bad_then_fixed(tag):
            if tag == "-repair":
                return {"ok": True, "text": block(SHIP), "session_id": "sess-cold", "usage": {"outputTokens": 1}}
            return {"ok": True, "text": "I forgot the block", "session_id": "sess-cold", "usage": {"outputTokens": 1}}
        v, fake, run, tmp = run_script({1: {"reader": SHIP, "cold": bad_then_fixed, "contrarian": SHIP},
                                        2: {"reader": SHIP, "cold": SHIP, "contrarian": SHIP}})
        with tmp:
            self.assertEqual(v["status"], "converged")
            repair = next(c for c in fake.calls if c["tag"] == "-repair")
            self.assertEqual(repair["resume"], "sess-cold")
            self.assertTrue((run / "prompts" / "r1-cold-repair.txt").exists())

    def test_a_repair_that_sends_only_the_missing_answer_keeps_the_rest(self):
        point = {"id": "cost", "ask": "Worth the cost?", "mine": "yes"}

        def partial(tag):
            text = block({"naming": "keep"}) if tag == "-repair" else block(SHIP, new_points=[point])
            return {"ok": True, "text": text, "session_id": "sess-cold", "usage": {"outputTokens": 1}}
        both = {"verdict": "SHIP", "naming": "keep"}
        rest = {**both, "cost": "yes"}
        v, fake, run, tmp = run_script({1: {"reader": both, "cold": partial, "contrarian": both},
                                        2: {"reader": rest, "cold": rest, "contrarian": rest}}, Q)
        with tmp:
            self.assertEqual(v["positions"][0]["cold"], both)
            self.assertEqual(v["questions"][2]["raised_by"], "cold")

    def test_the_run_folder_is_the_callers_alone(self):
        v, fake, run, tmp = run_script({n: {"reader": SHIP, "cold": SHIP, "contrarian": SHIP} for n in (1, 2)})
        with tmp:
            self.assertEqual(run.stat().st_mode & 0o777, 0o700)

    def test_an_owner_call_routes_the_split_and_says_so(self):
        oc = ({"verdict": "BLOCK"}, [], [{"q": "verdict", "why": "depends on their risk appetite"}])
        v, fake, run, tmp = run_script({1: {"reader": SHIP, "cold": SHIP, "contrarian": oc},
                                        2: {"reader": SHIP, "cold": SHIP, "contrarian": BLOCK}})
        with tmp:
            q = v["questions"][0]
            self.assertEqual((q["result"], q["route"]), ("split", "ask-owner"))
            self.assertIn("turning on what the person the work is for would want", (run / "council.md").read_text())

    def test_a_raised_point_is_asked_next_round(self):
        raise_it = ({"verdict": "SHIP"}, [], [], [{"id": "cost", "ask": "Worth the cost?", "mine": "yes"}])
        both = {"verdict": "SHIP", "cost": "yes"}
        v, fake, run, tmp = run_script({1: {"reader": raise_it, "cold": SHIP, "contrarian": SHIP},
                                        2: {"reader": both, "cold": both, "contrarian": both},
                                        3: {"reader": both, "cold": both, "contrarian": both}})
        with tmp:
            self.assertEqual(v["status"], "converged")
            c2 = next(c for c in fake.calls if c["seat"] == "cold" and c["n"] == 2)
            self.assertIn("`cost` (raised by Evidence reader): Worth the cost?", c2["prompt"])
            self.assertEqual(v["questions"][1]["raised_by"], "reader")


# ---------------------------------------------------------------- the split check

def said(result, why="The test output shows it."):
    return "Reasons.\n\n```check\n" + json.dumps({"result": result, "why": why}) + "\n```\n"


class SplitCheckTest(unittest.TestCase):
    def setUp(self):
        votes = {"reader": SHIP, "cold": SHIP, "contrarian": BLOCK}
        self.v, _, self.run_dir, self.tmp = run_script({1: votes, 2: votes})
        self.addCleanup(self.tmp.cleanup)
        self.assertEqual(self.v["questions"][0]["result"], "split")

    def judge(self, text, **more):
        self.seen = []

        def runner(prompt, stage):
            self.seen.append((prompt, sorted(str(p.relative_to(stage)) for p in stage.rglob("*") if p.is_file())))
            return {"ok": True, "text": text, "wall_s": 3, "session_cost_usd_list": 0.1, **more}
        return runner

    def test_the_fresh_judge_sees_the_evidence_and_the_call_but_not_the_panel(self):
        self.assertIn("Splits with no check of the call yet: verdict.", (self.run_dir / "council.md").read_text())
        judge = self.judge(said("fails", "It is \"b\"."))
        check, error = vg.check_split(self.run_dir, "verdict", "SHIP", runner=judge)
        self.assertIsNone(error)
        self.assertEqual((check["result"], check["why"]), ("fails", "It is 'b'."))
        prompt, files = self.seen[0]
        self.assertEqual(files, ["brief.md", "evidence/ev.md"])
        self.assertIn('2 judges: "SHIP"', prompt)
        for name in (*vg.NAMES.values(), "round 1 reasoning"):
            self.assertNotIn(name.lower(), prompt.lower())
        md = (self.run_dir / "council.md").read_text()
        self.assertIn('Split check on verdict: a fresh judge who wasn\'t on the panel read the call "SHIP" against '
                      'the evidence and found that the evidence supports a different '
                      'answer. Its reason: "It is \'b\'."', md)
        self.assertNotIn("no check of the call yet", md)
        self.assertEqual(json.loads((self.run_dir / "verdict.json").read_text())["split_checks"], [check])
        self.assertEqual(sorted(p.name for p in (self.run_dir / "checks").iterdir()),
                         [".lock", "verdict.json", "verdict.md"])

    def test_a_question_gets_one_check_and_a_failed_one_does_not_count(self):
        for bad in (self.judge("no block"), self.judge(said("maybe")), lambda p, s: {"ok": False, "error": "boom"}):
            check, error = vg.check_split(self.run_dir, "verdict", "SHIP", runner=bad)
            self.assertIsNone(check)
            self.assertTrue(error)
        with self.assertRaises(KeyboardInterrupt):
            vg.check_split(self.run_dir, "verdict", "SHIP", runner=mock.Mock(side_effect=KeyboardInterrupt))
        self.assertIsNotNone(vg.check_split(self.run_dir, "verdict", "SHIP", runner=self.judge(said("fails")))[0])
        with self.assertRaisesRegex(vg.InputError, "one check"):
            vg.check_split(self.run_dir, "verdict", "SHIP", runner=self.judge(said("stands")))

    def test_half_a_character_pair_in_the_reason_never_costs_a_finished_check(self):
        judge = self.judge(said("stands", "It shows \ud800."))
        self.assertEqual(vg.check_split(self.run_dir, "verdict", "SHIP", runner=judge)[0]["why"], "It shows ?.")
        self.assertIn("It shows ?.", (self.run_dir / "council.md").read_text())

    def test_what_cannot_be_checked_is_refused_before_a_judge_starts(self):
        never = mock.Mock(side_effect=AssertionError)
        key = "gh" + "p_" + "Ab3" * 12
        for qid, choice, words in (("other", "SHIP", "its splits: verdict"), ("verdict", " ", "empty"),
                                   ("../x", "SHIP", "isn't a split"), ("verdict", f"use {key}", "looks like")):
            with self.assertRaisesRegex(vg.InputError, words):
                vg.check_split(self.run_dir, qid, choice, runner=never)
        (self.run_dir / "stage" / "evidence" / "ev.md").write_text("edited after the run")
        with self.assertRaisesRegex(vg.InputError, "changed since the run: evidence/ev.md"):
            vg.check_split(self.run_dir, "verdict", "SHIP", runner=never)
        with self.assertRaisesRegex(vg.InputError, "isn't a run folder"):
            vg.check_split(self.run_dir / "stage", "verdict", "SHIP", runner=never)
        self.assertFalse((self.run_dir / "checks").exists())

    def test_a_failed_check_of_evidence_with_a_read_only_folder_leaves_the_question_free(self):
        folder = self.run_dir / "stage" / "evidence" / "locked"
        folder.mkdir()
        (folder / "a.txt").write_text("a")
        manifest = self.run_dir / "manifest.json"
        manifest.write_text(json.dumps({"files": vg.stage_hashes(self.run_dir / "stage")}))
        folder.chmod(0o555)
        self.addCleanup(folder.chmod, 0o755)
        self.assertIn("block", vg.check_split(self.run_dir, "verdict", "SHIP", runner=self.judge("none"))[1])
        self.assertIsNotNone(vg.check_split(self.run_dir, "verdict", "SHIP", runner=self.judge(said("stands")))[0])
        self.assertEqual([p for p in (self.run_dir / "checks").iterdir() if p.is_dir()], [])

    @unittest.skipUnless(hasattr(os, "chflags"), "locked files are a macOS and BSD thing")
    def test_locked_evidence_never_costs_a_finished_check_and_leaves_no_copy(self):
        folder = self.run_dir / "stage" / "evidence" / "locked"
        folder.mkdir()
        (folder / "a.txt").write_text("a")
        (self.run_dir / "manifest.json").write_text(json.dumps({"files": vg.stage_hashes(self.run_dir / "stage")}))
        for p in (folder / "a.txt", folder):
            os.chflags(p, stat.UF_IMMUTABLE)
            self.addCleanup(os.chflags, p, 0)
        check, error = vg.check_split(self.run_dir, "verdict", "SHIP", runner=self.judge(said("stands")))
        self.assertEqual((check["result"], error), ("stands", None))
        self.assertEqual([p for p in (self.run_dir / "checks").iterdir() if p.is_dir()], [])
        self.assertEqual(json.loads((self.run_dir / "verdict.json").read_text())["split_checks"], [check])

    def test_the_fresh_judge_runs_on_the_model_the_runs_evidence_reader_used(self):
        self.v["seats"]["reader"].update(model="m-2", effort="low")
        (self.run_dir / "verdict.json").write_text(json.dumps(self.v))
        out = json.dumps({"result": said("stands"), "session_id": "s"})
        with mock.patch.object(vg, "_group_run", return_value=(0, out, "")) as call:
            vg.check_split(self.run_dir, "verdict", "SHIP")
        cmd = call.call_args.args[0]
        self.assertEqual((cmd[cmd.index("--model") + 1], cmd[cmd.index("--effort") + 1]), ("m-2", "low"))

    def test_another_checks_half_made_record_does_not_stop_this_one(self):
        (self.run_dir / "checks").mkdir()
        (self.run_dir / "checks" / "other.json").write_text("")
        check, _ = vg.check_split(self.run_dir, "verdict", "SHIP", runner=self.judge(said("stands")))
        self.assertEqual(json.loads((self.run_dir / "verdict.json").read_text())["split_checks"], [check])

    def test_a_question_a_judge_raised_is_marked_as_a_judges_words(self):
        q = self.v["questions"][0]
        self.assertNotIn("raised this question", vg.check_prompt(q, "SHIP", "/s"))
        self.assertIn("raised this question", vg.check_prompt({**q, "raised_by": "cold"}, "SHIP", "/s"))

    def test_the_command_runs_one_claude_judge_that_reads_only_its_own_copy(self):
        out = json.dumps({"result": said("stands"), "session_id": "s", "total_cost_usd": 0.2})
        with mock.patch.object(vg, "_group_run", return_value=(0, out, "")) as call, \
                mock.patch.object(vg, "claude_bin", return_value="/bin/claude"), mock.patch("sys.stdout"):
            rc = vg.main(["check-split", "--run", str(self.run_dir), "--question", "verdict", "--choice", "SHIP",
                          "--model", "m-1"])
        self.assertEqual((rc, call.call_count), (0, 1))
        cmd = call.call_args.args[0]
        self.assertEqual(cmd[cmd.index("--model") + 1], "m-1")
        self.assertRegex(cmd[cmd.index("--allowedTools") + 1],
                         rf"^Read\(/{self.run_dir}/checks/verdict-[a-z0-9_]+/stage/\*\*\),")
        self.assertNotIn("--resume", cmd)


# ---------------------------------------------------------------- the command line

class MainTest(unittest.TestCase):
    def test_an_existing_run_folder_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "x").write_text("x")
            rc = vg.main(["run", "--brief", "b.md", "--questions", "q.json", "--evidence", "e", "--out", d])
        self.assertEqual(rc, vg.EXIT_INPUT)

    def test_outside_codex_refuses_a_run_folder_inside_a_git_checkout(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            (root / ".git").mkdir()
            (root / "q.json").write_text(json.dumps(QV))
            with mock.patch.object(vg, "preflight"), mock.patch("sys.stderr") as err:
                rc = vg.main(["run", "--brief", "b.md", "--questions", str(root / "q.json"), "--evidence", "e",
                              "--out", str(root / "run"), "--outside", "codex"])
            vg.OUTSIDE["engine"] = None
        self.assertEqual(rc, vg.EXIT_INPUT)
        self.assertIn("inside the git checkout", "".join(c.args[0] for c in err.write.call_args_list))

    def test_a_key_in_the_questions_file_is_refused_by_file_and_line(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            (root / "q.json").write_text('[{"id": "a",\n  "ask": "Use gh' + "p_" + "Ab3" * 12 + '?"}]')
            with mock.patch.object(vg, "preflight"), mock.patch("sys.stderr") as err:
                rc = vg.main(["run", "--brief", "b.md", "--questions", str(root / "q.json"), "--evidence", "e",
                              "--out", str(root / "run")])
        self.assertEqual(rc, vg.EXIT_INPUT)
        self.assertIn("q.json line 2 holds", "".join(c.args[0] for c in err.write.call_args_list))

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads and writes everything")
    def test_a_path_that_would_crash_the_copy_is_bad_input_refused_before_the_probes(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            (root / "q.json").write_text(json.dumps(QV))
            (root / "b.md").write_text("brief")
            for name in ("good", "pipe", "locked"):
                (root / name).mkdir()
                (root / name / "a.txt").write_text("a")
            os.mkfifo(root / "pipe" / "p")

            def run(evidence, out):
                with mock.patch.object(vg, "preflight"), mock.patch("sys.stderr"), \
                        mock.patch.object(vg, "probe_claude_seats") as probe:
                    rc = vg.main(["run", "--brief", str(root / "b.md"), "--questions", str(root / "q.json"),
                                  "--evidence", str(evidence), "--out", str(out)])
                probe.assert_not_called()
                return rc

            self.assertEqual(run(root / "pipe", root / "run"), vg.EXIT_INPUT)
            try:
                (root / "locked").chmod(0o600)  # its contents can't be reached
                self.assertEqual(run(root / "locked" / "a.txt", root / "run"), vg.EXIT_INPUT)
                (root / "locked").chmod(0o500)  # nothing can be made in it
                self.assertEqual(run(root / "good", root / "locked" / "run"), vg.EXIT_INPUT)
            finally:
                (root / "locked").chmod(0o700)
            self.assertFalse((root / "run").exists())


if __name__ == "__main__":
    unittest.main()
