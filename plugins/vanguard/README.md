# Vanguard

A panel of three judges for one decision that matters: a design pick, a risky change, a document about to go out. Three Claude sessions read the same brief and the same frozen evidence blind, then read each other's answers and reply by name for up to two more rounds. A script turns their positions into a verdict: which questions they agreed on, where they split, who moved and why. When a split stands and you or Claude make the call, a fresh judge checks it.

One reviewer gives you one opinion. Three reviewers asked together give you their first, shared opinion, since whoever speaks first anchors the rest. The Vanguard keeps round 1 blind so you get three independent reads, then lets them argue so the disagreements that survive are real ones.

## Install

```
/plugin marketplace add mckhendry/tangled-shore
/plugin install vanguard@tangled-shore
```

Then ask Claude Code to "convene the Vanguard" on something, or run `/vanguard:vanguard`. The skill writes the brief, the questions and the evidence list with you, and runs the panel.

**It also starts on its own** when the work reaches a design pick between options, a split between reviewers that a test can't settle, a recommendation you're about to decide on, or something high-stakes about to ship. That spends your usage, so Claude says when it's doing it, and unless your settings already allow the command, you get a permission prompt first. To have it run only when you ask, put "Convene the Vanguard only when I ask" in your `CLAUDE.md`.

## Requirements

- macOS or Linux, Python 3.9 or later, and no Python packages.
- The `claude` CLI on `PATH`, signed in. The seats use your saved login, or the sign-in variables in your shell (an API key, or a cloud provider's settings).
- A plan with the three default models: `claude-opus-5-6`, `claude-fable-5-2` and `claude-sonnet-5-6`. If one is missing, swap it, as in `--model cold=claude-opus-5-6`. The run checks every Claude seat before round 1 and stops if one can't start.
- Optional: the `codex` CLI on `PATH`, signed in, for `--outside codex`. Its sign-in isn't checked before round 1; a codex seat that can't start fails the run in round 1.

Check that it runs with `python3 skills/vanguard/scripts/vanguard.py --help`.

## The judges

| Seat | Default model | Reads for |
|---|---|---|
| Evidence reader | `claude-opus-5-6` | Does the evidence show each claim? |
| Cold reader | `claude-fable-5-2` | Would the real reader follow it, and is it what was asked for? |
| Contrarian | `claude-sonnet-5-6` | Assume there's a flaw that will make it fail, and hunt for it. |

The seats differ by role, and the contrarian runs on a different model, so the panel isn't one model's view three times. If you want a different model provider in the room, `--outside codex` gives the contrarian's seat to the codex CLI. That sends your evidence to a second provider, so it's off unless you ask for it.

## What a run does

1. Copies the brief and evidence into `<run>/stage/` once, with a sha256 for every file, so every judge reads the same bytes every round.
2. **Round 1, blind.** All three judges answer in parallel. No answer is written where another judge could read it until all three are back.
3. **Talk rounds.** Each judge reads the other two answers in full, answers each by name, and says where it moves and why. Judges can raise new questions, which everyone answers next round.
4. **Stops** when every question has one answer, when no judge moves, or after round 3.
5. Writes `council.md` (readable summary, opening with report lines you can paste anywhere) and `verdict.json` (the same, structured).

**After a split,** someone has to decide. `check-split` puts that call to a fresh judge who wasn't on the panel. It gets the same brief and evidence, the question, how many judges gave each answer, and the call, but not who said what or why (a question a judge raised keeps that judge's wording, marked as such). It says whether the evidence supports the call, supports a different answer, or doesn't settle it, and its result joins the report lines. Each question gets one check, so nobody can keep asking until a judge agrees.

Each judge answers questions you set, each with a label from your options or a short label of its own, in a fenced JSON block the script parses. A Claude judge whose block doesn't parse gets one turn to fix it, and its other answers still count; a codex judge gets no second turn.

## Isolation

The judges should see the evidence and nothing else: not your `CLAUDE.md`, not your memory, not the rest of your disk.

- Each Claude seat runs `claude -p` with `--setting-sources ""` (no user, project or local settings, so no `CLAUDE.md`, memory, hooks or plugins), `--strict-mcp-config` (no MCP servers), only `Read`, `Grep` and `Glob`, allowed only under the stage, in `dontAsk` mode, from an empty working folder. Your organization's managed policy still applies.
- The codex seat runs `codex exec` with a filesystem profile that reads the system minimum, the stage and codex's own install, and denies `/tmp`, in a read-only sandbox, with an environment stripped to an allowlist. It takes the model and reasoning effort from your codex config and loads nothing else from it, so your MCP servers don't start in the seat, and your ChatGPT account's connectors are switched off for it.
- Evidence named like a secret (`.env`, `.git`, `*.pem`, `id_rsa` and more), symlinks, paths outside your home and temp folders, and paths inside a home dot-folder (`~/.ssh`, `~/.config`) or `~/Library` are refused before anything is sent.
- So is anything shaped like a known kind of key in the brief, the questions or the evidence: private keys, and keys or tokens for Anthropic, OpenAI, GitHub, GitLab, Slack, AWS, Google, Stripe, npm, Hugging Face and Azure, and signed web tokens. The refusal names the file and line and never prints the key. **This is a safety net, not a guarantee.** It can't spot a password, a key of a kind it doesn't know, or anything inside an archive or a compressed file such as a PDF. It can also miss a key that has been encoded or broken up in a way it doesn't undo.

