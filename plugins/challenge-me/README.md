# challenge-me

A one-file skill for Claude Code. Say "challenge me" and Claude checks its own work with three questions:

1. What did I miss?
2. What did I get wrong?
3. How could I be looking at this differently?

Before it answers them, it re-reads your request and checks the claim its answer leans on most against the
source.

## Install

```
/plugin marketplace add mckhendry/tangled-shore
/plugin install challenge-me@tangled-shore
```

There's nothing to set up. The skill has no scripts, no MCP server and no settings.

## Using it

Put "challenge me" anywhere in your message:

- `challenge me` checks Claude's latest result, when there is one. With nothing to check yet, it asks what you
  want checked.
- `I think we should drop the weekly view. Challenge me on that.` gets you Claude's push-back, which it has
  checked before sending, with the check's result right after it.
- `challenge me on the pricing totals and then update the changelog` checks the totals first, then does the rest,
  in the order you wrote it.

Claude decides from the skill's description whether you meant it, so the phrase works mid-sentence and tolerates
dictation's stray punctuation and capitals. It stays quiet when the phrase is doing something else: "don't
challenge me on this one", "remember when I asked you to challenge me", "the tools will challenge me", or the
phrase turning up in a file or another agent's message.

A plain "double-check that" or "what did I miss?" doesn't load it. That's on purpose: the skill is for when you
ask for it by name.

## What a check does

1. **Picks the target:** what you named, or else the answer it's about to send, or else its latest result.
2. **Looks before it thinks:** re-reads your request word for word, then its own answer, finds the one claim the
   answer leans on most, and checks that claim against the closest source. It gets one look beyond what the
   session has already read (the web, or the source itself).
3. **Answers the three questions.** Every point carries its evidence or is labelled a hunch. A hunch earns a look,
   never a change.
4. **Leads with the result:** what changes, "Nothing changes", or "Still unconfirmed:" and the claim it couldn't
   settle. When you asked to be challenged on your idea, the push-back comes first and the result follows it.
5. **Fixes in the same turn** only when the fix has evidence behind it, stays inside your original ask, and can be
   undone. Anything already sent, pushed or deleted is reported, not redone. A change that would reverse a
   decision of yours is proposed, not made.
6. **Asks you one question** when a look can't settle it, in place of another guess.

## Why it's built this way

The questions are cheap to ask and easy to answer from memory, which is the failure: a model asked "what did you
miss?" tends to produce a confident list without opening anything. So the skill makes the look come first and
aims it at the claim that matters most. The fix rule's three conditions, with "a hunch earns a look, never a
change", are what keep a same-turn fix safe.

## Evals

The trigger is covered by `claude plugin eval` cases. Each case under `evals/challenge-me/` is one message, graded
on whether the skill loaded: the `fires` cases must load it, and the `stays-unloaded` cases must not. The one
`borderline` case is measured over several runs, not held to a pass. From a checkout of this repository, at its
root:

```
claude plugin eval plugins/challenge-me --tag fires stays-unloaded --ablation none --no-publish
claude plugin eval plugins/challenge-me --tag borderline --runs 5 --ablation none --no-publish
```

## What's rough

- The trigger is judged by the model from the description, not matched by a program, so a borderline phrasing
  can go either way. The description leans toward loading when unsure, so a message from another agent that
  contains the phrase, pasted in as your own turn, sometimes loads it (2 of 12 runs measured).
- The evals test only whether the skill loads, not the quality of the check it runs.
- It checks one claim per run. For a long piece of work, name the part you want checked.

## License

MIT. See the repository's [`LICENSE`](../../LICENSE).
