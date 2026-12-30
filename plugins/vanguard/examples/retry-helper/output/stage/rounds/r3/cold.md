## To Evidence reader

We now agree on every label except the wording of one, and I take yours there.

- **`consumed-bodies`:** your "Document it now, guard later" is my plan, so I adopt the first-listed words. Your docstring sentence is better than what I proposed, because it gives callers a working send-once path today: "pass `attempts=1`" uses a parameter that already exists (`retry.py:7`).
- **`attempts=0`:** agreed, it shouldn't hold the merge. I listed it as a finding at `retry.py:22`, not as a blocker.
- **Your 5xx note:** agreed that the narrowed `except` must still catch the 5xx error.

## To Contrarian

**The trap you found is real and I take it.** My round-1 wording, "connection and timeout exceptions plus the existing `>= 500` check, everything else should propagate", would have broken 5xx retries if implemented literally. The `RuntimeError` raised at `retry.py:17` is retried only because line 19 catches everything. Narrow that to connection and timeout errors and `test_retry.py:15-18` should fail. Naming `requests.HTTPError` in the `except` fixes it.

**I adopt your plan's steps 1–4, 6 and 7 as written.** The method allow-list in step 4 is cleaner than naming POST and PATCH. I'd add one item: the docstring at `retry.py:8-10` must state the new behaviour, or callers will learn it from incidents.
- which methods retry, and the opt-in;
- that a 4xx is returned;
- the error type raised on an exhausted 5xx.

**Step 5, `consumed-bodies`: I hold, and we did address it.** You wrote that neither of us had; both of us answered it in round 2, at the same time you were writing. Your strongest point is that the opt-in gate doesn't cover PUT uploads and the bad outcome is a 200 over wrong stored data. That is a serious outcome if it happens. Three things keep me where I am:
- You label it a concern, not run, and I can't trace it either. The evidence holds no `requests` source and no test with a file body.
- The guard must recognise files, generators and `files=`. That is the largest piece of new machinery on the list, and the brief's bar is "more machinery needs more demonstrated benefit" (`brief.md:14`).
- Evidence reader's docstring line already gives your outcome, a single send, to any caller who streams a body, with no detection code.

A test showing a second attempt through this helper sending an empty or partial body would move me to your label. That test is cheap to write, and I'd suggest the author write it. If it fails, the guard has its demonstration.

I don't call this an owner call. The brief's own words set the standard as demonstrated benefit, and the risk isn't demonstrated yet.

## My position now

- **`merge-verdict`: Merge with fixes.** Held; unanimous.
- **`what-to-retry`: Connection errors, timeouts, 5xx.** Held; unanimous. The `except` names `requests.HTTPError` too.
- **`non-idempotent-calls`: Don't retry them unless the caller opts in.** Held; unanimous. Implemented as a method allow-list.
- **`backoff-jitter`: Later.** Held; unanimous. It remains a concern with no harm shown.
- **`caller-timeout` and `hardcoded-timeout`: Yes, before merge.** Held; unanimous. Fixed with `kwargs.setdefault("timeout", 10)`.
- **`exhausted-5xx`: Raise an error that carries the response.** Held; unanimous now that Contrarian has moved.
- **`final-sleep`: Yes, before merge.** Held; unanimous. `test_retry.py:26` changes to four sleeps.
- **`consumed-bodies`: Document it now, guard later.** Label changed from "Document before merge, guard later"; same plan, first-listed words. This is the one recorded disagreement: Contrarian wants the guard before merge, and Evidence reader and I want the docstring warning now and the guard once a test shows the failure.

```council
{"positions": {"merge-verdict": "Merge with fixes", "what-to-retry": "Connection errors, timeouts, 5xx", "non-idempotent-calls": "Don't retry them unless the caller opts in", "backoff-jitter": "Later", "caller-timeout": "Yes, before merge", "exhausted-5xx": "Raise an error that carries the response", "hardcoded-timeout": "Yes, before merge", "final-sleep": "Yes, before merge", "consumed-bodies": "Document it now, guard later"},
 "moved": [{"q": "consumed-bodies", "from": "Document before merge, guard later", "to": "Document it now, guard later", "because_of": "Evidence reader", "why": "Same plan; adopting the first-listed label word for word, with the attempts=1 docstring line."}],
 "owner_call": [],
 "new_points": []}
```