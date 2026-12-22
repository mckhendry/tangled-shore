import unittest
from unittest import mock

import retry


class Resp:
    def __init__(self, code):
        self.status_code = code


class RetryTest(unittest.TestCase):
    @mock.patch("retry.time.sleep")
    @mock.patch("retry.requests.request")
    def test_retries_a_500_then_succeeds(self, req, sleep):
        req.side_effect = [Resp(503), Resp(200)]
        self.assertEqual(retry.call_with_retry("GET", "https://example.test").status_code, 200)
        self.assertEqual(sleep.call_args_list, [mock.call(0.5)])

    @mock.patch("retry.time.sleep")
    @mock.patch("retry.requests.request")
    def test_gives_up_after_the_last_attempt(self, req, sleep):
        req.side_effect = [Resp(500)] * 5
        with self.assertRaises(RuntimeError):
            retry.call_with_retry("GET", "https://example.test")
        self.assertEqual(sleep.call_count, 5)

    @mock.patch("retry.time.sleep")
    @mock.patch("retry.requests.request")
    def test_a_404_is_returned_not_retried(self, req, sleep):
        req.side_effect = [Resp(404)]
        self.assertEqual(retry.call_with_retry("GET", "https://example.test").status_code, 404)
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
