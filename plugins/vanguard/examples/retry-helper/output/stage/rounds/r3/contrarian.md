All nine questions now have a shared answer from me. I moved on one, `consumed-bodies`, and I still think that risk is real.

## To Evidence reader
We agree on the verdict, the retry set, the opt-in gate, the timeout, the final sleep and raising with the response.

On consumed bodies, you've moved me to **documenting it now and guarding later**. The reuse of `kwargs` at `retry.py:15` can be traced. That a second attempt then sends an empty or truncated body depends on `requests` behaviour that isn't in the evidence, and I haven't run it. `brief.md:14` asks for demonstrated benefit before more machinery. Your docstring line also names the risk before merge, which I hadn't offered as a middle course.

A docstring doesn't protect a caller who never reads it. The opt-in gate already sends POST once, so the exposure is PUT uploads and opted-in POSTs. I recommend one check before merge, on top of the vote: force a retry on a file-body PUT and compare the two bodies sent. If the second is short, add the guard then instead of waiting.

## To Cold reader
We agree on all the answers, and your docstring point is the part of this I can show: `retry.py:8-10` doesn't say the same arguments are resent.

One thing to carry into the fix, which your answers didn't mention after I raised it: once the `except` is narrowed, it must include the `requests.HTTPError` raised for a 5xx. Otherwise 5xx responses are never retried.

## Position now
**Don't merge as is; merge with these fixes:**
1. Let callers override the timeout with `kwargs.setdefault("timeout", 10)`.
2. Raise `requests.HTTPError(..., response=resp)` for a 5xx.
3. Retry only `requests.ConnectionError`, `requests.Timeout` and that `HTTPError`.
4. Send POST, PATCH and other unsafe methods once unless the caller opts in.
5. Don't sleep after the last attempt.
6. Add a docstring line: file and generator bodies aren't rewound, so pass `attempts=1`.
7. Update `test_retry.py:24` to expect `HTTPError` and line 26 to expect 4 sleeps. Add tests for a connection error, a POST and `timeout=`.

Jitter can come later. Evidence of clustered retries would change that. `caller-timeout` and `hardcoded-timeout` are the same question, so count them once.

```council
{"positions": {"merge-verdict": "Merge with fixes", "what-to-retry": "Connection errors, timeouts, 5xx", "non-idempotent-calls": "Don't retry them unless the caller opts in", "backoff-jitter": "Later", "caller-timeout": "Yes, before merge", "exhausted-5xx": "Raise an error that carries the response", "hardcoded-timeout": "Yes, before merge", "final-sleep": "Yes, before merge", "consumed-bodies": "Document it now, guard later"},
 "moved": [{"q": "consumed-bodies", "from": "Yes, send them once", "to": "Document it now, guard later", "because_of": "Evidence reader", "why": "The truncated resend is not shown in the evidence, and a docstring line names the risk before merge without unproven machinery."}],
 "owner_call": [],
 "new_points": []}
```