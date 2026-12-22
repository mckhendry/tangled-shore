#!/usr/bin/env python3
"""The Vanguard: three judges read one brief blind, then talk, then return one verdict.

    vanguard.py run --brief <brief.md> --questions <questions.json> --evidence <path>... --out <run dir>
                    [--outside codex] [--model <seat>=<model id>]...

`run` copies the brief and the evidence into <run>/stage/ once (sha256 per file in
manifest.json), so every judge reads the same bytes in every round. Round 1 is blind and
parallel. From round 2 each judge reads the other two judges' last answers in full, answers
them by name, and may move. Every answer ends with a ```council block of positions, and a
judge may raise a new point there, which every judge answers from the next round on. After
each round from 2 on, the stop rule ends the run when every question has one label and no
point was raised (converged), when no judge changed a label and no point was raised (stuck),
or at round 3 (cap).

The three seats are roles: the evidence reader, the cold reader and the contrarian. Each is a
headless `claude -p` session on the caller's own login, started with no settings sources
(no CLAUDE.md, memory, hooks or plugins), no MCP servers, read-only tools scoped to the
stage, and an empty working folder of its own; it is resumed across rounds. With
`--outside codex` the contrarian seat runs on the codex CLI instead, a fresh read-only run
each round whose only readable folder is the stage.

`run` writes council.md, which opens with report lines: plain sentences built from the
verdict (report_lines) that a report to a person carries word for word.

Exit codes: 0 converged; 10 a split stands; 1 a runner fault; 2 bad input or missing setup.
"""
import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SEATS = ("reader", "cold", "contrarian")
NAMES = {"reader": "Evidence reader", "cold": "Cold reader", "contrarian": "Contrarian"}
# Each Claude seat's model and effort. --model overrides a model, for a plan that lacks one.
MODELS = {"reader": ["claude-opus-5-6", "high"], "cold": ["claude-fable-5-2", "high"],
          "contrarian": ["claude-sonnet-5-6", "high"]}
OUTSIDE = {"engine": None}  # "codex" when --outside codex puts the contrarian on the codex CLI
MAX_ROUNDS = 3
MAX_QUESTIONS = 10  # the brief's questions plus points raised; more is a sign the brief is too wide
TALK_WORDS = 600
CLAUDE_TIMEOUT_S = 1800
CODEX_TIMEOUT_S = 1800
TOOLS = ("Read", "Grep", "Glob")
# Only the parent session's markers are dropped. The caller's own sign-in and routing variables
# (an API key, a gateway URL, a cloud provider switch) pass through, so a seat signs in exactly
# the way the caller's own `claude` does.
DROPPED_ENV = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")
MAX_EVIDENCE_BYTES = 100 * 1024 * 1024
EXIT_OK, EXIT_FAULT, EXIT_INPUT, EXIT_SPLIT = 0, 1, 2, 10

ROLES = {
    "reader": (
        "You are the evidence reader. You check every claim the artifact makes against the files "
        "and ask \"does the evidence show this?\" You catch overclaims, numbers nothing backs, "
        "misquotes and steps that don't follow."),
    "cold": (
        "You are the cold reader. You read as the artifact's real reader would, with none of the "
        "author's context, and ask \"would they follow this, and is it what was asked for?\" You "
        "catch what was dropped or bent, hedges hardened into rules, and terms the reader hasn't seen."),
    "contrarian": (
        "You are the contrarian. Assume the artifact has a flaw that will make it fail, and hunt for "
        "it: what's wrong, what's missing, what breaks first. That stance governs how you read, not "
        "how you vote: when the hunt finds nothing the evidence shows, say so and vote on what you found."),
}

CONDUCT = (
    "How this panel works: three judges (the evidence reader, the cold reader and the contrarian) "
    "read the same brief and the same evidence. Round 1 is blind: no judge sees another's answer. "
    "In each later round every judge reads the other two judges' last answers in full and answers "
    "them by name. A recorded disagreement beats a quiet yes. Moving is allowed and never held "
    "against you, but a move needs a reason, and so does holding when another judge gave you one. "
    "Where two positions can be one plan, propose it and give it a label the others can adopt word "
    "for word. A disagreement about what the person the work is for would want, which neither their "
    "words nor the evidence settles, is named as exactly that and not argued. No judge edits the "
    "artifact or any file. Ground every claim in a file and line of the evidence, or in the command "
    "output the evidence holds. A problem you can trace through the evidence to a wrong result is a "
    "finding; one you reasoned to but can't show is a concern, and you label it as one.")

TOOLS_NOTE = {
    "claude": "You can read files and nothing else: you can't run commands, so rely on the command "
              "output the evidence holds.",
    "codex": "Your sandbox is read-only: you can read files and run read-only commands, and nothing "
             "that writes.",
}


def engine(seat):
    """Which CLI runs a seat: codex for the contrarian under --outside codex, else claude."""
    return "codex" if seat == "contrarian" and OUTSIDE["engine"] == "codex" else "claude"


def conduct(seat):
    return CONDUCT + " " + TOOLS_NOTE[engine(seat)]


BLOCK_RE = re.compile(r"```council[ \t]*\n(.*?)\n[ \t]*```", re.S)
ID_RE = re.compile(r"[a-z0-9][a-z0-9-]*")


class InputError(Exception):
    pass


# ---------------------------------------------------------------- questions and positions

def load_questions(path):
    try:
        qs = json.loads(Path(path).read_text())
    except (OSError, ValueError) as e:
        raise InputError(f"questions file {path}: {e}")
    if not isinstance(qs, list) or not qs:
        raise InputError("questions file must be a non-empty JSON list")
    if len(qs) > MAX_QUESTIONS:
        raise InputError(f"more than {MAX_QUESTIONS} questions; narrow the brief")
    seen = set()
    for q in qs:
        if not isinstance(q, dict) or not isinstance(q.get("id"), str) or not isinstance(q.get("ask"), str):
            raise InputError("every question needs a string id and a string ask")
        if not ID_RE.fullmatch(q["id"]):
            raise InputError(f"question id {q['id']!r}: use lowercase letters, digits and dashes")
        if q["id"] in seen:
            raise InputError(f"question id {q['id']!r} appears twice")
        seen.add(q["id"])
        opts = q.get("options")
        if opts is not None and (not isinstance(opts, list) or len(opts) < 2
                                 or not all(isinstance(o, str) and o.strip() for o in opts)):
            raise InputError(f"question {q['id']!r}: options, when given, are two or more strings")
        if opts is not None and len({norm(o) for o in opts}) < len(opts):  # one answer would match both
            raise InputError(f"question {q['id']!r}: two options are the same option once case, "
                             f"spacing and trailing punctuation are ignored")
    return qs


def norm(label):
    """A label's comparison key: case, spacing and trailing punctuation don't count, so
    "ship-later: after the audit." matches the option without the full stop."""
    return " ".join(str(label).split()).casefold().rstrip(" .,;:!?…")


