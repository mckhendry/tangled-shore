# Cold reader, round 1

I read the brief, `retry.py`, `test_retry.py` and `test-output.txt` as a service owner about to adopt this helper would.

## What the evidence shows

**Finding 1: it retries programming errors, not just flaky calls.** `retry.py:19` catches `Exception` with the comment "retry anything that went wrong". Line 15 hard-codes `timeout=10` alongside `**kwargs`. A caller who passes `timeout=` gets a `TypeError` (duplicate keyword) from line 15. That error is caught at line 19, slept on five times (0.5 + 1 + 2 + 4 + 8 = 15.5 s), then raised. A malformed URL or a bad kwarg takes the same path.

**Finding 2: it sleeps after the final attempt.** Line 21 runs on every iteration, including the last, so the caller waits 8 s for nothing before line 22 raises. The test locks this in: `test_retry.py:23-26` gives five 500s and asserts `sleep.call_count == 5`. Four sleeps would be correct.

**Finding 3: the method is never inspected.** Line 15 passes `method` straight through and nothing else reads it. A POST whose read times out after the server has acted is resent up to four more times. All three tests use `"GET"` (`test_retry.py:17, 25, 32`), so the green run in `test-output.txt:7-9` says nothing about this.

**Finding 4: `attempts=0` fails oddly.** The loop at line 13 never runs, and line 22 executes `raise None`, which is a `TypeError`.

**What the reader isn't told.** The docstring (lines 8-10) says "retrying on failure" and "Raises the last error". It does not say that:
- a 4xx is returned rather than treated as a failure;
- a final 5xx becomes a bare `RuntimeError` (line 17), so the response body is lost and `requests`-style handlers miss it;
- the timeout is fixed;
- POSTs are repeated.

**Test coverage.** The three passing tests cover a 5xx on GET and a 404. No test covers an exception path, kwargs, or any non-GET method.

## Answers

- **`merge-verdict`: Merge with fixes.** The helper replaces hand-rolled loops, which is a real benefit. The fixes are small and mostly narrow the code, which fits the brief's bar (`brief.md:14`):
  - narrow the `except`;
  - skip the last sleep and fix the test's count;
  - gate non-idempotent methods;
  - let callers set the timeout.
- **`what-to-retry`: Connection errors, timeouts and 5xx only.** That means `requests` connection and timeout exceptions plus the existing `>= 500` check. Everything else should propagate at once. Retrying on 429 with `Retry-After` is extra machinery with no demonstrated need here, so I leave it out.
- **`non-idempotent-calls`: Don't retry them unless the caller opts in.** "Refuse them" would contradict the settled line that the helper serves POST (`brief.md:10`). I read that line as settling which methods are accepted, not the retry policy. PUT and DELETE are idempotent by HTTP semantics, so the gate falls on POST and PATCH.
- **`backoff-jitter`: Later.** This is a concern, not a finding. Synchronised retries across every service are plausible, but nothing in the evidence shows a wrong result from it, and the bar asks for demonstrated benefit. The other fixes are demonstrated and should go first. I would move if a judge shows evidence I missed.

## New points

I raise two decisions the questions miss; a judge might call either out of scope under "smallest change":
- the hard-coded timeout (Finding 1);
- the sleep after the last attempt, which the test asserts (Finding 2).

```council
{"positions": {"merge-verdict": "Merge with fixes", "what-to-retry": "Connection errors, timeouts and 5xx only", "non-idempotent-calls": "Don't retry them unless the caller opts in", "backoff-jitter": "Later"},
 "moved": [],
 "owner_call": [],
 "new_points": [
  {"id": "hardcoded-timeout", "ask": "retry.py:15 fixes timeout=10 so a caller passing timeout= gets a TypeError that is retried 5 times; must callers be able to set the timeout before merge?", "mine": "Yes, before merge"},
  {"id": "final-sleep", "ask": "retry.py:21 sleeps 8s after the last failed attempt and test_retry.py:26 asserts it; fix code and test before merge?", "mine": "Yes, before merge"}
 ]}
```