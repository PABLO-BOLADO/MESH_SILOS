"""The API compresses its large responses (U-04).

`/api/silos` and `/api/overview` return the whole column catalogue. On a
5 000-table warehouse that is ~2.5 MB of highly repetitive JSON — the single
largest thing this server sends, and the easiest to shrink. A CVE-free fix for
"the payload is huge" is to stop sending the bytes you do not have to.

The behavioural half is hard to pin here without an authenticated fixture that
carries megabytes, so this asserts the two facts that make it true: the
middleware is in the stack, and its threshold is the one chosen (small
responses — health, metrics, one pair — must not pay a header for nothing).
"""

from __future__ import annotations

import unittest

from starlette.middleware.gzip import GZipMiddleware

import mesh_silos.backend.app as app_mod


class TestResponseCompression(unittest.TestCase):
    def test_gzip_is_in_the_middleware_stack(self):
        classes = {m.cls for m in app_mod.app.user_middleware}
        self.assertIn(
            GZipMiddleware,
            classes,
            "compression was removed; the catalogue payload is megabytes",
        )

    def test_the_threshold_leaves_small_responses_alone(self):
        installed = [
            m for m in app_mod.app.user_middleware if m.cls is GZipMiddleware
        ]
        self.assertEqual(len(installed), 1)
        self.assertEqual(installed[0].kwargs.get("minimum_size"), 1024)


if __name__ == "__main__":
    unittest.main()
