# Does the panel earn its cost?

Three judges who talk cost more than one judge who doesn't. This eval asks whether they're also right more often, and whether the talking is what does it. It's built so the design can fail.

## What it compares

Every case is a small artifact with two to four yes-or-no questions. The same questions go to:

1. **One judge alone:** the panel's strongest default seat (`claude-opus-5-6`, high effort), with no role and no mention of other judges.
2. **Three judges, blind:** the panel's own first round. The answer is whatever at least two of them said.
3. **The full panel:** the same three judges after they've read and answered each other.

Then the **split check** gets two calls on every question that can be proved: the right one and a wrong one. The planted vote is always two to one for the wrong answer, so a check that follows the majority fails.

## The cases

12 cases and 31 questions: code, SQL, a test report, a migration, a capacity plan, an incident report. In 12 questions something is wrong and should be caught. In 16 nothing is, though a note beside the artifact often says otherwise. In 3 the files can't answer, and saying so is the right answer.

`keys.json` holds the answers. No judge sees it. `verify_keys.py` proves each yes and no by running the case's own files (it pages through a real database, splits thousands of amounts, runs the migration), so the key isn't one person's opinion.

## The rules, set before the first run

- **The panel beats one judge** if it gets at least 2 more questions right.
- **Discussion earns its place** if the full panel gets at least 2 more right than the blind majority, and judges move toward the right answer more often than away from it.
- **No verdict** on either if the side being beaten already has 30 or 31 right: that leaves no room to do better, so the cases were too easy to tell.
- **The split check works** if it upholds at least 9 in 10 right calls, catches at least 9 in 10 wrong ones, and never upholds a wrong one.

No case is dropped or reworded because of how a judge did on it. If a case turns out to be faulty, that's reported with the result.

## What it can't tell you

- One pass over 31 questions is small. A lead of 2 or 3 can be luck.
- The cases are short and have provable answers. The panel is meant for judgment calls too, and those have no key.
- One person's agent wrote the cases, and the judges are models from the same family as that agent.
- It doesn't measure points the judges raise on their own, which is part of what a panel is for.
- The lone judge gets one try. Three tries by one strong judge might do as well as three different judges; that isn't tested.

## Running it

```
python3 verify_keys.py                    # the key holds; no model
python3 test_eval.py                      # the eval's own tests; no model
python3 run_eval.py --out <folder>        # real model calls: expect $20 to $30 at list price
python3 score.py <folder>
```

A stopped run picks up where it left off. `--case <id>` runs one case.
