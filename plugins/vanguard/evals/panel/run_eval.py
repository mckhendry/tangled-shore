#!/usr/bin/env python3
"""Runs the panel eval: real model calls on your own login. README.md says what it measures.

    python3 run_eval.py --out <new or unfinished results folder> [--case <id>]...

Cases run one after another, and at most three seats run at once. A case that finished is skipped, so
a stopped run picks up where it left off. For each case:
  1. the full panel, through the same command a user runs;
  2. one judge alone on the same brief, questions and evidence;
  3. the split check, twice a question: once on the right call, once on a wrong one.
The key never goes near a judge: it is read here, after the panel and the lone judge have answered.
"""
import argparse
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parents[1] / "skills" / "vanguard" / "scripts" / "vanguard.py"
spec = importlib.util.spec_from_file_location("vanguard", SCRIPT)
vg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vg)

SOLO = tuple(vg.MODELS["reader"])  # the panel's strongest default seat, so the lone judge isn't a weaker model
UNSURE = "The evidence doesn't settle it"


def solo_prompt(brief, questions, stage):
    """The panel's round-1 task without the panel: no role, no other judges, a plain answer block."""
    asked = "\n".join(f"- `{q['id']}`: {q['ask']} Answer with one of: {' | '.join(q['options'])}." for q in questions)
    return "\n\n".join([
        "You are the only reviewer of this artifact. Decide each question on its merits, from the evidence. Look for "
        "what is wrong, and don't invent a fault that isn't there. Ground every claim in a file or the source's own "
        "words. " + vg.TOOLS_NOTE["claude"] + " Don't edit any file.",
        f"Everything you may read is under {stage}: the brief is brief.md and the evidence is under evidence/.",
        "# The brief", brief.strip(), "# Your answers",
        "Give your reasons, then end with exactly one fenced block, tagged council, holding JSON:\n\n"
        '```council\n{"positions": {"<question id>": "<your answer>", ...}}\n```\n\n'
        f"Answer every question below and no other.\n\nThe questions:\n{asked}"]) + "\n"


def solo(run, questions):
    """The lone judge reads the panel's own staged copy, minus the rounds."""
    with tempfile.TemporaryDirectory(prefix="vanguard-solo-") as tmp:
        stage, cwd = Path(tmp).resolve() / "stage", Path(tmp).resolve() / "cwd"
        cwd.mkdir()
        shutil.copytree(run / "stage" / "evidence", stage / "evidence")
        shutil.copy2(run / "stage" / "brief.md", stage / "brief.md")
        prompt = solo_prompt((stage / "brief.md").read_text(), questions, stage)
        for _ in range(2):  # one retry, for a failed session or an answer that can't be read
            res = vg.run_claude(vg.claude_cmd(None, stage, who=SOLO), prompt, cwd, run / "logs" / "solo.json")
            said = vg.parse_block(res.get("text"), questions)
            if res["ok"] and not said["problems"]:
                break
    if not res["ok"] or said["problems"]:  # never scored as a wrong answer: the case fails and can be rerun
        raise RuntimeError(f"the lone judge failed: {res.get('error') or said['problems']}")
    return {"answers": said["positions"], "wall_s": res["wall_s"],
            "cost_usd_list": res["session_cost_usd_list"], "text": res["text"]}


def plant(run, name, key, right):
    """A copy of the run in which every question with a provable answer split two to one, the wrong
    answer ahead. The check is then asked about the right call or the wrong one."""
    copy = run.parent / name
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(run, copy)
    v = json.loads((copy / "verdict.json").read_text())
    calls = {}
    for q in v["questions"]:
        truth = key.get(q["id"], {}).get("answer")
        if truth not in ("Yes", "No"):
            continue
        wrong = "No" if truth == "Yes" else "Yes"
        q.update(result="split", route="convener", answers=[{"label": wrong, "seats": ["reader", "cold"]},
                                                              {"label": truth, "seats": ["contrarian"]}])
        calls[q["id"]] = truth if right else wrong
    (copy / "verdict.json").write_text(json.dumps(v))
    return copy, calls