def parse_block(text, questions):
    """The answer's last ```council block, checked against this round's questions.
    Returns a dict: positions (each question id that parsed to its label, an option's own
    spelling when the question has options; None when none parsed), moved, owner_call, new_points,
    problems (each question left unread, or why the block is: empty when all parsed) and notes (slips in
    the optional fields, which are dropped while the positions stand, so one bad new point
    never costs a judge, or a fresh codex seat with no repair turn, its whole vote)."""
    out = {"positions": None, "moved": [], "owner_call": [], "new_points": [], "problems": [], "notes": []}
    blocks = BLOCK_RE.findall(text or "")
    if not blocks:
        out["problems"] = ["no ```council block at the end of the answer"]
        return out
    try:
        data = json.loads(blocks[-1])
    except ValueError as e:
        out["problems"] = [f"the ```council block is not valid JSON: {e}"]
        return out
    if not isinstance(data, dict) or not isinstance(data.get("positions"), dict):
        out["problems"] = ["the ```council block needs a \"positions\" object"]
        return out
    problems, positions = [], {}
    given = data["positions"]
    for q in questions:
        label = given.get(q["id"])
        if not isinstance(label, str) or not label.strip():
            problems.append(f"no position for question {q['id']!r}")
            continue
        label = " ".join(label.split())
        if q.get("options"):
            match = [o for o in q["options"] if norm(o) == norm(label)]
            if not match:  # a bare key, "found" for "found: at least one ...", when one option has it
                match = [o for o in q["options"] if ":" in o and norm(o.split(":", 1)[0]) == norm(label)]
                match = match if len(match) == 1 else []
            if not match:
                problems.append(f"question {q['id']!r}: {label!r} is not one of {q['options']}")
                continue
            label = match[0]
        positions[q["id"]] = label
    notes = []
    known = {q["id"] for q in questions}
    extra = sorted(set(given) - known)
    if extra:
        notes.append(f"positions for questions not asked this round were dropped: {extra} "
                     f"(raise a new point under new_points instead)")
    lists = {}
    for key in ("moved", "owner_call", "new_points"):
        value = data.get(key) or []
        if not isinstance(value, list):
            notes.append(f"{key} must be a list, not {type(value).__name__}; dropped")
            value = []
        lists[key] = value
    out["moved"] = [m for m in lists["moved"] if isinstance(m, dict)]
    out["owner_call"] = [k for k in lists["owner_call"] if isinstance(k, dict) and k.get("q")]
    for p in lists["new_points"]:
        if (isinstance(p, dict) and isinstance(p.get("id"), str) and ID_RE.fullmatch(p["id"])
                and p["id"] not in known and isinstance(p.get("ask"), str) and p["ask"].strip()
                and isinstance(p.get("mine"), str) and p["mine"].strip()):
            out["new_points"].append({"id": p["id"], "ask": p["ask"].strip(), "mine": " ".join(p["mine"].split())})
        else:
            notes.append(f"a new point needs a new lowercase-dash id, an ask and your label (mine); dropped: {p!r}")
    out["problems"], out["notes"] = problems, notes
    if positions:  # a question left unread is that question's alone; the rest stand
        out["positions"] = positions
    return out


def merge_repair(first, fix, questions):
    """The repaired block laid over the first one: a judge that resends only what was missing keeps
    the votes and new points it already gave."""
    positions = {**(first["positions"] or {}), **(fix["positions"] or {})}
    out = {"positions": positions or None, "notes": first["notes"] + fix["notes"]}
    for key in ("moved", "owner_call", "new_points"):
        out[key] = fix[key] or first[key]
    complete = all(q["id"] in positions for q in questions)
    out["problems"] = [] if complete else fix["problems"]
    return out


def unanimous(round_positions, qid):
    labels = [p.get(qid) if p else None for p in round_positions.values()]
    return None not in labels and len({norm(x) for x in labels}) == 1


def stop_check(history, questions, raised=False):
    """None to go on, or why the run stops: converged, stuck or cap. history is a list of
    rounds, each {seat: positions or None}; questions are the last round's; raised is whether
    a judge raised a new point in the last round. Round 2 always runs."""
    n = len(history)
    if n < 2:
        return None
    last, prev = history[-1], history[-2]
    if not raised and all(unanimous(last, q["id"]) for q in questions):
        return "converged"
    changed = raised
    for q in questions:  # a split on a question first asked this round has had no talk round yet
        if not unanimous(last, q["id"]) and not any(p and q["id"] in p for p in prev.values()):
            changed = True
    for seat in last:
        a, b = last[seat], prev.get(seat)
        if a and b:
            for q in questions:  # a judge may have parsed on some questions only
                if q["id"] in a and q["id"] in b and norm(a[q["id"]]) != norm(b[q["id"]]):
                    changed = True
                elif q["id"] in a and q["id"] not in b and any(p and q["id"] in p for p in prev.values()):
                    changed = True  # it now answers a question it left unread last round
        elif a and not b:  # a judge that states positions it didn't state before
            changed = True
    if n >= MAX_ROUNDS:
        return "cap"
    if not changed:
        return "stuck"
    return None


def labels_in_use(history, questions):
    out = {}
    for q in questions:
        seen = {}
        for rnd in history:
            for p in rnd.values():
                if p and q["id"] in p and norm(p[q["id"]]) not in seen:
                    seen[norm(p[q["id"]])] = p[q["id"]]
        out[q["id"]] = list(seen.values())
    return out


def compute_moves(history, blocks_moved, raised=None):
    """Every label change between consecutive rounds, with the judge's own stated reason when
    its block names the same question. The change is computed; only the reason is quoted.
    raised maps (round, seat) to the labels that seat gave the points it raised that round: its
    position on them until it answers them as questions."""
    moves = []
    for n in range(1, len(history)):
        for seat, now in history[n].items():
            before = history[n - 1].get(seat)
            if not (now and before):
                continue
            before = {**(raised or {}).get((n, seat), {}), **before}
            for qid in now:
                if qid in before and norm(now[qid]) != norm(before[qid]):
                    said = next((m for m in blocks_moved.get((n + 1, seat), []) if m.get("q") == qid), {})
                    moves.append({"round": n + 1, "seat": seat, "q": qid, "from": before[qid], "to": now[qid],
                                  "because_of": said.get("because_of"), "why": said.get("why")})
    return moves


def results(final, questions, owner, last_round=None):
    """One row per question. A judge whose block didn't parse gives no answer: it is listed in
    `unparsed`, and a question the parsed judges agree on is `incomplete`, not a split, so a
    format slip never reads as a competing answer. A raised point first asked in the last round
    that still splits is `unsettled`: the judges answered it once, blind to each other, with no
    talk round, so it isn't a split that survived talk. `owner` holds every round's owner_call,
    so a flag raised in round 2 still routes a round-3 split to the person the work is for."""
    out = []
    for q in questions:
        groups, unparsed = {}, []
        for seat in SEATS:
            p = final.get(seat)
            if not p or q["id"] not in p:  # its block, or just this answer, didn't parse
                unparsed.append(seat)
                continue
            groups.setdefault(norm(p[q["id"]]), {"label": p[q["id"]], "seats": []})["seats"].append(seat)
        answers = sorted(groups.values(), key=lambda g: (-len(g["seats"]), g["label"]))
        result = "split" if len(answers) > 1 else ("incomplete" if unparsed or not answers else "unanimous")
        if result == "split" and q.get("raised_in") is not None and last_round == q["raised_in"] + 1:
            result = "unsettled"
        oc = any(k.get("q") == q["id"] for ks in owner.values() for k in ks)
        route = "none" if result == "unanimous" else ("ask-owner" if oc else "convener")
        out.append({"id": q["id"], "ask": q["ask"], "raised_by": q.get("raised_by"), "result": result,
                    "answers": answers, "unparsed": unparsed, "owner_call": oc, "route": route})
    return out


# ---------------------------------------------------------------- prompts

