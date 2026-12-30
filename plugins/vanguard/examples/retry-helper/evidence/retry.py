"""Retry a flaky HTTP call. Proposed for the shared client library."""
import time

import requests


def call_with_retry(method, url, attempts=5, base_delay=0.5, **kwargs):
    """Call `url` with `method`, retrying on failure with exponential backoff.

    Returns the response. Raises the last error once `attempts` are used up.
    """
    last = None
    for i in range(attempts):
        try:
            resp = requests.request(method, url, timeout=10, **kwargs)
            if resp.status_code >= 500:
                raise RuntimeError(f"server error {resp.status_code}")
            return resp
        except Exception as e:  # retry anything that went wrong
            last = e
            time.sleep(base_delay * 2 ** i)
    raise last
