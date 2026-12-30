---
name: vanguard
description: Use when the user asks to convene the Vanguard, a panel of three judges, on one high-stakes artifact — "/vanguard:vanguard", "convene the Vanguard", "send it to the Vanguard", "run the panel of judges", "panel review", "have the judges read this", "blind panel then talk". Three Claude judges (an evidence reader, a cold reader and a contrarian) read one brief and a frozen copy of the evidence blind, then answer each other by name for up to two more rounds, and a script returns a structured verdict. A fresh fourth judge then checks your call on a split. With --outside codex the contrarian runs on the codex CLI. Also use it unasked when the work reaches a design pick between options, a split between reviewers that a test can't settle, a recommendation going to the user for a decision, or a high-stakes artifact about to ship. If the user names it and you don't convene it, your reply says so, with the reason. NOT a code review of every change, and NOT a substitute for running tests.
argument-hint: "<brief.md> <questions.json> <evidence paths...>"
---

# The Vanguard: a panel of three judges

Three judges read one artifact blind, then talk. Round 1 is blind: each judge forms its own view. In each later round every judge reads the other two in full, answers them by name, and may move, with a reason. The run stops when every question has one answer, when no judge moves, or after round 3. `scripts/vanguard.py` does the whole run; you write the brief, the questions and the evidence list, start it, and act on what it returns. When a split stands and you make the call, the same script puts that call to a fresh judge.

## When to use it

Convene it without waiting to be asked when the work reaches one of four situations:

- a design pick between options;
- a split between reviewers that a test on real data can't settle;
- a recommendation going to the user for a decision;
- a high-stakes artifact about to ship.

A call that is routine or cheap to reverse doesn't need it, and neither does a question the evidence plainly answers: one judge does as well there for about an eighth of the cost. Say in one line that you're convening it and what it costs: a run takes minutes, and the README's small example cost about $1.50 at list price with the default seats. The skill doesn't pre-approve the run command, so unless the user's settings already allow it, they see a permission prompt first. If the user or their instructions say to run it only when asked, do that. Never add `--outside codex` on your own: a second provider is the user's choice.

**When the user names it and you don't convene it,** even if they hedged ("if needed", "maybe"), your reply says so in one line: "I didn't take this to the Vanguard, because <reason>." When they ask for it outright, convene it; only a hedge leaves the choice to you.

## Seats

| Seat | Default model | Its role |
|---|---|---|
| Evidence reader | `claude-opus-5-6`, high | Does the evidence show each claim? |
| Cold reader | `claude-fable-5-2`, high | Would the real reader follow it, and is it what was asked for? |
| Contrarian | `claude-sonnet-5-6`, high | Assume a flaw and hunt for it; vote on what the hunt finds. |

Each seat is a headless `claude -p` session on the user's own login, started with `--setting-sources ""` (no CLAUDE.md, memory, hooks or plugins), no MCP servers, `Read`, `Grep` and `Glob` allowed only under the run's stage, and an empty working folder. Seats can't run commands. Before round 1 each seat answers one line; a seat that can't sign in, or whose model isn't on the user's plan, stops the run with exit 2 and names the seat and model. `--model cold=claude-opus-5-6` swaps a seat's model.

`--outside codex` puts the contrarian on the codex CLI from `PATH`, on the model and effort the user's codex config names; nothing else in that config is loaded, and the account's ChatGPT connectors are off. It runs read-only, can read only the stage, the system minimum and its own install, and is denied `/tmp`. It sends the evidence to a second provider, so use it only when the user asks for it.

## Step 1: write the inputs

1. **The brief** (markdown): the artifact under review and the ask. Give short background, the decisions already settled with their reasons, and the bar ("more machinery needs more demonstrated benefit"). Leave out your own reasoning and any answer key: the judges should reach their own view. Name files by file name; every evidence path lands under `stage/evidence/`.
2. **Pre-run output.** The judges can't run commands, so put the output of every command a claim rests on (a test run, a benchmark, a cost script) in the evidence as a file.
3. **The questions** (`questions.json`): a JSON list of `{"id", "ask", "options"?}`, at most 10, ids in lowercase-dash form. Make each id the decision's plain name (`retry-post-requests`, not `q3`), since the report lines use it. One question per decision. Give `options` when the answer is a pick. Judges can raise further points, which every judge answers from the next round on.
4. **The evidence**: files or folders, copied once into `stage/evidence/` with a sha256 per file in `manifest.json`, so every judge reads the same bytes every round. For code, extract a `git archive` of the commit into a folder and pass the folder. If you revise the artifact after the run, that's a new run.