def block_instructions(questions, n):
    names = ", ".join(NAMES[s] for s in SEATS)
    lines = ["End your answer with exactly one fenced block, tagged council, holding JSON:",
             "",
             "```council",
             '{"positions": {"<question id>": "<your label>", ...},',
             ' "moved": [{"q": "<question id>", "from": "<label>", "to": "<label>", '
             f'"because_of": "<{names}, or evidence>", "why": "<one line>"}}],',
             ' "owner_call": [{"q": "<question id>", "why": "<one line>"}],',
             ' "new_points": [{"id": "<new-lowercase-id>", "ask": "<the question, one line>", '
             '"mine": "<your label>"}]}',
             "```",
             "",
             "Give a position for every question below and for no other. `moved` lists only the "
             "questions where you changed your label since your last round. `owner_call` lists only "
             "questions where the split turns on what the person the work is for would want, which "
             "neither their words nor the evidence settles. `new_points` raises a decision the "
             "questions below miss, where you expect a judge to disagree; every judge answers it "
             f"from the next round on. Raise few: at most {MAX_QUESTIONS} questions in all.",
             "",
             f"The questions (round {n}):"]
    for q in questions:
        opts = f" Answer with one of: {' | '.join(q['options'])}." if q.get("options") else \
            " Answer with a short label (a few words) of your own."
        lines.append(f"- `{q['id']}`: {q['ask']}{opts}")
    return "\n".join(lines)


def round1_prompt(seat, brief_text, questions, stage):
    parts = [ROLES[seat], conduct(seat),
             f"This is round 1, blind. Answer before seeing any other judge. Everything you may "
             f"read is under {stage}: the brief is brief.md and the evidence is under evidence/. "
             f"A path the brief names is under evidence/.",
             "# The brief", brief_text.strip(), "# Your positions", block_instructions(questions, 1)]
    return "\n\n".join(parts) + "\n"


def talk_prompt(seat, n, answers, history, questions, stage, own_previous=None, raised=()):
    others = [s for s in SEATS if s != seat]
    labels = labels_in_use(history, questions)
    parts = []
    if engine(seat) == "codex":  # a fresh run: it gets its role, the rules and its own last answer again
        parts += [ROLES[seat], conduct(seat),
                  f"Everything you may read is under {stage}: the brief is brief.md, the evidence "
                  f"is under evidence/ and earlier rounds are under rounds/."]
    parts.append(f"This is round {n} of at most {MAX_ROUNDS}. Round {n - 1}'s answers from the other "
                 f"two judges are below, in full.")
    if own_previous is not None:
        parts += [f"# Your own round {n - 1} answer ({NAMES[seat]})", own_previous.strip()]
    for o in others:
        parts += [f"# {NAMES[o]}'s round {n - 1} answer", answers[o].strip()]
    if raised:
        parts.append("New points raised last round, which every judge now answers:\n" + "\n".join(
            f"- `{p['id']}` (raised by {NAMES[p['raised_by']]}): {p['ask']}" for p in raised))
    parts.append(
        "# What to write\n\n"
        + "\n".join(f"## To {NAMES[o]}\nWhere you agree; where you don't, and why, grounded in a "
                    f"file or the source's own words; and what you take from it." for o in others)
        + "\n\n## Your position now\nFor each question: your label, and whether you moved. If you "
        "moved, say from what, to what, because of which judge or which evidence, and why. If you "
        "hold against a judge who gave you a reason, say what would move you. If two positions can "
        f"be one plan, propose it under a label the others can adopt word for word.\n\nKeep it under "
        f"about {TALK_WORDS} words, the block aside.")
    # Two judges with the same plan can each adopt the other's label and swap, so an agreement
    # still reads as a split. One order everyone reads, where the first-listed label wins, ends that.
    parts.append("Labels in use so far, oldest first. If your position is the same plan as a label "
                 "here, use that label word for word. When two or more labels here name your plan, "
                 "use the one listed first, even if another is yours: every judge follows this rule, "
                 "so you all land on the same words.\n"
                 + "\n".join(f"- `{q['id']}`: " + (" | ".join(labels[q["id"]]) or "(new this round)")
                             for q in questions))
    parts.append(block_instructions(questions, n))
    return "\n\n".join(parts) + "\n"


def repair_prompt(problems, questions, n):
    return ("Your answer's council block didn't pass the check:\n"
            + "\n".join(f"- {p}" for p in problems)
            + "\n\nReply with only the corrected ```council block, nothing else.\n\n"
            + block_instructions(questions, n) + "\n")


# ---------------------------------------------------------------- seat runners

def claude_env(base=None):
    env = dict(os.environ if base is None else base)
    for k in DROPPED_ENV:
        env.pop(k, None)
    return env


# What a codex seat gets of the caller's environment: an allowlist, not the whole thing. It runs
# read-only commands on evidence that may carry instructions, and an `env` it was talked into
# must show no token of the caller's. codex finds its own login under HOME (or CODEX_HOME).
CODEX_ENV_KEEP = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "TMPDIR", "TERM", "CODEX_HOME")


def codex_env(base=None):
    base = os.environ if base is None else base
    return {k: v for k, v in base.items() if k in CODEX_ENV_KEEP or k.startswith("LC_")}


def claude_bin():
    return shutil.which("claude")


def codex_bin():
    return shutil.which("codex")


def claude_cmd(seat, stage, resume=None):
    """The seat's command line. `--setting-sources ""` loads no user, project or local settings,
    so no CLAUDE.md, memory, hook or plugin reaches the seat; dontAsk refuses every tool call no
    allow rule covers, and the allow rules cover reads under the stage only."""
    model, effort = MODELS[seat]
    allowed = ",".join(f"{t}(/{Path(stage).resolve()}/**)" for t in TOOLS)
    cmd = [claude_bin() or "claude", "-p", "--model", model, "--effort", effort, "--setting-sources", "",
           "--tools", ",".join(TOOLS), "--allowedTools", allowed, "--permission-mode", "dontAsk",
           "--strict-mcp-config", "--output-format", "json"]
    if resume:
        cmd += ["--resume", resume]
    return cmd


def codex_folder():
    """The one folder codex must read to start: it re-executes itself inside its sandbox. Its real
    folder, with codex started by its real path, so no folder that only holds a symlink to it (a
    home folder, say) becomes readable."""
    return Path(os.path.realpath(codex_bin() or "codex")).parent


CODEX_PROFILE = "vanguard_stage"


def codex_choice():
    """The model (None for codex's default) and effort the caller's codex config names at its top
    level. The run loads nothing else of that config, so its MCP servers never start in the seat."""
    try:
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        text = (home / "config.toml").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        text = ""
    top = re.split(r"^[ \t]*\[", text, maxsplit=1, flags=re.M)[0]
    named = dict(re.findall(r"^[ \t]*(model|model_reasoning_effort)[ \t]*=[ \t]*[\"']([^\"'\n]+)[\"']", top, re.M))
    return named.get("model"), named.get("model_reasoning_effort", "high")


def codex_cmd(stage, final):
    """A read-only codex run whose filesystem profile reads the system minimum, the stage and the
    codex install, and denies /tmp. --ignore-user-config keeps the caller's MCP servers and other
    settings out; only the model and effort are carried over (codex_choice). features.apps=false
    keeps out the connectors of the caller's ChatGPT account, which no config file lists."""
    exe = os.path.realpath(codex_bin() or "codex")
    model, effort = codex_choice()
    roots = ", ".join(f"{json.dumps(str(p), ensure_ascii=False)} = \"read\""
                      for p in (Path(stage).resolve(), codex_folder()))
    reads = f'{{":minimal" = "read", {roots}, ":slash_tmp" = "deny"}}'
    return [exe, "exec", "--ignore-user-config", *(["--model", model] if model else []),
            "-c", f"model_reasoning_effort={json.dumps(effort)}",
            "-c", "features.apps=false",
            "-c", f'default_permissions="{CODEX_PROFILE}"',
            "-c", f"permissions.{CODEX_PROFILE}.filesystem={reads}",
            "-c", 'shell_environment_policy.inherit="core"',
            "-c", "shell_environment_policy.ignore_default_excludes=false",
            "--skip-git-repo-check", "-C", str(Path(stage).resolve()), "-o", str(final), "-"]


LIVE_GROUPS = set()  # process groups of the seats now running, killed if vanguard.py is told to stop
STOP = threading.Event()  # set by the signal handler: no seat process starts after it


class Stopping(Exception):
    pass