`skills/vanguard/scripts/tests/acceptance.py` checks the Claude seat's isolation on your own machine, through the exact command a run uses. It stages a canary file and puts a second one outside the stage. On a first turn and a resumed turn it checks that the seat reads the staged canary, is refused when it reads, searches or lists the outside folder, and doesn't see a word you pick from your own `CLAUDE.md`:

```
python3 skills/vanguard/scripts/tests/acceptance.py --marker <a word from your CLAUDE.md>
```

## A worked example

[`examples/retry-helper/`](examples/retry-helper/) is a real run on a small retry helper a team wants to share across services. Its inputs are a brief, four questions and three evidence files (the code, its tests and their passing output). Its outputs are the run's `council.md`, `verdict.json` and every judge's answer in all three rounds, with session ids removed. The answers are under `output/stage/rounds/`. The report lines:

```
The Vanguard ran 3 rounds (a blind round, then 2 talk rounds) and stopped when every question put to the judges had one answer.
All three judges agreed on 9 of 9 questions.
All three judges agreed on merge-verdict: "Merge with fixes".
All three judges agreed on what-to-retry: "Connection errors, timeouts, 5xx".
All three judges agreed on non-idempotent-calls: "Don't retry them unless the caller opts in".
All three judges agreed on backoff-jitter: "Later".
All three judges agreed on caller-timeout (raised by the evidence reader): "Yes, before merge".
All three judges agreed on exhausted-5xx (raised by the evidence reader): "Raise an error that carries the response".
All three judges agreed on hardcoded-timeout (raised by the cold reader): "Yes, before merge".
All three judges agreed on final-sleep (raised by the cold reader): "Yes, before merge".
All three judges agreed on consumed-bodies (raised by the contrarian): "Document it now, guard later".
```

The tests passed, and the judges still found that the helper sleeps after its last attempt (a test pins that bug in as expected), that a caller passing `timeout=` gets a retried `TypeError`, and that POST is retried with no opt-in. In round 2 the evidence reader and the contrarian both caught that the cold reader's plan to narrow the `except` would, taken literally, stop 5xx retries. In round 3 the contrarian gave up its own demand for a guard on file uploads, because the evidence didn't show the failure, and settled for the evidence reader's docstring warning.

## Cost and time

That example took 103 seconds over 3 rounds. The Claude seats used 30,064 output tokens, about $1.52 at list price. Cost grows with the size of the evidence and the number of rounds, up to three. Checking a call on a split adds one more judge: 8 to 23 seconds and $0.07 to $0.10 each in the [eval's](evals/panel/) 56 checks. `council.md` reports each run's own time, tokens and list-price cost. On a subscription, a run counts against your usage like any other session.

## Is it better than one judge?

Not shown yet. [`evals/panel/`](evals/panel/) put 31 questions with provable answers to one judge and to the panel. Both got all 31 right, and the panel cost about eight times as much, so the cases were too easy to tell them apart. Use one judge, or a test, for a question the evidence plainly answers. The check on a split did pass: it upheld all 28 right calls and caught all 28 wrong ones.

## Rough edges

- Two judges can raise the same new point under different ids. The example shows it (`caller-timeout` and `hardcoded-timeout`). Both get answered; you merge them when you read the result.
- Only the saved-login and shell-variable sign-in routes were tested. A sign-in set in a settings file (`apiKeyHelper`, or an `env` block) isn't seen, because the seats load no settings. Cloud-provider sign-in (Bedrock, Vertex) is passed through but untested.
- Claude seats' sessions are saved, like any `claude -p` session, so the talk rounds can resume them. They show up in your session history.
- The codex seat was tested on macOS only, with the standalone and the npm installs of codex.
- The codex seat uses the model and reasoning effort at the top level of your codex config (codex's default model and high effort when it names none), and `council.md` records both. A custom provider in that config isn't used. If your config sets a low effort, the contrarian reads at that effort; raise it in the config for a review that matters.

## What this version leaves out

- Deciding a split. The panel reports it and `check-split` tests the call, but the call is yours.
- More than three seats, or seats on other providers besides codex.

## Running the tests

```
python3 skills/vanguard/scripts/tests/test_vanguard.py
```

They're offline: no test starts a model.