**Brainstorm asks.** Judges answer set questions about evidence they're handed. To brainstorm, brainstorm first, put the result in the evidence, say in the brief that the judges may replace it, and ask whether a bolder or simpler answer exists.

## Step 2: run it in the background

```bash
python3 ${CLAUDE_SKILL_DIR}/scripts/vanguard.py run --brief <brief.md> --questions <questions.json> --evidence <path>... --out <new run folder>
```

Run it with Bash's `run_in_background`: a run takes several minutes. `--out` must be a new folder under the home folder (not inside a dot-folder there or `~/Library`) or the temp folder, with no spaces, commas, brackets or glob characters in its path; with `--outside codex`, outside any git checkout too, since codex reads instruction files up to the repository root. Exit codes:

- 0: converged.
- 10: not settled. A split stands, a question is incomplete, or a raised point went unanswered.
- 1: a runner fault. A Claude seat failed twice, or the codex seat once (it isn't retried). The files so far are kept.
- 2: bad input or missing setup, refused before anything is sent: a missing brief, a symlink or a secret-like name (`.env`, `.git`, `*.pem` and the like) in the evidence, text shaped like a key (an API key, an access token, a private key) in the brief, the questions or the evidence, evidence outside the home and temp folders or inside a home dot-folder, a missing `claude` (or `codex` when asked for), or a seat that can't sign in.

When it refuses a key, it names the file and line, never the key. Show the user that place and let them decide what to take out; don't edit the evidence to get past it unasked. If the key is real and was already shared, say it should be revoked. The screen knows common key shapes only, so look for passwords and customer data yourself before you stage a file.

## Step 3: act on the result

Read `<run>/council.md` (the summary, opening with `## Report lines`) and `<run>/verdict.json` (`status`, `stopped_by`, `questions[]` with `answers` and `route`, `moves[]`, `raised_unsettled[]`, per-seat models and rounds, `totals`). Every answer is under `<run>/stage/rounds/r<n>/<seat>.md`, and every prompt as sent under `<run>/prompts/`.

1. **Findings** amend the artifact; you apply them. Settle a judge's factual claim by a test on real data where you can, not by argument.
2. **A split whose `route` is `ask-owner`:** a judge named it as turning on what the person the work is for would want. Put it to that person with your recommendation.
3. **A split whose `route` is `convener`:** decide it on the merits, note the strongest reason on the losing side, then have the call checked (below).
4. **An `incomplete` question** had a judge whose answer didn't parse: read that answer and decide. **An `unsettled` question** was raised in the last round and answered once: weigh it as findings.

### Check your call on a split

You made the call, so you aren't the one to say it holds. Put each one to a fresh judge who wasn't on the panel:

```bash
python3 ${CLAUDE_SKILL_DIR}/scripts/vanguard.py check-split --run <run folder> --question <id> --choice "<your call, one line, without your reasons>"
```

It runs one Claude session on the model that run's evidence reader used (`--model <model id>` swaps it; `--outside codex` puts it to codex, only when the user asked for that). That judge reads the brief, the evidence, the question, how many judges gave each answer, and your call. It never sees who said what or why, except that a question a judge raised keeps that judge's wording, marked as such. It answers with one of three results:

- `stands`: the evidence supports your call.
- `fails`: it supports a different answer. Decide again with that reason in hand, and report the call before and after. You may keep your call; say why.
- `not-shown`: the evidence doesn't settle it. Say so, and name what would.

A question gets one check, so don't reword a call to get a better answer. A check that dies or can't be read doesn't count (exit 1). An `ask-owner` split isn't checked unless the user asks: it's their preference, not a fact in the evidence. If your call rests on something the panel never saw, the check can't confirm it, so run the panel again with it in the evidence.

## Step 4: report it

Carry the report lines from `council.md` word for word, in order, each as its own line: they come from `verdict.json`, so a split never reads as agreement. After the line it concerns, add your part: on a split, your call and the strongest reason against it; on `ask-owner`, that it's theirs to decide. Copy the lines after your last check, since each check adds its own line. If a split went unchecked, say so. Then who moved and why (from `moves`), and the cost (wall time and tokens from `totals`, plus each check's time and cost). Never present a split as a question.

## What it doesn't do

- Decide a split, edit the artifact, or post anything. You do those.
- Give the Claude seats command access.
