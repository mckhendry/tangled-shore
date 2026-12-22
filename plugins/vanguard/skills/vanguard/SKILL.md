---
name: vanguard
description: Use when the user asks to convene the Vanguard, a panel of three judges, on one high-stakes artifact — "/vanguard:vanguard", "convene the Vanguard", "send it to the Vanguard", "run the panel of judges", "panel review", "have the judges read this", "blind panel then talk". Three Claude judges (an evidence reader, a cold reader and a contrarian) read one brief and a frozen copy of the evidence blind, then answer each other by name for up to two more rounds, and a script returns a structured verdict. With --outside codex the contrarian runs on the codex CLI. When the work reaches a consequential choice between explicit options, suggest it once with its cost; don't run it unasked. NOT a code review of every change, and NOT a substitute for running tests.
argument-hint: "<brief.md> <questions.json> <evidence paths...>"
---

# The Vanguard: a panel of three judges

Three judges read one artifact blind, then talk. Round 1 is blind: each judge forms its own view. In each later round every judge reads the other two in full, answers them by name, and may move, with a reason. The run stops when every question has one answer, when no judge moves, or after round 3. `scripts/vanguard.py` does the whole run; you write the brief, the questions and the evidence list, start it, and act on what it returns.

## When to use it

- **Run it** when the user asks for it by name.
- **Suggest it, once,** when the work reaches a consequential choice between explicit options, a disagreement a test can't settle, or a high-stakes artifact about to ship. Say what it costs (a run takes minutes, and the README's small example cost about $1.50 at list price with the default seats; bigger evidence and more rounds cost more) and let the user decide. Don't run it unasked: the run command sends the evidence to a model provider and isn't pre-approved.
- A routine call, or one that's cheap to reverse, doesn't need it.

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
- 2: bad input or missing setup, refused before anything is sent: a missing brief, a symlink or a secret-like name (`.env`, `.git`, `*.pem` and the like) in the evidence, evidence outside the home and temp folders or inside a home dot-folder, a missing `claude` (or `codex` when asked for), or a seat that can't sign in.

## Step 3: act on the result

Read `<run>/council.md` (the summary, opening with `## Report lines`) and `<run>/verdict.json` (`status`, `stopped_by`, `questions[]` with `answers` and `route`, `moves[]`, `raised_unsettled[]`, per-seat models and rounds, `totals`). Every answer is under `<run>/stage/rounds/r<n>/<seat>.md`, and every prompt as sent under `<run>/prompts/`.

1. **Findings** amend the artifact; you apply them. Settle a judge's factual claim by a test on real data where you can, not by argument.
2. **A split whose `route` is `ask-owner`:** a judge named it as turning on what the person the work is for would want. Put it to that person with your recommendation.
3. **A split whose `route` is `convener`:** decide it on the merits, and give the strongest reason on the losing side.
4. **An `incomplete` question** had a judge whose answer didn't parse: read that answer and decide. **An `unsettled` question** was raised in the last round and answered once: weigh it as findings.

## Step 4: report it

Carry the report lines from `council.md` word for word, in order, each as its own line: they come from `verdict.json`, so a split never reads as agreement. After the line it concerns, add your part: on a split, your call and the strongest reason against it; on `ask-owner`, that it's theirs to decide. Then who moved and why (from `moves`), and the cost (wall time and tokens from `totals`). Never present a split as a question.

## What it doesn't do

- Decide a split, edit the artifact, or post anything. You do those.
- Run a second check on your call after a split. The first version leaves that out.
- Give the Claude seats command access.
