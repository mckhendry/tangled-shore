**Don't merge it as it stands; merge after a few small fixes.** The three tests pass (`test-output.txt:7-9`), but they only feed in status codes. None raises a network error, sends a POST or passes a `timeout`.

**Findings, traced through the code**

1. **No caller can set a timeout.** `retry.py:15` passes `timeout=10` and also `**kwargs`. If `kwargs` contains `timeout`, Python raises `TypeError` before `requests.request` is entered. `retry.py:19` catches it, sleeps 0.5, 1, 2, 4 and 8 s, then re-raises. The result is 15.5 s of waiting and no request sent. The fix is `kwargs.setdefault("timeout", 10)`.
2. **POST is repeated after failures where the server may already have acted.** A read timeout or a 500 goes to `retry.py:19-21`, and the same call is sent again, up to 5 times. In a company-wide helper, that can mean duplicate orders or charges.
3. **Errors that will never succeed are retried.** `except Exception` at `retry.py:19` covers bad URLs, bad arguments and programming errors, as well as network failures.
4. **It sleeps after the final attempt.** `retry.py:21` waits 8 s and then raises anyway. `test_retry.py:26` asserts 5 sleeps for 5 attempts, so the test locks the bug in. It should be 4.

**Positions**

- **What to retry:** connection errors, timeouts and 5xx. That means narrowing the `except` and keeping the current status rule. 429 is returned at once today (`retry.py:16-18`). Adding it brings `Retry-After` handling, and nothing here shows a need for that yet.
- **POST and other unsafe calls:** send once unless the caller opts in, for example with `retry_unsafe=True`. PATCH belongs in this group. The brief's "serves GET, POST, PUT and DELETE alike" (`brief.md:10`) could be read as settling this. I read it as "accepts every method", since the helper would still send POST.
- **Jitter:** later. Services that fail together will retry together, but that is a concern I can't show from this evidence, and the brief asks for demonstrated benefit. It shouldn't hold up the four fixes.

**Two decisions the questions miss**

- **Exhausted 5xx:** `retry.py:17` turns the response into a bare `RuntimeError`, so the caller loses the body and headers. It also isn't a `requests` exception. I would return the last response, as already happens for a 404.
- **File and generator bodies (a concern, not run):** `retry.py:15` reuses the same `kwargs` on every attempt without rewinding. From how `requests` reads bodies, a second attempt at a file upload would send an empty or partial body. A PUT could then get a 200 and store the wrong content. The smallest guard is to send these once.

```council
{"positions": {"merge-verdict": "Merge with fixes", "what-to-retry": "Connection errors, timeouts, 5xx", "non-idempotent-calls": "Don't retry them unless the caller opts in", "backoff-jitter": "Later"},
 "moved": [],
 "owner_call": [],
 "new_points": [{"id": "exhausted-5xx", "ask": "When retries on a 5xx run out, should the helper return the last response or raise?", "mine": "Return the last response"}, {"id": "consumed-bodies", "ask": "Must file or generator bodies, which a retry can't safely resend, be handled before merge?", "mine": "Yes, send them once"}]}
```