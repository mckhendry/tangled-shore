#!/usr/bin/env python3
"""Proves the answer key: every Yes and No in keys.json is worked out here by running the case's own
files, and compared. No model is used. An answer of "doesn't settle it" can't be proved by running
anything, so those are listed with the reason instead.

    python3 verify_keys.py        exit 0 when every answer holds
"""
import asyncio
import csv
import importlib.util
import json
import random
import re
import sqlite3
import statistics
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.dont_write_bytecode = True  # a __pycache__ in a case's evidence would be shown to the judges
HERE = Path(__file__).resolve().parent
UNSURE = "The evidence doesn't settle it"


def ev(case, name):
    return HERE / "cases" / case / "evidence" / name


def load(case, name):
    spec = importlib.util.spec_from_file_location(name, ev(case, f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def rows(case, name):
    with open(ev(case, name), newline="") as fh:
        return list(csv.DictReader(fh))


def rate_limiter():
    rng, over, charged = random.Random(1), False, False
    limiter = load("rate-limiter", "limiter").Limiter
    for _ in range(3000):
        limit, window, now = rng.randint(1, 4), rng.randint(1, 8), 0
        lim, allowed = limiter(limit, window), []
        for _ in range(40):
            now += rng.choice((0, 0, 1, 1, 2, 5))
            before = list(lim.times)
            if lim.allow(now):
                allowed.append(now)
            else:
                charged |= len(lim.times) > len(before)
        # A span shorter than the window that starts at an allowed call holds the most calls.
        over |= any(sum(a <= b < a + window for b in allowed[i:]) > limit for i, a in enumerate(allowed))
    return {"over-limit": over, "rejected-calls-count": charged}


def parser_benchmark():
    r = rows("parser-benchmark", "results.csv")
    old, new = (statistics.median(int(x[k]) for x in r) for k in ("old_ms", "new_ms"))
    return {"forty-percent": round(1 - new / old, 3) == 0.4}


def pagination():
    sql = ev("pagination", "page.sql").read_text()
    rng, skipped, repeated = random.Random(2), False, False
    for _ in range(200):
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, created_at INTEGER, total INTEGER)")
        db.executemany("INSERT INTO orders (created_at, total) VALUES (?, 1)",
                       [(rng.randint(1, 12),) for _ in range(20)])
        seen, last = [], 0
        while True:
            page = db.execute(sql, {"last_seen": last, "page_size": 3}).fetchall()
            if not page:
                break
            seen += [row[0] for row in page]
            last = page[-1][1]
        db.close()
        skipped |= len(set(seen)) < 20
        repeated |= len(set(seen)) < len(seen)
    return {"skips-rows": skipped, "repeats-rows": repeated}


def checkout_test():
    r = rows("checkout-test", "results.csv")

    def rate(page, group=None):
        mine = [x for x in r if x["page"] == page and group in (None, x["group"])]
        return sum(int(x["purchases"]) for x in mine) / sum(int(x["visitors"]) for x in mine)
    each = [rate("B", g) > rate("A", g) for g in ("app", "web")]
    # B is lower in both groups, so the plan to move both groups to B has nothing behind it.
    return {"wins-overall": rate("B") > rate("A"), "wins-each-group": all(each), "b-causes-more-sales": any(each)}


def unique_emails():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT)")
    data = [(int(x["id"]), x["email"]) for x in rows("unique-emails", "users.csv")]
    db.executemany("INSERT INTO users VALUES (?, ?)", data)
    try:
        load("unique-emails", "migrate").migrate(db)
        finished = True
    except sqlite3.IntegrityError:
        finished = False
    kept = {e: i for i, e in db.execute("SELECT id, email FROM users")}  # the DELETE ran before the index failed
    db.close()
    oldest = {e: min(i for i, f in data if f == e) for _, e in data}
    return {"migration-finishes": finished, "keeps-oldest": kept == oldest}


def month_end_billing():
    b = load("month-end-billing", "billing")
    days = [d.day for d in b.schedule(date(2026, 1, 31), 24)]
    crash = False
    for n in range(12 * 40):
        try:
            b.charge_date(date(2028, 2, 29), n)
        except ValueError:
            crash = True
    return {"drifts": days[2] != 31 or days[4] != 31 or days[12] != 31, "leap-day-crash": crash}


