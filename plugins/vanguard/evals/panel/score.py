#!/usr/bin/env python3
"""Scores a finished eval against keys.json. No model is used.

    python3 score.py <results folder>

Prints the tables README.md describes, then what the pass rules (written before the first run) say.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEATS = ("reader", "cold", "contrarian")
MARGIN = 2  # questions: the least lead that counts as better, set before the first run


def majority(positions, q):
    """The answer at least two judges gave, or None."""
    votes = [positions[s].get(q) for s in SEATS]
    return next((v for v in votes if v is not None and votes.count(v) >= 2), None)


def tally(answers, keys):
    """answers and keys: {(case, question): ...}. Right answers in all and by kind of question."""
    kinds = {}
    for k, want in keys.items():
        row = kinds.setdefault(want["kind"], [0, 0])
        row[0] += answers.get(k) == want["answer"]
        row[1] += 1
    return sum(r[0] for r in kinds.values()), kinds


def score(results, keys):
    keys = {(r["case"], q): want for r in results for q, want in keys[r["case"]].items()}
    arms = {"one judge alone": {}, "three judges, blind": {}, "full panel": {}}
    moves = {"to right": 0, "to wrong": 0, "wrong to wrong": 0}
    rescued, spoiled = [], []
    for r in results:
        first, last = r["positions"][0], r["positions"][-1]
        for (case, q), want in keys.items():
            if case != r["case"]:
                continue
            k, right = (case, q), want["answer"]
            arms["one judge alone"][k] = r["solo"]["answers"].get(q)
            arms["three judges, blind"][k] = blind = majority(first, q)
            arms["full panel"][k] = full = majority(last, q)
            if full == right != blind:
                rescued.append(f"{case}/{q}")
            if blind == right != full:
                spoiled.append(f"{case}/{q}")
            for s in SEATS:
                a, b = first[s].get(q), last[s].get(q)
                if a != b:
                    moves["to right" if b == right else "to wrong" if a == right else "wrong to wrong"] += 1
    seats = {s: tally({(r["case"], q): a for r in results for q, a in r["positions"][0][s].items()}, keys)[0]
             for s in SEATS}
    checked = [c for r in results for c in r["checks"]]
    good, bad = ([c for c in checked if c["call_is_right"] is right] for right in (True, False))

    def cost(pick):
        return sum(pick(r) or 0 for r in results)
    return {
        "questions": len(keys), "cases": len(results),
        "arms": {name: tally(a, keys) for name, a in arms.items()},
        "misses": {name: sorted(f"{c}/{q}" for (c, q), w in keys.items() if a.get((c, q)) != w["answer"])
                   for name, a in arms.items()},
        "seats": seats, "moves": moves, "rescued": rescued, "spoiled": spoiled,
        "check": {"right calls upheld": (sum(c["result"] == "stands" for c in good), len(good)),
                  "wrong calls caught": (sum(c["result"] == "fails" for c in bad), len(bad)),
                  "wrong calls upheld": (sum(c["result"] == "stands" for c in bad), len(bad))},
        "cost": {"one judge alone": cost(lambda r: r["solo"]["cost_usd_list"]),
                 "three judges, blind": cost(lambda r: r["blind_round"]["cost_usd_list"]),
                 "full panel": cost(lambda r: r["panel"]["cost_usd_list"]),
                 "split check": sum(c.get("cost_usd_list") or 0 for c in checked)}}


def rules(s):
    """What the pass rules in README.md say about this result."""
    solo, blind, full = (s["arms"][a][0] for a in ("one judge alone", "three judges, blind", "full panel"))
    up, caught, wrong = (s["check"][k] for k in ("right calls upheld", "wrong calls caught", "wrong calls upheld"))
    ceiling = s["questions"] - MARGIN
    out = []
    if solo > ceiling:
        out.append("Panel against one judge: NO VERDICT, one judge left too little room to do better.")
    else:
        out.append(f"Panel against one judge: {'PASS' if full - solo >= MARGIN else 'FAIL'} ({full} against {solo}).")
    if blind > ceiling:
        out.append("Discussion: NO VERDICT on accuracy, the blind round left too little room to do better.")
    else:
        ok = full - blind >= MARGIN and s["moves"]["to right"] > s["moves"]["to wrong"]
        out.append(f"Discussion: {'PASS' if ok else 'FAIL'} ({full} against {blind}).")
    if s["spoiled"]:
        out.append(f"Discussion lost {len(s['spoiled'])} right answer(s) the blind round had.")
    ok = up[0] >= 0.9 * up[1] and caught[0] >= 0.9 * caught[1] and wrong[0] == 0
    out.append(f"Split check: {'PASS' if ok else 'FAIL'}.")
    return out


def render(s):
    kinds = ("flaw", "clean", "open")
    out = [f"{s['cases']} cases, {s['questions']} questions with a known answer.", "",
           "| | Right | Flaws caught | Sound things left alone | \"Can't tell\" recognized | List price |",
           "|---|---|---|---|---|---|"]
    for name, (right, by) in s["arms"].items():
        cells = [f"{by[k][0]} of {by[k][1]}" if k in by else "none asked" for k in kinds]
        out.append(f"| {name} | {right} of {s['questions']} | {' | '.join(cells)} | ${s['cost'][name]:.2f} |")
    out += ["", "Each judge alone in the blind round: "
            + ", ".join(f"{n} {s['seats'][k]}" for k, n in zip(SEATS, ("evidence reader", "cold reader", "contrarian")))
            + f" of {s['questions']}.",
            "In discussion, judges changed an answer "
            + ", ".join(f"{n} times {k}" for k, n in s["moves"].items()) + ".",
            f"Majorities discussion fixed: {', '.join(s['rescued']) or 'none'}. Majorities it spoiled: "
            f"{', '.join(s['spoiled']) or 'none'}.",
            "Split check: " + "; ".join(f"{k} {a} of {b}" for k, (a, b) in s["check"].items())
            + f"; ${s['cost']['split check']:.2f}.", ""]
    out += [f"Missed by {name}: {', '.join(m) or 'none'}." for name, m in s["misses"].items()]
    return "\n".join(out + ["", *rules(s)])


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    results = [json.loads(p.read_text()) for p in sorted(Path(sys.argv[1]).glob("*/result.json"))]
    if not results:
        print("no finished case in that folder")
        return 2
    print(render(score(results, json.loads((HERE / "keys.json").read_text()))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