def _kill_group(pgid):
    try:
        os.killpg(pgid, signal.SIGKILL)
    except OSError:  # already gone
        pass


def kill_live_groups(*_):
    """SIGTERM/SIGHUP/SIGINT handler: each seat runs in a session of its own, so a signal to
    vanguard.py's group doesn't reach it. Stop any new seat process first (a killed seat's
    retry would otherwise start one), then kill every live seat group, then exit."""
    STOP.set()
    for pgid in list(LIVE_GROUPS):
        _kill_group(pgid)
    for c in list(RUNNING):  # a run stopped mid-way says so, instead of reading "running" for ever
        if c.done:  # it finished and wrote its last record: leave that record alone
            continue
        try:
            c.fault, c.stopped_by = "stopped by a signal", "fault"
            c.write()
        except Exception:  # noqa: BLE001 — never let the record keep the process alive
            pass
    sys.exit(143)


RUNNING = []  # the Council whose run() is under way, for the signal handler


def _group_run(cmd, prompt, cwd, env, timeout):
    if STOP.is_set():
        raise Stopping("vanguard.py is stopping; no seat starts")
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            cwd=cwd, env=env, start_new_session=True)
    LIVE_GROUPS.add(proc.pid)
    if STOP.is_set():  # the stop came between the check above and the registration: this one too
        _kill_group(proc.pid)
    try:
        out, err = proc.communicate(prompt.encode(), timeout=timeout)
    except BaseException:
        _kill_group(proc.pid)
        proc.communicate()
        raise
    finally:
        LIVE_GROUPS.discard(proc.pid)
    return proc.returncode, out.decode(errors="replace"), err.decode(errors="replace")


def turn_usage(data):
    """This call's own tokens. `usage` is per call; `modelUsage` and `total_cost_usd` add up
    over a resumed session (observed: a resumed turn reported 436 output tokens in modelUsage,
    244 + 192, against 192 in usage)."""
    u = data.get("usage") or {}
    return {"inputTokens": u.get("input_tokens", 0), "outputTokens": u.get("output_tokens", 0),
            "cacheReadInputTokens": u.get("cache_read_input_tokens", 0),
            "cacheCreationInputTokens": u.get("cache_creation_input_tokens", 0)}


def run_claude_seat(seat, n, prompt, run_dir, cwd, resume=None, tag=""):
    """One claude -p turn, run in the seat's own empty folder (cwd), so no instruction file
    from an enclosing folder loads. Returns a seat result dict; ok False on a failure."""
    stage, logs = run_dir / "stage", run_dir / "logs"
    start = time.time()
    try:
        rc, out, err = _group_run(claude_cmd(seat, stage, resume), prompt, cwd, claude_env(), CLAUDE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"claude -p ran past {CLAUDE_TIMEOUT_S} s", "wall_s": CLAUDE_TIMEOUT_S}
    wall = round(time.time() - start)
    (logs / f"r{n}-{seat}{tag}.json").write_text(out)
    try:
        data = json.loads(out)
    except ValueError:
        return {"ok": False, "error": f"exit {rc}, no JSON on stdout; stderr: {redact(err[-500:])}", "wall_s": wall}
    if rc != 0 or data.get("is_error") or not isinstance(data.get("result"), str):
        return {"ok": False, "error": f"exit {rc}: {redact(str(data.get('result'))[:500])}", "wall_s": wall}
    if not data.get("session_id"):  # the talk rounds resume this session: without it the seat
        return {"ok": False, "error": "claude -p returned no session_id", "wall_s": wall}  # loses its role
    return {"ok": True, "text": data["result"], "session_id": data.get("session_id"), "wall_s": wall,
            "usage": turn_usage(data), "session_cost_usd_list": data.get("total_cost_usd"),
            "models": sorted((data.get("modelUsage") or {}).keys()),
            "denials": len(data.get("permission_denials") or [])}


def run_codex_seat(prompt, stage, logs, label):
    """One codex run. Never retried: a retry is a second full review on the same artifact. It runs
    in its own process group, so a timeout kills codex's children too."""
    final, log = logs / f"{label}.md", logs / f"{label}.log"
    start = time.time()
    try:
        rc, out, err = _group_run(codex_cmd(stage, final), prompt, None, codex_env(), CODEX_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"codex ran past {CODEX_TIMEOUT_S} s", "wall_s": CODEX_TIMEOUT_S}
    wall = round(time.time() - start)
    log.write_text(out + ("\n--- stderr ---\n" + err if err else ""))
    if rc != 0 or not final.is_file() or not final.read_text().strip():
        said = redact((err or out)[-600:])
        return {"ok": False, "error": f"codex exit {rc}, no final message: {said}", "wall_s": wall}
    text = log.read_text(errors="replace")
    tokens = re.findall(r"^tokens used\n([\d,]+)", text, re.M)
    model = re.search(r"^model: (\S+)", text, re.M)
    effort = re.search(r"^reasoning effort: (\S+)", text, re.M)
    return {"ok": True, "text": final.read_text(), "wall_s": wall,
            "tokens": int(tokens[-1].replace(",", "")) if tokens else None,
            "models": [model.group(1) if model else "unknown"], "effort": effort.group(1) if effort else None}


class RealSeats:
    """Runs the seats for real. Each Claude seat gets one empty folder for the whole run: its
    session is resumed from there, and no CLAUDE.md sits above it. close() removes them."""

    def __init__(self):
        self.cwds = {}

    def __call__(self, seat, n, prompt, run_dir, resume=None, tag=""):
        if engine(seat) == "codex":
            return run_codex_seat(prompt, run_dir / "stage", run_dir / "logs", f"r{n}-{seat}-codex")
        if seat not in self.cwds:
            self.cwds[seat] = tempfile.mkdtemp(prefix=f"vanguard-{seat}-")
        return run_claude_seat(seat, n, prompt, run_dir, self.cwds[seat], resume=resume, tag=tag)

    def close(self):
        for d in self.cwds.values():
            shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- setup checks

def preflight():
    """What a run needs before round 1: the claude command, and codex when --outside codex asks
    for it. Missing setup is exit 2, like bad input, and nothing is written."""
    missing = []
    if not claude_bin():
        missing.append("the claude command on PATH")
    if OUTSIDE["engine"] == "codex" and not codex_bin():
        missing.append("the codex command on PATH (asked for by --outside codex)")
    elif OUTSIDE["engine"] == "codex" and codex_folder() in (Path.home().resolve(), *Path.home().resolve().parents):
        missing.append(f"a codex in a folder of its own: its seat must read {codex_folder()}, "
                       "which is or holds your home folder")
    if missing:
        raise InputError("missing setup: " + "; ".join(missing))


PROBE_TIMEOUT_S = 180