def checks(run, key):
    jobs = []
    for right in (True, False):
        copy, calls = plant(run, "check-right" if right else "check-wrong", key, right)
        jobs += [(copy, q, call, right) for q, call in calls.items()]

    def one(job):
        copy, q, call, right = job
        for _ in range(2):  # a failed check leaves the question free: try once more
            got, error = vg.check_split(copy, q, call)
            if got:
                return {"q": q, "call": call, "call_is_right": right, "result": got["result"], "why": got["why"],
                        "wall_s": got["wall_s"], "cost_usd_list": got["cost_usd_list"]}
        return {"q": q, "call": call, "call_is_right": right, "result": "failed", "why": error}
    with ThreadPoolExecutor(3) as pool:
        return list(pool.map(one, jobs))


def run_case(case, out):
    src, run = HERE / "cases" / case, out / case / "run"
    if not (run / "verdict.json").is_file() or json.loads((run / "verdict.json").read_text())["stopped_by"] \
            not in vg.STOP_WHY:
        shutil.rmtree(out / case, ignore_errors=True)
        done = subprocess.run([sys.executable, "-B", str(SCRIPT), "run", "--brief", str(src / "brief.md"),
                               "--questions", str(src / "questions.json"), "--evidence",
                               *map(str, sorted((src / "evidence").iterdir())), "--out", str(run)],
                              capture_output=True, text=True)
        if done.returncode not in (vg.EXIT_OK, vg.EXIT_SPLIT):
            raise RuntimeError(f"the panel stopped with exit {done.returncode}: {done.stderr or done.stdout[-600:]}")
    questions = vg.load_questions(src / "questions.json")
    v = json.loads((run / "verdict.json").read_text())
    ids = {q["id"] for q in questions}
    alone = solo(run, questions)
    key = json.loads((HERE / "keys.json").read_text())[case]
    first = {s: [r for r in v["seats"][s]["rounds"] if r["n"] == 1] for s in vg.SEATS}
    result = {
        "case": case, "rounds": v["rounds"], "stopped_by": v["stopped_by"],
        # Points the judges raised themselves have no key, so only the case's own questions are kept.
        "positions": [{s: {q: a for q, a in p.items() if q in ids} if isinstance(p, dict) else {}
                       for s, p in rnd.items()} for rnd in v["positions"]],
        "models": {s: v["seats"][s]["model"] for s in vg.SEATS} | {"solo": SOLO[0]},
        "panel": {"wall_s": v["totals"]["wall_s"], "cost_usd_list": v["totals"]["cost_usd_list_claude"]},
        "blind_round": {"wall_s": max(r["wall_s"] for s in vg.SEATS for r in first[s]),
                        "cost_usd_list": round(sum(r["session_cost_usd_list"] or 0
                                                   for s in vg.SEATS for r in first[s]), 4)},
        "solo": alone, "checks": checks(run, key)}
    (out / case / "result.json").write_text(json.dumps(result, indent=1) + "\n")
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--case", action="append", choices=sorted(p.name for p in (HERE / "cases").iterdir()))
    a = ap.parse_args()
    out, failed = a.out.resolve(), 0
    out.mkdir(parents=True, exist_ok=True)
    for case in a.case or sorted(p.name for p in (HERE / "cases").iterdir()):
        if (out / case / "result.json").is_file():
            print(f"{case}: already done")
            continue
        try:
            r = run_case(case, out)
        except (RuntimeError, vg.InputError, OSError) as e:
            failed += 1
            print(f"{case}: FAILED: {e}", flush=True)
            continue
        cost = sum(x.get("cost_usd_list") or 0 for x in (r["panel"], r["solo"], *r["checks"]))
        print(f"{case}: {r['rounds']} rounds, ${cost:.2f} at list price", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