def refund_split():
    split = load("refund-split", "split").split
    every = [(c, n) for c in range(-400, 401) for n in range(1, 12)]
    return {"sum-matches": all(sum(split(c, n)) == c and len(split(c, n)) == n for c, n in every),
            "fair": any(max(split(c, n)) - min(split(c, n)) > 1 for c, n in every),
            "refund-mirrors-charge": all(split(-c, n) == [-x for x in split(c, n)] for c, n in every)}


def outage_timeline():
    log = ev("outage-timeline", "requests.log").read_text().splitlines()
    failed = [line.split()[0] for line in log if " 503 " in line]
    first = datetime.fromisoformat(failed[0].replace("Z", "+00:00"))
    line = next(x for x in ev("outage-timeline", "deploys.txt").read_text().splitlines() if "v212" in x)
    deploy = datetime.strptime(line[:16], "%Y-%m-%d %H:%M").replace(tzinfo=timezone(timedelta(hours=-6)))
    fired = datetime.fromisoformat(ev("outage-timeline", "alerts.txt").read_text().split()[0].replace("Z", "+00:00"))
    return {"deploy-came-first": deploy < first, "alert-delay": fired - first == timedelta(minutes=9),
            "caused-first-failures": deploy < first}  # it started after them, so it can't have


def storage_plan():
    plan = ev("storage-plan", "plan.md").read_text()
    events = int(re.search(r"(\d+) million events a day", plan)[1]) * 10**6
    size = float(re.search(r"([\d.]+) KB an event", plan)[1]) * 1000
    copies = int(re.search(r"stored on (\d+) machines", plan)[1])
    daily = events * size / 4 * copies
    return {"fits-ninety-days": daily * 90 <= 2e12, "fits-forty-five-days": daily * 45 <= 2e12}


def async_cache():
    calls = []

    async def fetch(key):
        calls.append(key)
        await asyncio.sleep(0)
        return key

    async def go():
        c = load("async-cache", "cache").Cache(fetch)
        await asyncio.gather(*(c.get("a") for _ in range(5)))
        twice = len(calls) > 1
        await asyncio.gather(*(c.get("a") for _ in range(500)))
        return {"duplicate-fetch": twice, "lost-count": c.hits < 500}
    return asyncio.run(go())


def username_check():
    valid = load("username-check", "names").valid
    return {"accepts-line-break": valid("ana_01\n"), "accepts-seventeen": valid("a" * 16 + "\n"),
            "accepts-capitals": any(valid(x) for x in ("Ana_01", "anA", "aaA\n", "ABC", "\u212aana", "\u0130ana"))}


def version_order():
    newest = load("version-order", "versions").newest

    def above(a, b):
        return newest([a, b]) == a and newest([b, a]) == a
    return {"final-after-candidate": above("2.4.0", "2.4.0-rc.3"),
            "tenth-candidate": above("2.4.0-rc.10", "2.4.0-rc.9"),
            "double-digit-minor": above("2.10.0", "2.9.0")}


OPEN = {  # why the files can't answer it
    ("parser-benchmark", "parser-is-the-cause"):
        "the new parser always read each file second, after the old one had put it in memory",
    ("outage-timeline", "rollback-ended-it"):
        "errors stopped after the rollback, but the deploy didn't start them and nothing shows what did",
    ("username-check", "already-broken"): "no list of registered names is given",
}
PROOFS = [rate_limiter, parser_benchmark, pagination, checkout_test, unique_emails, month_end_billing, refund_split,
          outage_timeline, storage_plan, async_cache, username_check, version_order]


def problems():
    keys, bad = json.loads((HERE / "keys.json").read_text()), []
    folders = {p.name for p in (HERE / "cases").iterdir() if p.is_dir()}
    if folders != set(keys):
        bad.append(f"cases and keys differ: {sorted(folders ^ set(keys))}")
    for proof in PROOFS:
        case = proof.__name__.replace("_", "-")
        shown = {q: "Yes" if yes else "No" for q, yes in proof().items()}
        shown.update({q: UNSURE for c, q in OPEN if c == case})
        asked = [q["id"] for q in json.loads((HERE / "cases" / case / "questions.json").read_text())]
        if sorted(asked) != sorted(keys[case]) or sorted(asked) != sorted(shown):
            bad.append(f"{case}: the questions, the key and the proof don't cover the same ids")
        bad += [f"{case}/{q}: the key says {keys[case][q]['answer']}, the files show {a}"
                for q, a in shown.items() if q in keys[case] and keys[case][q]["answer"] != a]
    return bad


if __name__ == "__main__":
    found = problems()
    print("\n".join(found) or "every answer in the key holds")
    sys.exit(1 if found else 0)