def probe_claude_seat(seat):
    """One one-line, tool-less turn on the seat's model, with the seat's own binary, settings
    flags and environment. Returns None when it answers, else the error it gave."""
    model, _ = MODELS[seat]
    cmd = [claude_bin(), "-p", "--model", model, "--setting-sources", "", "--tools", "",
           "--strict-mcp-config", "--no-session-persistence", "--output-format", "json"]
    cwd = tempfile.mkdtemp(prefix=f"vanguard-probe-{seat}-")
    try:
        rc, out, err = _group_run(cmd, "Reply with the word OK.", cwd, claude_env(), PROBE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return f"no answer in {PROBE_TIMEOUT_S} s"
    except OSError as e:  # the binary can't start (a missing interpreter, say)
        return f"{cmd[0]} could not start: {e.strerror or e}"
    finally:
        shutil.rmtree(cwd, ignore_errors=True)
    try:
        data = json.loads(out)
    except ValueError:
        return f"exit {rc}, no JSON on stdout; stderr: {redact(err.strip()[-400:])}"
    if not isinstance(data, dict):
        return f"exit {rc}, stdout is not a JSON object"
    if rc != 0 or data.get("is_error"):
        return f"exit {rc}: {redact(str(data.get('result'))[:400])}"
    if not isinstance(data.get("result"), str) or not data["result"].strip():
        return f"exit {rc}, but no answer in its result"
    return None


TOKEN_SHAPED = re.compile(r"[A-Za-z0-9_-]{20,}")


def redact(text):
    """A child's error text with anything shaped like a token taken out, so no message or
    report carries a credential a child echoed."""
    return TOKEN_SHAPED.sub("[redacted]", text)


def probe_claude_seats():
    """Fails the run before round 1, loudly, when a Claude seat can't sign in or its model isn't
    on the caller's plan, naming the seat, the model and where sign-in was looked for."""
    seats = [s for s in SEATS if engine(s) == "claude"]
    with ThreadPoolExecutor(len(seats)) as pool:
        errors = dict(zip(seats, pool.map(probe_claude_seat, seats)))
    failed = {s: e for s, e in errors.items() if e}
    if not failed:
        return
    raise InputError(
        "a seat can't start, so no round started: "
        + "; ".join(f"{NAMES[s]} ({MODELS[s][0]}): {e}" for s, e in failed.items())
        + f". The seats run {claude_bin()} with --setting-sources \"\", so they sign in with your saved "
          "login or the sign-in variables in your shell, never a settings file (apiKeyHelper or an env "
          "block). If a model isn't on your plan, pick another with --model <seat>=<model id>.")


# ---------------------------------------------------------------- the evidence

# Names that never go to the seats, wherever they sit in an evidence tree: the evidence is sent
# to an outside model provider. A git archive extract holds none of them.
SECRET_NAMES = (".env", ".env.*", ".envrc", ".git", ".git-credentials", ".npmrc", ".netrc", ".pypirc",
                ".htpasswd", ".ssh", ".aws", ".gnupg", ".docker", ".kube", "id_rsa*", "id_ed25519*",
                "id_ecdsa*", "id_dsa*", "*.pem", "*.key", "*.p12", "*.pfx", "*.p8", "*.kdbx", "*.tfstate*",
                "credentials", "credentials.json", "credentials.y*ml", "credentials.toml", "credentials.ini",
                "credentials.csv", ".credentials*", "service-account*.json", "*.keychain*", "*.env", "secrets.json",
                "secrets.y*ml", "secrets.toml", "secrets.ini", "*.secret",
                "*.token", ".vault-token", ".bash_history", ".zsh_history", ".python_history",
                ".pgpass", ".my.cnf", ".dockercfg", "*.jks", "*.keystore", "*.tfvars", "*.gpg", "*.ovpn",
                "kubeconfig", ".terraformrc", "*.ppk")
# A denylist of names: it catches the usual places secrets live, and nothing reads contents.


def secret_named(name):
    """Whether a file or folder name looks like a secret, in any case (`.ENV`, `ID_RSA`). A
    template of one (`.env.example`) holds placeholders, not secrets."""
    low = name.lower()
    if low.endswith((".example", ".sample", ".template", ".dist")):
        return False
    return any(fnmatch.fnmatchcase(low, pat) for pat in SECRET_NAMES)


def check_place(raw):
    """A path may go to the seats only from inside the home folder, outside its dot-folders and
    ~/Library, or from the system temp folder, and never from under a secret-named folder
    (`repo/.git/config`) anywhere below that root."""
    home = Path.home().resolve()
    temps = {Path(tempfile.gettempdir()).resolve(), Path("/tmp").resolve()}
    rel = Path(raw).resolve()
    if home.is_relative_to(rel):
        raise InputError(f"{raw} holds the home folder, dot-folders and all; pass the folders you mean")
    if rel.is_relative_to(home):
        below = rel.relative_to(home).parts
        if below[0].startswith(".") or below[0].casefold() == "library":  # APFS: ~/library is ~/Library
            raise InputError(f"{raw} is inside ~/{below[0]}, which never goes to the seats")
    else:
        root = next((t for t in temps if rel.is_relative_to(t)), None)
        if root is None:
            raise InputError(f"{raw} is outside the home folder and the temp folder; copy what you mean into one")
        below = rel.relative_to(root).parts
    for part in below[:-1]:  # the path's own name is check_tree's to screen
        if secret_named(part):
            raise InputError(f"{raw} is under a folder named like a secret ({part}); it never goes to the seats")


def check_readable(path):
    """Refuse what the copy would fail on halfway: a pipe, a socket, or a file or folder the user
    can't read."""
    if not (path.is_file() or path.is_dir()):
        raise InputError(f"{path} is neither a file nor a folder; leave it out")
    if not os.access(path, os.R_OK | os.X_OK if path.is_dir() else os.R_OK):
        raise InputError(f"{path} can't be read; fix its permissions or leave it out")


def check_tree(src):
    """The files under one evidence path, refusing a symlink, a secret-like name or an unreadable
    file or folder anywhere in it."""
    src = Path(src)
    own = src.resolve().name  # the path's own name, file or folder (`--evidence repo/.git`)
    if secret_named(own):
        raise InputError(f"evidence {src} is named like a secret ({own}); it never goes to the seats")
    if src.is_file():
        check_readable(src)
        return [src]
    check_readable(src)
    files = []
    for root, dirs, fnames in os.walk(src, followlinks=False):
        for x in dirs + fnames:
            p = Path(root) / x
            if p.is_symlink():
                raise InputError(f"evidence holds a symlink, {p}; remove it or pass its target")
            if secret_named(x):
                raise InputError(f"evidence holds {p}, named like a secret; it never goes to the seats")
            check_readable(p)
        files += [Path(root) / x for x in fnames]
    return files


def check_evidence(brief, evidence, run_dir=None):
    """Refuse a bad input before anything is written: a missing or symlinked brief; a missing
    evidence path; one with no name of its own (`/`; `.` is copied under its folder's name); one
    that holds the run folder; one outside the places check_place allows (the evidence goes to
    an outside provider); two paths with one name, in any case; a symlink, a secret-like name
    or an unreadable file anywhere in it (check_tree); or more than MAX_EVIDENCE_BYTES in all."""
    if Path(brief).is_symlink() or not Path(brief).is_file():
        raise InputError(f"brief {brief} doesn't exist or is a symlink")
    check_readable(Path(brief))
    try:
        Path(brief).read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        raise InputError(f"brief {brief} isn't UTF-8 text ({e.reason} at byte {e.start}); save it as UTF-8")
    names, total = set(), Path(brief).stat().st_size
    for raw in [brief, *evidence]:
        check_place(raw)
    if secret_named(Path(brief).resolve().name):  # the brief's text goes into every prompt
        raise InputError(f"brief {brief} is named like a secret; it never goes to the seats")
    for raw in evidence:
        src = Path(raw)
        if src.is_symlink():
            raise InputError(f"evidence path {src} is a symlink; pass what it points to")
        if not (src.is_dir() or src.is_file()):
            raise InputError(f"evidence path {src} doesn't exist")
        name = src.resolve().name
        if not name:
            raise InputError(f"evidence path {src} has no name of its own; pass its contents")
        if run_dir is not None and Path(run_dir).resolve().is_relative_to(src.resolve()):
            raise InputError(f"evidence path {src} holds the run folder; the copy would copy itself")
        # One file on a disk that ignores case and accent form, as macOS does by default.
        key = unicodedata.normalize("NFC", name).casefold()
        if key in names:
            raise InputError(f"two evidence paths share the name {name!r}")
        names.add(key)
        total += sum(f.stat().st_size for f in check_tree(src))
    if total > MAX_EVIDENCE_BYTES:
        raise InputError(f"the evidence is over {MAX_EVIDENCE_BYTES // (1024 * 1024)} MB; pass less")


def copy_evidence(brief, evidence, run_dir):
    check_evidence(brief, evidence, run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    run_dir.chmod(0o700)  # it holds the brief, the evidence and every answer: the caller's alone
    stage = run_dir / "stage"
    (stage / "evidence").mkdir(parents=True)
    shutil.copy2(brief, stage / "brief.md")
    for src in map(Path, evidence):
        dest = stage / "evidence" / src.resolve().name
        if src.is_dir():
            shutil.copytree(src, dest, symlinks=True)  # none exist (checked); never follow one
        else:
            shutil.copy2(src, dest)
    files = stage_hashes(stage)
    total = sum((stage / f).stat().st_size for f in files)
    (run_dir / "manifest.json").write_text(json.dumps({"files": files, "bytes": total}, indent=1) + "\n")
    return stage


def stage_hashes(stage):
    """sha256 of the staged brief and every staged evidence file, by path under the stage."""
    paths = [stage / "brief.md", *(stage / "evidence").rglob("*")]
    return {str(p.relative_to(stage)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(paths) if p.is_file()}


# ---------------------------------------------------------------- the run

class Council:
    def __init__(self, run_dir, brief_text, questions, seat_runner=None):
        # Absolute: the seats run in folders of their own, so a relative stage path wouldn't resolve.
        self.run_dir, self.brief_text = Path(run_dir).resolve(), brief_text
        self.questions = [dict(q) for q in questions]
        self.seat_runner = seat_runner or RealSeats()
        self.stage = self.run_dir / "stage"
        self.history, self.round_questions, self.answers, self.sessions = [], [], [], {}
        self.blocks_moved, self.owner, self.seat_log = {}, {}, {s: [] for s in SEATS}
        self.raised_labels = {}  # (round, seat) -> {point id: the label that seat raised it with}
        self.raised_last, self.unsettled_points = [], []
        self.stopped_by, self.fault, self.started = None, None, time.time()
        self.done = False  # set once the last record is written; the signal handler leaves it be

    def _call(self, seat, n, prompt, resume, tag=""):
        """A seat call whose exception becomes a failed result, so the round still records a
        fault and the files so far are kept."""
        try:
            return self.seat_runner(seat, n, prompt, self.run_dir, resume=resume, tag=tag)
        except Exception as e:  # noqa: BLE001 — any crash in a seat thread is that seat's fault
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def _one(self, seat, n, prompt, questions):
        (self.run_dir / "prompts" / f"r{n}-{seat}.txt").write_text(prompt)
        claude = engine(seat) == "claude"
        resume = self.sessions.get(seat) if n > 1 and claude else None
        res = self._call(seat, n, prompt, resume)
        if not res.get("ok") and claude:  # one retry for a Claude seat
            res = self._call(seat, n, prompt, resume, tag="-retry")
        if not res.get("ok"):
            return res
        parsed = parse_block(res["text"], questions)
        res["repaired"] = False
        if parsed["problems"] and claude and res.get("session_id"):
            repair = repair_prompt(parsed["problems"], questions, n)
            (self.run_dir / "prompts" / f"r{n}-{seat}-repair.txt").write_text(repair)
            fix = self._call(seat, n, repair, res["session_id"], tag="-repair")
            if fix.get("ok"):
                res["text"] = res["text"].rstrip() + "\n\n" + fix["text"].strip() + "\n"
                res["repaired"] = True
                res["session_id"] = fix.get("session_id") or res["session_id"]  # resume after the repair
                res["repair_usage"] = fix.get("usage")
                res["session_cost_usd_list"] = fix.get("session_cost_usd_list", res.get("session_cost_usd_list"))
                parsed = merge_repair(parsed, parse_block(fix["text"], questions), questions)
        res.update(parsed)
        return res

    def run(self):
        RUNNING.append(self)
        try:
            return self._run()
        finally:
            RUNNING.remove(self)

    def _run(self):
        for d in ("prompts", "logs", "stage/rounds"):
            (self.run_dir / d).mkdir(parents=True, exist_ok=True)
        n = 0
        while True:
            n += 1
            questions = list(self.questions)
            if n == 1:
                prompts = {s: round1_prompt(s, self.brief_text, questions, self.stage) for s in SEATS}
            else:
                prev = self.answers[-1]
                prompts = {s: talk_prompt(s, n, prev, self.history, questions, self.stage,
                                          own_previous=prev[s] if engine(s) == "codex" else None,
                                          raised=self.raised_last) for s in SEATS}
            with ThreadPoolExecutor(len(SEATS)) as pool:
                futs = {s: pool.submit(self._one, s, n, prompts[s], questions) for s in SEATS}
                got = {}
                for s, f in futs.items():
                    try:
                        got[s] = f.result()
                    except Exception as e:  # noqa: BLE001 — a crash anywhere in a seat's round is that seat's fault
                        got[s] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            # Answers land in stage/rounds only now, after every seat of the round has returned.
            rdir = self.stage / "rounds" / f"r{n}"
            rdir.mkdir(parents=True, exist_ok=True)
            for s in SEATS:
                r = got[s]
                self.seat_log[s].append({k: r.get(k) for k in (
                    "ok", "error", "wall_s", "usage", "session_cost_usd_list", "tokens", "models", "effort",
                    "repaired", "repair_usage", "problems", "notes", "session_id", "denials")}
                    | {"n": n, "parsed": bool(r.get("positions")) and not r.get("problems")})
                if r.get("ok"):
                    (rdir / f"{s}.md").write_text(r["text"])
                    if engine(s) == "claude" and r.get("session_id"):
                        self.sessions[s] = r["session_id"]
            bad = [s for s in SEATS if not got[s].get("ok")]
            if bad:
                self.fault = "; ".join(f"{s} round {n}: {got[s].get('error')}" for s in bad)
                self.stopped_by = "fault"
                # Points raised in the last complete round were never asked: keep them on record.
                self.unsettled_points = self.unsettled_points + self.raised_last
                break
            self.answers.append({s: got[s]["text"] for s in SEATS})
            self.history.append({s: got[s]["positions"] for s in SEATS})
            self.round_questions.append(questions)
            for s in SEATS:
                self.blocks_moved[(n, s)] = got[s]["moved"]
                self.raised_labels[(n, s)] = {p["id"]: p["mine"] for p in got[s].get("new_points") or []}
            for s in SEATS:  # every round's flags count: a judge needn't repeat one to keep it
                self.owner.setdefault(s, []).extend(got[s]["owner_call"])
            self.raised_last = self._take_points(got, n)
            why = stop_check(self.history, questions, raised=bool(self.raised_last))
            if why:
                self.stopped_by = why
                # Keep the points _take_points already recorded as over the limit.
                self.unsettled_points = self.unsettled_points + self.raised_last
                break
            self.write()  # progress after every round
        if hasattr(self.seat_runner, "close"):
            self.seat_runner.close()
        v = self.write()
        self.done = True
        return v

    def _take_points(self, got, n):
        """New points raised this round join the questions for the next one (first raiser's
        wording wins on a shared id; past MAX_QUESTIONS they're recorded and not asked)."""
        taken, ids = [], {q["id"] for q in self.questions} | {p["id"] for p in self.unsettled_points}
        for s in SEATS:
            for p in got[s].get("new_points") or []:
                if p["id"] in ids:
                    continue
                point = {"id": p["id"], "ask": p["ask"], "raised_by": s, "raised_in": n, "raiser_label": p["mine"]}
                if len(self.questions) >= MAX_QUESTIONS:
                    point["not_asked"] = f"over the {MAX_QUESTIONS}-question limit"
                    self.unsettled_points.append(point)
                    ids.add(p["id"])
                    continue
                self.questions.append(point)
                ids.add(p["id"])
                taken.append(point)
        return taken

    def verdict(self):
        # A round's positions with that same round's questions, even if a signal lands between
        # the two appends that record a round.
        n = min(len(self.history), len(self.round_questions))
        qres = results(self.history[n - 1], self.round_questions[n - 1], self.owner, n) if n else []
        if self.fault:
            status = "fault"
        elif self.stopped_by is None:  # a progress write: a later round may still change it
            status = "running"
        else:
            status = "split" if any(q["result"] != "unanimous" for q in qres) or self.unsettled_points else "converged"
        totals = {"wall_s": round(time.time() - self.started), "claude_tokens": {}, "codex_tokens": 0,
                  "cost_usd_list_claude": 0.0}
        last_cost = {}
        for s, rounds in self.seat_log.items():
            for r in rounds:
                for usage in (r.get("usage") or {}, r.get("repair_usage") or {}):
                    for k, val in usage.items():
                        totals["claude_tokens"][k] = totals["claude_tokens"].get(k, 0) + val
                if r.get("session_id") and r.get("session_cost_usd_list") is not None:
                    last_cost[r["session_id"]] = r["session_cost_usd_list"]  # cumulative: keep the latest
                totals["codex_tokens"] += r.get("tokens") or 0
        totals["cost_usd_list_claude"] = round(sum(last_cost.values()), 4)
        seats = {}
        for s in SEATS:
            if engine(s) == "codex":  # what codex's log reported, not a pin
                ran = [r for r in self.seat_log[s] if r.get("models")]
                model = ran[-1]["models"][0] if ran else "unknown"
                effort = (ran[-1].get("effort") or "unknown") if ran else "unknown"
                seats[s] = {"engine": "codex", "model": model, "effort": effort, "rounds": self.seat_log[s]}
            else:
                seats[s] = {"engine": "claude", "model": MODELS[s][0], "effort": MODELS[s][1],
                            "rounds": self.seat_log[s]}
        totals["permission_denials"] = sum(r.get("denials") or 0 for rs in self.seat_log.values() for r in rs)
        return {"status": status, "stopped_by": self.stopped_by, "rounds": len(self.history),
                "fault": self.fault, "questions": qres, "raised_unsettled": self.unsettled_points,
                "moves": compute_moves(self.history, self.blocks_moved, self.raised_labels),
                "positions": [{s: (p or "unparsed") for s, p in rnd.items()} for rnd in self.history],
                "seats": seats, "totals": totals,
                "answers": {f"r{i + 1}": {s: f"stage/rounds/r{i + 1}/{s}.md" for s in SEATS}
                            for i in range(len(self.history))}}

    def write(self):
        v = self.verdict()
        write_verdict(self.run_dir, v)
        return v


def write_verdict(run_dir, v):
    """Each file written whole, then moved into place, so a reader never sees it half-written."""
    for name, text in (("verdict.json", json.dumps(v, indent=1) + "\n"), ("council.md", render(v))):
        fd, tmp = tempfile.mkstemp(dir=run_dir, prefix=f".{name}.")  # unique per call: a signal
        with os.fdopen(fd, "w") as fh:                                 # handler's write can't share it
            fh.write(text)
        os.replace(tmp, run_dir / name)


# ---------------------------------------------------------------- the report

def codex_usage(v):
    """The codex seat's tokens for the cost line, or None when no seat ran on codex. A round whose
    log had no count carries None, which the total counts as 0, so the line says so."""
    seat = next((s for s in (v.get("seats") or {}).values() if s.get("engine") == "codex"), None)
    if not seat:
        return None
    counts = [r.get("tokens") for r in seat.get("rounds") or []]
    if counts and all(c is None for c in counts):
        return "usage not reported"
    if None in counts:
        return f"at least {v['totals']['codex_tokens']} tokens"
    return f"{v['totals']['codex_tokens']} tokens"


STOP_WHY = {"converged": "when every question put to the judges had one answer",
            "stuck": "when no judge moved", "cap": "at the round limit"}


def _seats(seats):
    return ", ".join(NAMES[s] for s in seats)


def report_lines(v):
    """The verdict as plain sentences a report carries word for word: reports written from memory
    of a verdict can misstate it (a 2-to-1 split told as agreement), so the words
    come from here."""
    # Every entry is one physical line: a fault can hold a stderr tail, and asks are saved as given.
    n, why = v["rounds"], v.get("stopped_by")
    fault = " ".join((v.get("fault") or "").split()).removesuffix(".")
    if why in STOP_WHY:
        talk = f"{n - 1} talk round{'' if n - 1 == 1 else 's'}"
        out = [f"The Vanguard ran {n} rounds (a blind round, then {talk}) and stopped {STOP_WHY[why]}."]
    elif why == "fault" and n == 0:
        return [f"The Vanguard's run faulted before any round finished, so there is no result. "
                f"Fault: {fault}."]
    elif why == "fault":  # not "in round n+1": a signal can mark a run whose last round finished
        out = [f"The Vanguard's run faulted after {n} complete round{'' if n == 1 else 's'}, so these "
               f"results are from round {n}. Fault: {fault}."]
    else:
        out = [f"The Vanguard's run hasn't stopped ({n} round{'' if n == 1 else 's'} so far), "
               f"so these lines aren't final."]
        if n == 0:
            return out
    qs, raised = v["questions"], v.get("raised_unsettled") or []
    count = {r: sum(q["result"] == r for q in qs) for r in ("unanimous", "split", "unsettled", "incomplete")}
    line = (f"All three judges agreed on {count['unanimous']} of {len(qs)} "
            f"question{'' if len(qs) == 1 else 's'}")
    for r, words in (("split", "split"), ("unsettled", "not settled"),
                     ("incomplete", "without a full count")):
        if count[r]:
            line += f"; {count[r]} {words}"
    line += "."
    # A judge's answer that didn't parse is named, on every row it touched, split rows included,
    # so a reader never takes it for disagreement.
    for s in SEATS:
        k = sum(s in (q.get("unparsed") or []) for q in qs)
        if k:
            line += f" {k} answer{'' if k == 1 else 's'} unparsed from the {NAMES[s].lower()}."
    if raised:
        line += (" 1 point a judge raised was not put to the panel." if len(raised) == 1 else
                 f" {len(raised)} points a judge raised were not put to the panel.")
    out.append(line)
    for q in qs:
        qid = q["id"] + (f" (raised by the {NAMES[q['raised_by']].lower()})" if q.get("raised_by") else "")
        a = q["answers"]
        sides = [f"\"{x['label']}\" ({_seats(x['seats'])})" for x in a]
        missing = f" No parsed answer from {_seats(q['unparsed'])}." if q.get("unparsed") else ""
        owner = (" A judge named this as turning on what the person the work is for would want."
                 if q.get("owner_call") else "")
        if q["result"] == "unanimous":
            out.append(f"All three judges agreed on {qid}: \"{a[0]['label']}\".")
        elif q["result"] == "split" and len(a) == 2:
            out.append(f"Split {len(a[0]['seats'])} to {len(a[1]['seats'])} on {qid}: {sides[0]} against "
                       f"{sides[1]}.{missing}{owner}")
        elif q["result"] == "split":
            out.append(f"Split three ways on {qid}: {'; '.join(sides)}.{owner}")
        elif q["result"] == "unsettled":
            out.append(f"Not settled on {qid}, which the judges answered once with no talk round: "
                       f"{'; '.join(sides)}.{missing}{owner}")
        else:  # incomplete: at most one answer among the parsed judges
            out.append(f"No full count on {qid}" + (f": {sides[0]}" if sides else "") + f".{missing}")
    for p in raised:
        who, ask = NAMES[p["raised_by"]], " ".join(p["ask"].split())
        out.append(f"Raised by the {who.lower()} in round {p['raised_in']} and not put to the panel "
                   f"({p.get('not_asked') or 'raised in the last complete round'}): \"{ask}\" "
                   f"The {who.lower()}'s own answer: \"{p['raiser_label']}\".")
    if all(q["result"] == "unanimous" for q in qs):
        return out
    differ = [q for q in qs if q["result"] in ("split", "unsettled")]
    for s in SEATS:
        missed = [q["id"] for q in qs if s in (q.get("unparsed") or [])]
        if missed and len(missed) == len(qs):
            out.append(f"{NAMES[s]}: no parsed answer in the last round.")
            continue
        if missed:  # a judge whose other answers parsed keeps them
            out.append(f"{NAMES[s]}: no parsed answer on {', '.join(missed)} in the last round.")
        own = [f"{q['id']}: \"{x['label']}\"" for q in differ for x in q["answers"] if s in x["seats"]]
        if own:
            out.append(f"{NAMES[s]}, where the judges differ: {'; '.join(own)}.")
    return out


def render(v):
    out = [f"# Vanguard result: {v['status']} (stopped: {v['stopped_by']}, rounds: {v['rounds']})", ""]
    if v.get("fault"):
        out += [f"**Fault:** {v['fault']}", ""]
    out += ["## Report lines", "", *report_lines(v), ""]
    for q in v["questions"]:
        raised = f" (raised by {NAMES[q['raised_by']]})" if q.get("raised_by") else ""
        sides = "; ".join(f"{a['label']} ({', '.join(NAMES[s] for s in a['seats'])})" for a in q["answers"])
        missing = f" No parsed answer from {', '.join(NAMES[s] for s in q.get('unparsed') or [])}." \
            if q.get("unparsed") else ""
        if q["result"] == "unanimous":
            out.append(f"- **{q['id']}**{raised}: all three judges: {q['answers'][0]['label']}")
        else:
            out.append(f"- **{q['id']}**{raised}: {q['result']}: {sides}.{missing} Route: {q['route']}.")
    for p in v.get("raised_unsettled") or []:
        why = p.get("not_asked") or "raised in the last complete round, so no other judge answered it"
        out.append(f"- **{p['id']}** (raised by {NAMES[p['raised_by']]}, round {p['raised_in']}): "
                   f"not settled: {why}. {NAMES[p['raised_by']]}'s label: {p['raiser_label']}. Ask: {p['ask']}")
    out += ["", "## Moves", ""]
    if not v["moves"]:
        out.append("No judge moved.")
    for m in v["moves"]:
        because = f", because of {m['because_of']}" if m.get("because_of") else ""
        why = f": {m['why']}" if m.get("why") else ""
        out.append(f"- Round {m['round']}: {NAMES[m['seat']]} moved on {m['q']} from "
                   f"\"{m['from']}\" to \"{m['to']}\"{because}{why}")
    qids = [q["id"] for q in v["questions"]]
    out += ["", "## Positions by round", "", "| Question | " + " | ".join(
        f"r{r} {NAMES[s]}" for r in range(1, v["rounds"] + 1) for s in SEATS) + " |",
            "|---" * (1 + len(SEATS) * v["rounds"]) + "|"]
    for qid in qids:
        row = []
        for rnd in v.get("positions", []):
            for s in SEATS:
                p = rnd.get(s)
                row.append(p.get(qid, "") if isinstance(p, dict) else "unparsed")
        out.append(f"| {qid} | " + " | ".join(row) + " |")
    t = v["totals"]
    seats = v.get("seats") or {}
    out += ["", "## Seats", ""]
    for s in SEATS:
        if s in seats:
            out.append(f"- {NAMES[s]}: {seats[s]['engine']}, {seats[s]['model']}, effort {seats[s]['effort']}.")
    out += ["", "## Cost and time", "",
            f"- Wall: {t['wall_s']} s over {v['rounds']} rounds.",
            f"- Claude seats: {json.dumps(t['claude_tokens'])}; list-price equivalent ${t['cost_usd_list_claude']}.",
            f"- Reads the Claude seats were refused (outside the stage): {t.get('permission_denials', 0)}."]
    if codex_usage(v):
        out.append(f"- Codex seat: {codex_usage(v)}.")
    out += ["", "## Answers", ""]
    for r, paths in v["answers"].items():
        out.append(f"- {r}: " + ", ".join(f"{NAMES[s]} `{p}`" for s, p in paths.items()))
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- CLI

def set_model(spec):
    """Apply one --model <seat>=<model id>."""
    seat, sep, model = spec.partition("=")
    if not sep or seat not in MODELS or not model.strip():
        raise InputError(f"--model {spec!r}: give <seat>=<model id>, the seat one of {', '.join(MODELS)}")
    if engine(seat) == "codex":
        raise InputError(f"--model {spec!r}: the {seat} seat runs on codex, which uses your codex config's model")
    MODELS[seat][0] = model.strip()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--brief", required=True, type=Path)
    r.add_argument("--questions", required=True, type=Path)
    r.add_argument("--evidence", required=True, nargs="+")
    r.add_argument("--out", required=True, type=Path)
    r.add_argument("--outside", choices=["codex"],
                   help="run the contrarian seat on the codex CLI (sends the evidence to a second provider)")
    r.add_argument("--model", action="append", default=[], metavar="SEAT=MODEL",
                   help="a Claude seat's model, e.g. cold=claude-opus-5-6 when your plan lacks the default")
    a = ap.parse_args(argv)
    try:
        OUTSIDE["engine"] = a.outside
        for spec in a.model:
            set_model(spec)
        if a.out.exists() and (not a.out.is_dir() or any(a.out.iterdir())):
            raise InputError(f"{a.out} is a file or already holds files; give a new run folder")
        check_place(a.out)
        questions = load_questions(a.questions)
        preflight()
        a.out = a.out.resolve()
        if OUTSIDE["engine"] == "codex":
            # codex reads AGENTS.md files up to the enclosing git root: a run folder inside a
            # checkout would hand the codex seat that repo's instructions.
            repo = next((p for p in [a.out, *a.out.parents] if (p / ".git").exists()), None)
            if repo is not None:
                raise InputError(f"--out {a.out} is inside the git checkout {repo}; with --outside codex, "
                                 f"put the run folder outside any checkout")
        if re.search(r"[,\[\]*?{}()\s\x00-\x1f]", str(a.out)):  # it goes into the seats' allow rules
            raise InputError(f"--out {a.out} holds a comma, a space, a bracket, a glob or a control character; "
                             f"the seats' read rule couldn't match it")
        parent = next(p for p in [a.out, *a.out.parents] if p.exists())
        if not (parent.is_dir() and os.access(parent, os.W_OK | os.X_OK)):
            raise InputError(f"--out {a.out} can't be made: {parent} isn't a folder you can write to")
        check_evidence(a.brief, a.evidence, a.out)  # every local check before the probes spend a request
        probe_claude_seats()
        copy_evidence(a.brief, a.evidence, a.out)
        brief_text = (a.out / "stage" / "brief.md").read_text(encoding="utf-8")  # the staged bytes the manifest hashes
    except (InputError, OSError) as e:  # an OSError here is a path that couldn't be read or written
        print(f"vanguard.py: {e}", file=sys.stderr)
        return EXIT_INPUT
    v = Council(a.out, brief_text, questions).run()
    print(render(v))
    print(f"VERDICT: {a.out / 'verdict.json'}")
    return EXIT_FAULT if v["status"] == "fault" else (EXIT_SPLIT if v["status"] == "split" else EXIT_OK)


if __name__ == "__main__":
    # The command line only: a test's main() call leaves them be. SIGINT too: a Ctrl-C reaches only
    # vanguard.py's own group, never the seats, which run in sessions of their own.
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, kill_live_groups)
    sys.exit(main())
