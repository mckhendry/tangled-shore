# Brief: a retry helper for the shared HTTP client

## Background

`retry.py` adds `call_with_retry`, a helper every service in the company would use for outgoing HTTP calls. Today each service hand-rolls its own retry loop. The author wants it merged this week. `test_retry.py` is its test file, and `test-output.txt` is the output of running it.

## Settled, not for review

- It wraps `requests`; switching HTTP libraries is out of scope.
- Callers pass the method, so it serves GET, POST, PUT and DELETE alike.

## The bar

More machinery needs more demonstrated benefit. Prefer the smallest change that fixes a real problem.

## The ask

Should this merge as is? Answer each question.
